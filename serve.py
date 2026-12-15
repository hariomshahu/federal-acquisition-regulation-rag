#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "fastapi>=0.115", "numpy>=2.3", "psycopg[binary]>=3.2", "qdrant-client>=1.17", "uvicorn>=0.32"]
# ///
"""
The ask API. One turn of a chat, from the same retriever answer_far.py uses.

    uv run serve.py

Listens on 127.0.0.1:8000. Caddy, added later, is what faces the network.
ASK_SECRET is the bearer token, from the environment or from .env. The
gateway key is read the same way as the other scripts, and is never sent
back to the caller.

GET /health reports whether the Qdrant collection is there. It does not
call the gateway. GET /usage returns the account's uncached tokens since
UTC midnight and the daily cap. It does not call the gateway.

POST /ask takes {"messages": [{"role": "user"|"assistant", "content": "..."}]}.
The last message has to be from the user. A short call reads the thread
first. A greeting, or a question that is not about the FAR, gets one fixed
sentence and is not searched. Asking to explain the previous answer searches
that earlier question again and rewrites the answer in plain language. A new
FAR question, including "tell me more", is searched as a standalone question,
and the answer model sees only the earlier turns still on that subject. A
first FAR question is searched as written. The excerpts of this turn are
what the model may cite. Each turn is written to Postgres: the account, the
question, the answer, each model call, and the chunk ids that were shown.
The passage text is not written there. A UTC day of uncached tokens over
FAR_DAILY_TOKENS is refused before the model is called.
"""

import hmac
import json
import os
import re
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from answer_far import (ANSWER_TOKENS, ASK_MODEL, MODELS, Chat, Stop, Unreachable,
                        cited, context, embed_question, prompt, refused)
from hop import prepare
from index_qdrant import collection_name, connect
from search_dense import MODELS as EMBEDDERS
from search_dense import Store, read_key

HOST = "127.0.0.1"
PORT = 8000
STRATEGY = "paragraph"
EMBEDDER = "voyage4l"
MAX_WORDS = 400          # a message longer than this is rejected
THREAD_MESSAGES = 24     # the latest message and the turns before it. The router sees all of them.
ROUTE_TOKENS = 1000      # ceiling for the routing reply. Thinking counts against it.
DAILY_TOKENS = 100_000    # uncached router and answer tokens, per account, per UTC day
CAP_MESSAGE = "The day's token allowance is used. It resets at midnight UTC."
USER_ID = re.compile(r"^[A-Za-z0-9_]{1,128}$")
GREETING = "Hello. I can help with a question about the FAR."
OFF_TOPIC = "I am not made for this."
ASK_FIRST = "Ask me a question about the FAR first."
CACHE = "data/answers/cache"
# A latest line that only points at the previous answer. The search uses the question before it.
FOLLOW_UPS = {
    "explain", "explain that", "explain this", "explain it", "please explain",
    "what does that mean", "what does this mean", "what do you mean",
    "say that simply", "say that more simply", "say it simply", "simplify that",
    "in simple terms", "in plain language", "in plain english",
    "tell me more", "more", "go on", "elaborate",
    "hii", "hi", "hello", "hey", "thanks", "thank you", "ok", "okay",
}
# The router replies with this JSON and nothing else. use indexes earlier messages.
ROUTE = """\
You route one turn of a chat that only answers questions about the Federal Acquisition Regulation (FAR).

You get the earlier messages, each with an index, and the latest user message.

Reply with one JSON object and nothing else, in this shape:
{"kind":"greet","use":[],"search":""}

kind is one of:
- "greet": a greeting or a short acknowledgement, and no question. Hello, hi, hey, thanks, ok.
- "off": a request that is not about the FAR.
- "explain": the user wants the previous answer restated, simplified, or unpacked, and the latest message does not name a new FAR subject. Examples: "explain", "what does that mean", "say that simply".
- "far": a question about the FAR, including "tell me more" and any follow-up that asks for more of the regulation. "Explain the difference between sealed bidding and negotiation" is far, because it names a subject.

use is a list of indexes of earlier messages that are still about the same subject as this turn. Use [] for greet and off. For explain, include the earlier question and the answer being explained. Leave out an earlier subject the user has left. The latest message is not in this list.

search is, for a far turn, one standalone FAR question that can be read without the chat. Build it only from the messages in use and the latest message. Keep section, clause, and part numbers as they were written. If the latest message is already that question, copy it unchanged. For greet, off, and explain, search is an empty string.
"""
EXPLAIN = """\
You explain, in plain language, a FAR answer the user already received. With it you get numbered excerpts from the FAR.

- Rewrite that previous answer for someone new to government contracting.
- Use only the excerpts and that previous answer. Do not add a rule, amount, date, or section number that they do not already state.
- After every statement put the number of the excerpt it comes from in square brackets, like [2]. If two excerpts back it, write [1][3].
- Three or four sentences. No introduction, and no list of sources at the end.
"""


def read_env(name):
    """One value from the environment or from .env. Never printed."""
    value = os.environ.get(name)
    env = Path(".env")
    if not value and env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, _, raw = line.partition("=")
            if key.strip() == name:
                value = raw.strip().strip("\"'")
    return value or ""


def read_secret():
    """ASK_SECRET, from the environment or from .env."""
    key = read_env("ASK_SECRET")
    if not key:
        sys.exit("ASK_SECRET is not set. Put it in the environment or in .env.")
    return key


def read_limit():
    """FAR_DAILY_TOKENS, or the default when it is unset."""
    raw = read_env("FAR_DAILY_TOKENS")
    if not raw:
        return DAILY_TOKENS
    if not raw.isdigit() or int(raw) < 1:
        sys.exit("FAR_DAILY_TOKENS must be a positive integer.")
    return int(raw)


def read_database():
    """DATABASE_URL, from the environment or from .env."""
    url = read_env("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set. Put it in the environment or in .env.")
    return url


def words_of(text):
    return len(text.split())


def thread_of(messages):
    """The latest user message, and the earlier turns kept for this request.

    messages is a list of {role, content}. The last one has to be from the
    user, and the roles have to alternate. A message over MAX_WORDS is rejected.
    Only the last THREAD_MESSAGES are kept.
    """
    if not isinstance(messages, list) or not messages:
        raise HTTPException(status_code=400, detail="messages must be a non-empty list")
    clean = []
    for item in messages:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="each message needs a role and content")
        role, content = item.get("role"), item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            raise HTTPException(status_code=400, detail="each message needs a role and content")
        text = " ".join(content.split())
        if not text:
            raise HTTPException(status_code=400, detail="a message is empty")
        if words_of(text) > MAX_WORDS:
            raise HTTPException(status_code=400, detail=f"a message is over {MAX_WORDS} words")
        clean.append({"role": role, "content": text})
    if clean[-1]["role"] != "user":
        raise HTTPException(status_code=400, detail="the last message must be from the user")
    for earlier, later in zip(clean, clean[1:]):
        if earlier["role"] == later["role"]:
            raise HTTPException(status_code=400, detail="user and assistant messages must alternate")
    window = clean[-THREAD_MESSAGES:]
    prior = window[:-1]
    if prior and prior[0]["role"] == "assistant":
        prior = prior[1:]
    return window[-1]["content"], prior


def transcript(prior, question):
    """The thread the router reads, with an index on each earlier message."""
    if prior:
        earlier = "\n".join(f"[{i}] {message['role']}: {message['content']}"
                            for i, message in enumerate(prior))
    else:
        earlier = "(none)"
    return f"Earlier messages:\n{earlier}\n\nLatest user message:\n{question}"


def parse_route(text):
    """The routing JSON, or None when the reply cannot be used.

    kind is greet, off, explain, or far. A far turn needs a non-empty search string.
    """
    if not isinstance(text, str) or "{" not in text:
        return None
    raw = text[text.find("{"): text.rfind("}") + 1]
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    kind, use, search = data.get("kind"), data.get("use"), data.get("search")
    if kind not in ("greet", "off", "explain", "far"):
        return None
    if not isinstance(use, list) or not isinstance(search, str):
        return None
    if any(type(i) is not int for i in use):
        return None
    search = " ".join(search.split())
    if kind == "far" and not search:
        return None
    return {"kind": kind, "use": use, "search": search}


def kept_indexes(prior, use):
    return sorted(set(i for i in use if 0 <= i < len(prior)))


def far_answer(prior):
    """The latest assistant reply that actually answered a FAR question."""
    for message in reversed(prior):
        if message["role"] != "assistant":
            continue
        if message["content"] not in (GREETING, OFF_TOPIC, ASK_FIRST):
            return message["content"]
    return ""


def question_to_repeat(prior, indexes):
    """The earlier user question to search again, copied as they wrote it.

    A bare "explain" or "tell me more" is skipped, so the search is the
    question those words were about. If the chosen turns hold only that
    follow-up, the rest of the thread is tried.
    """
    def pick(messages):
        users = [message["content"] for message in messages if message["role"] == "user"]
        for text in reversed(users):
            if text.lower().rstrip(".!?") not in FOLLOW_UPS:
                return text
        return ""

    chosen = [prior[i] for i in indexes]
    return (pick(chosen) if chosen else "") or pick(prior)


def call_row(purpose, reply):
    """One gateway chat call, in the shape the calls table stores."""
    return {
        "purpose": purpose,
        "cached": bool(reply.get("cached")),
        "tokens_in": int(reply.get("tokens_in") or 0),
        "tokens_out": int(reply.get("tokens_out") or 0),
        "tokens_thinking": int(reply.get("tokens_thinking") or 0),
        "cost": float(reply.get("cost") or 0),
        "seconds": float(reply.get("seconds") or 0),
    }


def route_turn(chat, model, question, prior):
    """greet, off, explain, or far, from the whole thread, and the calls it took.

    None means the reply could not be used. The caller then searches the
    latest message and keeps every earlier turn. An explain turn with nothing
    to explain has an empty search. Calls already made are returned either way.
    """
    calls = []
    messages = [{"role": "system", "content": ROUTE},
                {"role": "user", "content": transcript(prior, question)}]
    try:
        reply = chat.ask(model, messages, ROUTE_TOKENS)
        calls.append(call_row("route", reply))
        if not reply["text"]:
            reply = chat.ask(model, messages, ROUTE_TOKENS)
            calls.append(call_row("route", reply))
    except (Stop, Unreachable):
        return None, calls
    parsed = parse_route(reply["text"])
    if parsed is None:
        return None, calls
    if parsed["kind"] == "explain":
        parsed["use"] = kept_indexes(prior, parsed["use"]) if prior else []
        if not far_answer(prior):
            parsed["search"] = ""
            parsed["use"] = []
            return parsed, calls
        parsed["search"] = question_to_repeat(prior, parsed["use"]) or parsed["search"]
        return parsed, calls
    if parsed["kind"] != "far" or not prior:
        if parsed["kind"] == "far":
            parsed["search"] = question
        parsed["use"] = []
        return parsed, calls
    parsed["use"] = kept_indexes(prior, parsed["use"])
    return parsed, calls


def closed(kind):
    """A turn that is not a FAR question. Nothing is searched."""
    if kind == "greet":
        return {"answer": GREETING, "refused": False, "excerpts": [], "citations": []}
    return {"answer": OFF_TOPIC, "refused": True, "excerpts": [], "citations": []}


def ask_first():
    """Explain, with no FAR answer in the thread yet."""
    return {"answer": ASK_FIRST, "refused": False, "excerpts": [], "citations": []}


def messages_for(question, chunks, prior):
    """The single-question prompt, with the earlier turns placed before the excerpts.

    With no earlier turns this is prompt(), so a first question is the same
    request answer_far.py would send.
    """
    if not prior:
        return prompt(question, chunks)
    solo = prompt(question, chunks)
    return [solo[0], *prior, solo[1]]


def explain_messages(question, chunks, prior, previous):
    """A plain-language rewrite of the previous answer, from the same excerpts."""
    excerpts = "\n\n".join(f"[{n}] {chunk['header']}\n{chunk['text']}"
                           for n, chunk in enumerate(chunks, 1))
    user = (f"Excerpts from the FAR:\n\n{excerpts}\n\n"
            f"Previous answer:\n{previous}\n\n"
            f"The user said: {question}\n\n"
            f"Explain the previous answer in plain language.")
    messages = [{"role": "system", "content": EXPLAIN}]
    if prior:
        messages.extend(prior)
    messages.append({"role": "user", "content": user})
    return messages


def excerpt(n, chunk):
    return {"n": n, "chunk_id": chunk["chunk_id"], "header": chunk["header"],
            "section_number": chunk["section_number"], "text": chunk["text"],
            "url": chunk.get("url") or ""}


class Ask(BaseModel):
    messages: list


SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS accounts (
        user_id    text PRIMARY KEY,
        first_seen timestamptz NOT NULL,
        last_seen  timestamptz NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS turns (
        id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        user_id  text NOT NULL REFERENCES accounts,
        at       timestamptz NOT NULL,
        kind     text NOT NULL,
        question text NOT NULL,
        search   text,
        answer   text,
        refused  boolean NOT NULL,
        status   text NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS calls (
        id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        turn_id         bigint NOT NULL REFERENCES turns,
        purpose         text NOT NULL,
        cached          boolean NOT NULL,
        tokens_in       integer NOT NULL,
        tokens_out      integer NOT NULL,
        tokens_thinking integer NOT NULL,
        cost            numeric NOT NULL,
        seconds         numeric NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shown (
        turn_id         bigint NOT NULL REFERENCES turns,
        n               integer NOT NULL,
        chunk_id        text NOT NULL,
        section_number  text NOT NULL,
        header          text NOT NULL,
        url             text NOT NULL,
        cited           boolean NOT NULL,
        PRIMARY KEY (turn_id, n)
    )
    """,
    "CREATE INDEX IF NOT EXISTS turns_user_at ON turns (user_id, at)",
    "CREATE INDEX IF NOT EXISTS calls_turn ON calls (turn_id)",
)


def prepare_db(url):
    """Create the four tables. Fails the process if Postgres cannot be reached."""
    try:
        with psycopg.connect(url) as conn:
            for statement in SCHEMA:
                conn.execute(statement)
            conn.commit()
    except psycopg.Error as problem:
        sys.exit(f"cannot prepare the usage database: {problem}")


def utc_midnight():
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def lock_account(conn, user_id):
    """Insert the account if it is new, then lock that row for this transaction."""
    conn.execute(
        """
        INSERT INTO accounts (user_id, first_seen, last_seen)
        VALUES (%s, now(), now())
        ON CONFLICT (user_id) DO NOTHING
        """,
        (user_id,),
    )
    conn.execute("SELECT user_id FROM accounts WHERE user_id = %s FOR UPDATE", (user_id,))
    conn.execute("UPDATE accounts SET last_seen = now() WHERE user_id = %s", (user_id,))


def spent_today(conn, user_id):
    """Uncached router and answer tokens since UTC midnight."""
    row = conn.execute(
        """
        SELECT COALESCE(SUM(c.tokens_in + c.tokens_out), 0)
        FROM calls c
        JOIN turns t ON t.id = c.turn_id
        WHERE t.user_id = %s AND t.at >= %s AND NOT c.cached
        """,
        (user_id, utc_midnight()),
    ).fetchone()
    return int(row[0])


def insert_turn(conn, user_id, kind, question, search, answer, refused_answer, status):
    row = conn.execute(
        """
        INSERT INTO turns (user_id, at, kind, question, search, answer, refused, status)
        VALUES (%s, now(), %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (user_id, kind, question, search, answer, refused_answer, status),
    ).fetchone()
    return row[0]


def insert_calls(conn, turn_id, calls):
    for call in calls:
        conn.execute(
            """
            INSERT INTO calls
                (turn_id, purpose, cached, tokens_in, tokens_out, tokens_thinking, cost, seconds)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (turn_id, call["purpose"], call["cached"], call["tokens_in"], call["tokens_out"],
             call["tokens_thinking"], call["cost"], call["seconds"]),
        )


def insert_shown(conn, turn_id, chunks, citations):
    cited_numbers = set(citations)
    for n, chunk in enumerate(chunks, 1):
        conn.execute(
            """
            INSERT INTO shown (turn_id, n, chunk_id, section_number, header, url, cited)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (turn_id, n, str(chunk.get("chunk_id") or ""), str(chunk.get("section_number") or ""),
             str(chunk.get("header") or ""), str(chunk.get("url") or ""), n in cited_numbers),
        )


def account_of(header):
    """The Clerk user id from X-Far-User. Missing or malformed is a 400."""
    user_id = (header or "").strip()
    if not USER_ID.fullmatch(user_id):
        raise HTTPException(status_code=400, detail="The account is missing.")
    return user_id


def boot():
    secret = read_secret()
    database = read_database()
    limit = read_limit()
    prepare_db(database)
    name = collection_name(STRATEGY, EMBEDDER)
    client, url = connect()
    if not client.collection_exists(name):
        sys.exit(f"no collection {name} at {url}. Run: uv run index_qdrant.py "
                 f"--strategy {STRATEGY} --model {EMBEDDER}")
    store = Store(Path("data/embeddings") / EMBEDDER, EMBEDDERS[EMBEDDER])
    prepare()
    chat = Chat(read_key(), Path(CACHE))
    return {"secret": secret, "database": database, "limit": limit,
            "client": client, "name": name, "store": store,
            "chat": chat, "model": MODELS[ASK_MODEL]}


def allowed(header, secret):
    if not header or not header.startswith("Bearer "):
        return False
    got = header.removeprefix("Bearer ").strip().encode()
    return hmac.compare_digest(got, secret.encode())


@asynccontextmanager
async def lifespan(app):
    app.state.ready = boot()
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/usage")
def usage(authorization: str | None = Header(default=None),
          x_far_user: str | None = Header(default=None)):
    """Today's uncached tokens for this account, and the cap."""
    ready = app.state.ready
    if not allowed(authorization, ready["secret"]):
        raise HTTPException(status_code=401, detail="unauthorized")
    user_id = account_of(x_far_user)
    try:
        with psycopg.connect(ready["database"]) as conn:
            tokens = spent_today(conn, user_id)
    except psycopg.Error as problem:
        raise HTTPException(status_code=503, detail="The usage record could not be reached.") from problem
    return {"tokens": tokens, "limit": ready["limit"]}


@app.get("/health")
def health():
    ready = app.state.ready
    if not ready["client"].collection_exists(ready["name"]):
        raise HTTPException(status_code=503, detail="collection is not there")
    return {"ok": True}


def answer_turn(ready, question, prior):
    """The reply for one turn, plus what to write down.

    A gateway failure on the answer call keeps the calls already made and
    marks the turn as an error. A router failure still falls through to
    searching the latest message.
    """
    calls = []
    routed, route_calls = route_turn(ready["chat"], ready["model"], question, prior)
    calls.extend(route_calls)
    if routed is not None and routed["kind"] in ("greet", "off"):
        body = closed(routed["kind"])
        return body, routed["kind"], "", body["answer"], body["refused"], [], calls, "ok", None
    if routed is not None and routed["kind"] == "explain" and not routed["search"]:
        body = ask_first()
        return body, "explain", "", body["answer"], False, [], calls, "ok", None
    explaining = False
    if routed is not None and routed["kind"] == "far":
        kind, search, earlier = routed["kind"], routed["search"], [prior[i] for i in routed["use"]]
    elif routed is not None and routed["kind"] == "explain":
        kind, search, earlier = "explain", routed["search"], [prior[i] for i in routed["use"]]
        explaining = True
    else:
        kind, search, earlier = "fallback", question, prior
    try:
        vector = embed_question(ready["store"], search)
        chunks = context(ready["client"], ready["name"], search, vector)
        if explaining:
            previous = far_answer(earlier) or far_answer(prior)
            messages = explain_messages(question, chunks, earlier, previous)
        else:
            messages = messages_for(question, chunks, earlier)
        reply = ready["chat"].ask(ready["model"], messages, ANSWER_TOKENS)
        calls.append(call_row("answer", reply))
        if not reply["text"]:
            reply = ready["chat"].ask(ready["model"], messages, ANSWER_TOKENS)
            calls.append(call_row("answer", reply))
    except (Stop, Unreachable) as problem:
        return None, kind, search, None, False, [], calls, "error", problem
    text = reply["text"] or ""
    numbers = cited(text)
    body = {"answer": text, "refused": refused(text),
            "excerpts": [excerpt(n, chunk) for n, chunk in enumerate(chunks, 1)],
            "citations": numbers}
    return body, kind, search, text, body["refused"], chunks, calls, "ok", None


@app.post("/ask")
def ask(body: Ask, authorization: str | None = Header(default=None),
        x_far_user: str | None = Header(default=None)):
    ready = app.state.ready
    if not allowed(authorization, ready["secret"]):
        raise HTTPException(status_code=401, detail="unauthorized")
    user_id = account_of(x_far_user)
    question, prior = thread_of(body.messages)
    blocked = False
    failure = None
    payload = None
    spent = 0
    try:
        conn = psycopg.connect(ready["database"])
    except psycopg.Error as problem:
        raise HTTPException(status_code=503, detail="The usage record could not be reached.") from problem
    try:
        with conn.transaction():
            lock_account(conn, user_id)
            spent = spent_today(conn, user_id)
            if spent >= ready["limit"]:
                insert_turn(conn, user_id, "capped", question, "", None, False, "capped")
                blocked = True
            else:
                (payload, kind, search, answer, refused_answer,
                 chunks, calls, status, failure) = answer_turn(ready, question, prior)
                turn_id = insert_turn(conn, user_id, kind, question, search, answer,
                                      refused_answer, status)
                if calls:
                    insert_calls(conn, turn_id, calls)
                if status == "ok" and chunks:
                    insert_shown(conn, turn_id, chunks, payload["citations"])
                spent = spent_today(conn, user_id)
    except psycopg.Error as problem:
        raise HTTPException(status_code=503, detail="The usage record could not be reached.") from problem
    finally:
        conn.close()
    recorded = {"tokens": spent, "limit": ready["limit"]}
    if blocked:
        return JSONResponse(status_code=429, content={"detail": CAP_MESSAGE, **recorded})
    if failure is not None:
        return JSONResponse(status_code=502, content={"detail": str(failure), **recorded})
    payload["tokens"] = spent
    payload["limit"] = ready["limit"]
    return payload


def main():
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
