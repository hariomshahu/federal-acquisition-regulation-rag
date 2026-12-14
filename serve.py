#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "fastapi>=0.115", "numpy>=2.3", "qdrant-client>=1.17", "uvicorn>=0.32"]
# ///
"""
The ask API. One turn of a chat, from the same retriever answer_far.py uses.

    uv run serve.py

Listens on 127.0.0.1:8000. Caddy, added later, is what faces the network.
ASK_SECRET is the bearer token, from the environment or from .env. The
gateway key is read the same way as the other scripts, and is never sent
back to the caller.

GET /health reports whether the Qdrant collection is there. It does not
call the gateway.

POST /ask takes {"messages": [{"role": "user"|"assistant", "content": "..."}]}.
The last message has to be from the user. A short call reads the thread
first. A greeting, or a question that is not about the FAR, gets one fixed
sentence and is not searched. Asking to explain the previous answer searches
that earlier question again and rewrites the answer in plain language. A new
FAR question, including "tell me more", is searched as a standalone question,
and the answer model sees only the earlier turns still on that subject. A
first FAR question is searched as written. The excerpts of this turn are
what the model may cite. Nothing about the thread is written down.
"""

import hmac
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, HTTPException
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


def read_secret():
    """ASK_SECRET, from the environment or from .env. Never printed."""
    key = os.environ.get("ASK_SECRET")
    env = Path(".env")
    if not key and env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "ASK_SECRET":
                key = value.strip().strip("\"'")
    if not key:
        sys.exit("ASK_SECRET is not set. Put it in the environment or in .env.")
    return key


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


def route_turn(chat, model, question, prior):
    """greet, off, explain, or far, from the whole thread.

    None means the reply could not be used. The caller then searches the
    latest message and keeps every earlier turn. An explain turn with nothing
    to explain has an empty search.
    """
    messages = [{"role": "system", "content": ROUTE},
                {"role": "user", "content": transcript(prior, question)}]
    try:
        reply = chat.ask(model, messages, ROUTE_TOKENS)
        if not reply["text"]:
            reply = chat.ask(model, messages, ROUTE_TOKENS)
    except (Stop, Unreachable):
        return None
    parsed = parse_route(reply["text"])
    if parsed is None:
        return None
    if parsed["kind"] == "explain":
        parsed["use"] = kept_indexes(prior, parsed["use"]) if prior else []
        if not far_answer(prior):
            parsed["search"] = ""
            parsed["use"] = []
            return parsed
        parsed["search"] = question_to_repeat(prior, parsed["use"]) or parsed["search"]
        return parsed
    if parsed["kind"] != "far" or not prior:
        if parsed["kind"] == "far":
            parsed["search"] = question
        parsed["use"] = []
        return parsed
    parsed["use"] = kept_indexes(prior, parsed["use"])
    return parsed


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


def boot():
    secret = read_secret()
    name = collection_name(STRATEGY, EMBEDDER)
    client, url = connect()
    if not client.collection_exists(name):
        sys.exit(f"no collection {name} at {url}. Run: uv run index_qdrant.py "
                 f"--strategy {STRATEGY} --model {EMBEDDER}")
    store = Store(Path("data/embeddings") / EMBEDDER, EMBEDDERS[EMBEDDER])
    prepare()
    chat = Chat(read_key(), Path(CACHE))
    return {"secret": secret, "client": client, "name": name, "store": store,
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


@app.get("/health")
def health():
    ready = app.state.ready
    if not ready["client"].collection_exists(ready["name"]):
        raise HTTPException(status_code=503, detail="collection is not there")
    return {"ok": True}


@app.post("/ask")
def ask(body: Ask, authorization: str | None = Header(default=None)):
    ready = app.state.ready
    if not allowed(authorization, ready["secret"]):
        raise HTTPException(status_code=401, detail="unauthorized")
    question, prior = thread_of(body.messages)
    routed = route_turn(ready["chat"], ready["model"], question, prior)
    if routed is not None and routed["kind"] in ("greet", "off"):
        return closed(routed["kind"])
    if routed is not None and routed["kind"] == "explain" and not routed["search"]:
        return ask_first()
    explaining = False
    if routed is not None and routed["kind"] == "far":
        search, shown = routed["search"], [prior[i] for i in routed["use"]]
    elif routed is not None and routed["kind"] == "explain":
        search, shown = routed["search"], [prior[i] for i in routed["use"]]
        explaining = True
    else:
        search, shown = question, prior
    try:
        vector = embed_question(ready["store"], search)
        chunks = context(ready["client"], ready["name"], search, vector)
        if explaining:
            previous = far_answer(shown) or far_answer(prior)
            messages = explain_messages(question, chunks, shown, previous)
        else:
            messages = messages_for(question, chunks, shown)
        reply = ready["chat"].ask(ready["model"], messages, ANSWER_TOKENS)
        if not reply["text"]:
            reply = ready["chat"].ask(ready["model"], messages, ANSWER_TOKENS)
    except (Stop, Unreachable) as problem:
        raise HTTPException(status_code=502, detail=str(problem)) from problem
    text = reply["text"] or ""
    return {"answer": text, "refused": refused(text),
            "excerpts": [excerpt(n, chunk) for n, chunk in enumerate(chunks, 1)],
            "citations": cited(text)}


def main():
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
