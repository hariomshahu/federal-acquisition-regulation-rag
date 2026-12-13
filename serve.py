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
The last message has to be from the user. Retrieval and the 600-word cut
use only that message. Earlier messages are sent along, capped, so a
follow-up can refer to them. The excerpts of this turn are what the model
may cite. Nothing about the thread is written down.
"""

import hmac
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
PRIOR_MESSAGES = 6       # how many messages before the latest one are sent to the model
CACHE = "data/answers/cache"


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
    """The latest user message, and the few turns before it.

    messages is a list of {role, content}. The last one has to be from the
    user, and the roles have to alternate. A message over MAX_WORDS is rejected.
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
    prior = clean[-(PRIOR_MESSAGES + 1):-1]
    if prior and prior[0]["role"] == "assistant":
        prior = prior[1:]
    return clean[-1]["content"], prior


def messages_for(question, chunks, prior):
    """The single-question prompt, with the earlier turns placed before the excerpts.

    With no earlier turns this is prompt(), so a first question is the same
    request answer_far.py would send.
    """
    if not prior:
        return prompt(question, chunks)
    solo = prompt(question, chunks)
    return [solo[0], *prior, solo[1]]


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
    try:
        vector = embed_question(ready["store"], question)
        chunks = context(ready["client"], ready["name"], question, vector)
        messages = messages_for(question, chunks, prior)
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
