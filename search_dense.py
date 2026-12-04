#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=2.3"]
# ///
# numpy 2.0, the last one for Python 3.9, warns of an overflow in every matrix
# product on Apple silicon. The numbers are right, the warning is not.
"""
Dense retrieval over the chunk files, with four hosted embedding models.

    uv run search_dense.py --probe              three texts per model, to see that each one answers
    uv run search_dense.py                      all models, all three chunk files, dev questions
    uv run search_dense.py --model qwen8b       one model
    uv run search_dense.py --strategy merged    one chunk file
    uv run search_dense.py --split test         the test questions, for final numbers only

Nothing is embedded on this machine. Every model is called through the Vercel
AI Gateway, which needs AI_GATEWAY_API_KEY in the environment or in .env.

Reads data/chunks/*.jsonl and the questions of one split out of
data/gold/gold.jsonl. Writes one run file per model and chunk file into
data/runs/, in the format of search_bm25.py:

    dense_<model>.<strategy>.header_text.<split>.jsonl

The header line is embedded together with the text. One model also gets runs
on the text alone, to see what the header is worth.

Vectors are kept in data/embeddings/<model>/, so a text is paid for once. A
second run makes no API call. When the credits run out the script stops, and
the next run goes on from what is on disk.

The search is exact: a dot product of the question with every chunk. With
under 14,000 chunks per file there is nothing an index could save.
"""

import argparse
import hashlib
import json
import os
import random
import socket
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

API_URL = "https://ai-gateway.vercel.sh/v1/embeddings"
KEY_NAME = "AI_GATEWAY_API_KEY"

STRATEGIES = ("paragraph", "merged", "section")
TOP = 50

# Every model at its default vector size. "question" and "chunk" are what the
# provider wants to be told about a text: these models embed a question
# differently from the passage that answers it. Qwen has no such switch and
# takes an instruction in front of the question instead, the one from its
# model card.
# "provider" pins the model to one host. The same weights served by two hosts
# need not give the same vectors, and one index should not mix them.
MODELS = {
    "voyage4l": {
        "id": "voyage/voyage-4-large", "provider": "voyage", "price": 0.12,
        "question": {"voyage": {"inputType": "query"}},
        "chunk": {"voyage": {"inputType": "document"}},
    },
    "cohere5": {
        "id": "cohere/embed-v5.0-pro", "provider": "cohere", "price": 0.12,
        "question": {"cohere": {"inputType": "search_query"}},
        "chunk": {"cohere": {"inputType": "search_document"}},
    },
    "gemini001": {
        "id": "google/gemini-embedding-001", "provider": "google", "price": 0.15,
        "question": {"google": {"taskType": "RETRIEVAL_QUERY"}},
        "chunk": {"google": {"taskType": "RETRIEVAL_DOCUMENT"}},
    },
    "qwen8b": {
        "id": "alibaba/qwen3-embedding-8b", "provider": "deepinfra", "price": 0.01,
        "question_prefix": "Instruct: Given a web search query, retrieve relevant "
                           "passages that answer the query\nQuery:",
    },
}
TEXT_ONLY_MODEL = "voyage4l"    # the one model that also gets runs without the header

BATCH = 64          # texts per request, under the limit of every provider (Cohere: 96)
WORKERS = 4         # requests in flight
SAVE_EVERY = 2048   # new vectors between two writes to disk
OWN_TEXT_CHUNKS = 20
TIE = 0.001         # cosines this close are the same text but for a few words
SEED = 202601


class Stop(Exception):
    """The whole run cannot go on, e.g. the credits are used up."""


class Unreachable(Exception):
    """This model cannot be used. The others still can."""


def read_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_key():
    key = os.environ.get(KEY_NAME)
    env = Path(".env")
    if not key and env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == KEY_NAME:
                key = value.strip().strip("\"'")
    if not key:
        sys.exit(f"{KEY_NAME} is not set. Put it in the environment or in .env.")
    return key


class Gateway:
    """The embeddings endpoint of the Vercel AI Gateway."""

    def __init__(self, key):
        self.key = key

    def embed(self, model, kind, texts):
        """One vector per text, and what the request used.

        kind is "question" or "chunk". The texts go out as they are, a
        question prefix has to be on them already.
        """
        options = dict(model.get(kind) or {})
        options["gateway"] = {"only": [model["provider"]]}
        body = {"model": model["id"], "input": texts, "providerOptions": options}
        failures = 0

        while True:
            try:
                status, headers, payload = self._post(body)
            except (urllib.error.URLError, socket.timeout, ConnectionError) as e:
                failures += 1
                if failures > 5:
                    raise Stop(f"cannot reach the gateway: {e}")
                time.sleep(2 ** failures)
                continue

            if status == 200:
                rows = sorted(payload["data"], key=lambda d: d["index"])
                if len(rows) != len(texts):
                    raise Unreachable(f"{len(texts)} texts sent, {len(rows)} vectors back")
                meta = (payload.get("providerMetadata") or {}).get("gateway") or {}
                tokens = (payload.get("usage") or {}).get("total_tokens", 0)
                return [row["embedding"] for row in rows], {
                    "tokens": tokens,
                    # the gateway says what it charged. Without that, the list price.
                    "cost": float(meta.get("cost") or tokens * model["price"] / 1e6),
                    "provider": (meta.get("routing") or {}).get("finalProvider"),
                }

            error = payload.get("error") or {}
            message = " ".join(str(error.get("message") or payload).split())[:240]
            if status == 402:
                raise Stop(f"no credits left on the gateway account ({message})")
            if status == 401:
                sys.exit(f"The gateway refused the key (401): {message}")
            if status == 429 or status >= 500:
                failures += 1
                if failures > 6:
                    raise Stop(f"gateway error {status} after {failures - 1} retries: {message}")
                wait = headers.get("retry-after")
                time.sleep(float(wait) if wait else 2 ** failures)
            else:
                # 400, 403, 404: a wrong model id, a model this account may not use
                raise Unreachable(f"{status}: {message}")

    def _post(self, body):
        request = urllib.request.Request(
            API_URL, data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
                     "User-Agent": "far-rag/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=180) as r:
                return r.status, r.headers, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"error": {"message": raw[:300]}}
            return e.code, e.headers, payload if isinstance(payload, dict) else {}


class Store:
    """The vectors of one model on disk, so that no text is paid for twice.

    A vector is filed under a hash of the model id, the kind of text and the
    text. The files are numbered, each holds the vectors that were new since
    the one before, as float16. usage.json adds up what the API reported.
    """

    def __init__(self, folder, model):
        self.folder = folder
        self.model = model
        self.vectors = {}       # key -> vector
        self.unsaved = []
        folder.mkdir(parents=True, exist_ok=True)
        self.files = sorted(folder.glob("vectors-[0-9][0-9][0-9][0-9].npz"))
        for path in self.files:
            with np.load(path) as part:
                self.vectors.update(zip(part["keys"].tolist(), part["vectors"]))
        self.usage_path = folder / "usage.json"
        self.usage = {"model": model["id"], "provider": None, "dimensions": None,
                      "calls": 0, "cost": 0.0}
        if self.usage_path.is_file():
            self.usage = json.loads(self.usage_path.read_text(encoding="utf-8"))

    def key(self, kind, text):
        name = json.dumps([self.model["id"], kind, text], ensure_ascii=False)
        return hashlib.sha256(name.encode()).hexdigest()[:32]

    def add(self, keys, kind, texts, vectors, used):
        size = self.usage["dimensions"]
        if any(len(v) != (size or len(v)) for v in vectors):
            raise Unreachable(f"vectors of another size than the {size} in {self.folder}")
        for key, vector in zip(keys, vectors):
            self.vectors[key] = np.asarray(vector, dtype=np.float16)
        self.unsaved += keys

        counts = self.usage.setdefault(kind, {"texts": 0, "words": 0, "tokens": 0})
        counts["texts"] += len(texts)
        counts["words"] += sum(len(t.split()) for t in texts)
        counts["tokens"] += used["tokens"]
        self.usage["calls"] += 1
        self.usage["cost"] = round(self.usage["cost"] + used["cost"], 8)
        self.usage["provider"] = used["provider"] or self.usage["provider"]
        self.usage["dimensions"] = len(vectors[0])
        if len(self.unsaved) >= SAVE_EVERY:
            self.save()

    def save(self):
        if not self.unsaved:
            return
        path = self.folder / f"vectors-{len(self.files):04d}.npz"
        # written under another name first, a half-written file must not be read back
        tmp = self.folder / "writing.npz"
        np.savez(tmp, keys=np.array(self.unsaved),
                 vectors=np.stack([self.vectors[k] for k in self.unsaved]))
        tmp.replace(path)
        self.files.append(path)
        self.unsaved = []
        self.usage_path.write_text(json.dumps(self.usage, indent=1), encoding="utf-8")


def unit(vectors):
    """Rows scaled to length 1, so that a dot product is the cosine."""
    vectors = np.asarray(vectors, dtype=np.float32)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)


def as_sent(model, kind, texts):
    prefix = model.get("question_prefix", "") if kind == "question" else ""
    return [prefix + t for t in texts]


def embed(gateway, store, kind, texts, label=""):
    """Unit vectors for these texts, in their order. Only new texts are sent."""
    texts = as_sent(store.model, kind, texts)
    keys = [store.key(kind, t) for t in texts]
    new = {}
    for key, text in zip(keys, texts):
        if key not in store.vectors:
            new[key] = text
    new = list(new.items())
    batches = [new[i:i + BATCH] for i in range(0, len(new), BATCH)]

    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = [pool.submit(gateway.embed, store.model, kind, [t for _, t in batch])
                for batch in batches]
        try:
            done = 0
            for batch, job in zip(batches, jobs):
                vectors, used = job.result()
                store.add([k for k, _ in batch], kind, [t for _, t in batch], vectors, used)
                done += len(batch)
                if label and (done % SAVE_EVERY < BATCH or done == len(new)):
                    print(f"    {label}: {done:,} of {len(new):,} new {kind}s embedded",
                          flush=True)
        except BaseException:
            for job in jobs:
                job.cancel()
            raise
        finally:
            store.save()
    # read back out of the store, so that a first run and a rerun search the same numbers
    return unit(np.stack([store.vectors[k] for k in keys]))


def search(chunk_ids, chunk_vectors, question_vectors, top):
    """The `top` nearest chunks for every question, as (chunk id, score) pairs."""
    top = min(top, len(chunk_ids))
    scores = question_vectors @ chunk_vectors.T
    ranked = []
    for row in scores:
        best = np.argpartition(-row, top - 1)[:top]
        pairs = sorted(((round(float(row[i]), 4), int(i)) for i in best),
                       key=lambda p: (-p[0], p[1]))      # ties in the order of the FAR
        ranked.append([(chunk_ids[i], score) for score, i in pairs])
    return ranked


def own_text_check(gateway, store, texts, chunk_vectors):
    """A chunk's own text, sent as a question, has to bring back that chunk.

    If it does not, questions and chunks did not end up in the same space, or
    the vectors got mixed up on the way. Returns how many of the sample passed.

    Level with the best counts as passed. The alternates of a clause repeat a
    paragraph with a few words changed, and no model tells those apart.
    """
    seen, sample = set(), []
    for i, text in enumerate(texts):
        if len(text.split()) >= 40 and text not in seen:
            sample.append(i)
        seen.add(text)
    sample = random.Random(SEED).sample(sample, OWN_TEXT_CHUNKS)
    vectors = embed(gateway, store, "question", [texts[i] for i in sample])
    scores = vectors @ chunk_vectors.T
    return sum(1 for i, row in zip(sample, scores) if row[i] >= row.max() - TIE)


def probe(gateway, names, question, chunk):
    """Three texts per model, before any money is spent on the chunk files.

    Shows that the model id answers, the size of its vectors, and that the
    question/chunk setting arrives: the same text embedded both ways must not
    give the same vector.
    """
    print(f"question: {question}")
    print(f"chunk:    {chunk[:90]}...")
    failed = []
    for name in names:
        model = MODELS[name]
        try:
            (as_question,), used = gateway.embed(
                model, "question", as_sent(model, "question", [question]))
            as_chunk, passage = unit(gateway.embed(model, "chunk", [question, chunk])[0])
        except (Unreachable, Stop) as problem:
            print(f"  {name:<10} NOT REACHED  {model['id']}: {problem}")
            failed.append(name)
            continue
        as_question = unit([as_question])[0]
        both_ways = float(as_question @ as_chunk)
        print(f"  {name:<10} {model['id']:<30} via {used['provider']}, "
              f"{len(as_question)} dimensions, question to its chunk {as_question @ passage:.3f}, "
              f"question embedded both ways {both_ways:.4f}")
        if both_ways > 0.9999:
            print(f"  {name:<10} the question/chunk setting is NOT honoured")
            failed.append(name)
    return 1 if failed else 0


def print_usage(names, stores):
    print("\n  what the API reported, all runs so far")
    print(f"  {'':<10} {'provider':<10} {'dims':>5} {'chunk texts':>12} {'tokens':>11} "
          f"{'per word':>9} {'cost':>8}")
    for name in names:
        usage = stores[name].usage if name in stores else {}
        chunks = usage.get("chunk")
        if not chunks:
            continue
        tokens = chunks["tokens"] + usage.get("question", {}).get("tokens", 0)
        print(f"  {name:<10} {usage['provider'] or '':<10} {usage['dimensions']:>5} "
              f"{chunks['texts']:>12,} {tokens:>11,} "
              f"{chunks['tokens'] / chunks['words']:>9.2f} {'$%.3f' % usage['cost']:>8}")


def parse_args():
    ap = argparse.ArgumentParser(description="Dense retrieval with hosted embedding models.")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/runs"), help="output folder")
    ap.add_argument("--embeddings", type=Path, default=Path("data/embeddings"),
                    help="where the vectors are kept")
    ap.add_argument("--model", choices=tuple(MODELS), help="one model (default: all)")
    ap.add_argument("--strategy", choices=STRATEGIES, help="one chunk file (default: all)")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="which questions to run (default: dev)")
    ap.add_argument("--top", type=int, default=TOP, help="chunks kept per question")
    ap.add_argument("--probe", action="store_true",
                    help="send three texts to every model and stop")
    return ap.parse_args()


def main():
    args = parse_args()
    names = [args.model] if args.model else list(MODELS)
    strategies = [args.strategy] if args.strategy else STRATEGIES
    for path in [args.gold] + [args.chunks / f"{s}.jsonl" for s in strategies]:
        if not path.is_file():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 2

    questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
    chunk_files = {s: read_jsonl(args.chunks / f"{s}.jsonl") for s in strategies}
    gateway = Gateway(read_key())

    if args.probe:
        # a dev question and the chunk that holds its answer
        chunks = chunk_files[strategies[0]]
        question = next(q for q in questions if q["relevant"][0]["block_ids"])
        block = question["relevant"][0]["block_ids"][0]
        chunk = next(c for c in chunks if block in c["block_ids"])
        return probe(gateway, names, question["question"],
                     chunk["header"] + "\n" + chunk["text"])

    if args.split == "test":
        print("warning: these are the test questions. Use them for final numbers only, "
              "all tuning belongs on dev.", file=sys.stderr)

    args.output.mkdir(parents=True, exist_ok=True)
    print(f"dense, {len(names)} model{'s' if len(names) != 1 else ''}, "
          f"{len(questions)} {args.split} questions, top {args.top}")
    stores, unreached, bad, stopped = {}, [], [], None
    for name in names:
        store = stores[name] = Store(args.embeddings / name, MODELS[name])
        calls = store.usage["calls"]
        print(f"  {name}  ({MODELS[name]['id']})", flush=True)
        try:
            asked = embed(gateway, store, "question", [q["question"] for q in questions])
            for strategy in strategies:
                chunks = chunk_files[strategy]
                ids = [c["chunk_id"] for c in chunks]
                for fields in ("header_text", "text"):
                    if fields == "text" and name != TEXT_ONLY_MODEL:
                        continue
                    if fields == "header_text":
                        texts = [c["header"] + "\n" + c["text"] for c in chunks]
                    else:
                        texts = [c["text"] for c in chunks]
                    vectors = embed(gateway, store, "chunk", texts, f"{strategy} {fields}")
                    ranked = search(ids, vectors, asked, args.top)
                    path = args.output / f"dense_{name}.{strategy}.{fields}.{args.split}.jsonl"
                    with path.open("w", encoding="utf-8") as f:
                        for q, results in zip(questions, ranked):
                            f.write(json.dumps({"id": q["id"], "results": [
                                {"chunk_id": c, "score": s} for c, s in results]}) + "\n")
                    line = f"    {path.name:<48} {len(chunks):>6} chunks"
                    if strategy == strategies[0] and fields == "header_text":
                        passed = own_text_check(gateway, store, texts, vectors)
                        line += f", own-text check {passed}/{OWN_TEXT_CHUNKS}"
                        if passed < OWN_TEXT_CHUNKS:
                            bad.append(name)
                    print(line, flush=True)
        except Unreachable as problem:
            print(f"    NOT REACHED: {problem}", flush=True)
            unreached.append(name)
        except Stop as problem:
            stopped = str(problem)
        except KeyboardInterrupt:
            stopped = "interrupted"
        new_calls = store.usage["calls"] - calls
        print(f"    {new_calls} API call{'s' if new_calls != 1 else ''}, "
              f"{len(store.vectors):,} vectors in {store.folder}", flush=True)
        if stopped:
            break

    print_usage(names, stores)
    print(f"\n  wrote      {args.output}/")
    if stopped:
        print(f"  stopped early: {stopped}")
        print("  What was embedded is on disk. Run the same command again to go on from there.")
        return 2
    if unreached:
        print(f"  no runs for {', '.join(unreached)}: the model could not be reached. "
              "Nothing was put in its place.")
    if bad:
        print(f"  FAILED own-text check for {', '.join(bad)}", file=sys.stderr)
    return 1 if unreached or bad else 0


if __name__ == "__main__":
    sys.exit(main())
