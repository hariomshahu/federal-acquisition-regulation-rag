#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=2.3"]
# ///
# The dependency is that of search_dense.py, which this imports the key reader from.
"""
Rerank the top 50 of a run that is already on disk.

    uv run rerank.py --probe
    uv run rerank.py
    uv run rerank.py --gold data/gold/pairs.jsonl --runs data/runs/pairs \\
                     --output data/runs/rerank_pairs

The retriever is left as it is. This only reorders the chunks it already
returned, so a passage that was not in the top 50 stays missing. The model
is cohere/rerank-v3.5, through the same gateway as the embedding models
(AI_GATEWAY_API_KEY). Each chunk is sent as its header and its text, which
is what the dense runs were embedded with.

Writes a run file in the format of search_bm25.py, so score_runs.py can
score it:

    rerank_cohere.paragraph.header_text.<split>.jsonl

For a question with two labeled passages it also counts how often both are
inside the first 600 words, the cut answer_far.py uses. score_runs.py counts
a hit as soon as one passage is found, which is the wrong number for those.

Replies are kept in data/runs/cache/rerank/. A second run makes no API call.
"""

import argparse
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from score_runs import WORD_BUDGETS, is_hit, load_chunks, metrics, read_jsonl
from search_dense import Stop, Unreachable, read_key

API_URL = "https://ai-gateway.vercel.sh/v2/rerank"
RERANKER = {"id": "cohere/rerank-v3.5", "provider": "bedrock", "price": 2.00}
# The gateway serves this model from Bedrock, not from Cohere directly.
# what one search costs at list price, in dollars. The gateway's own figure
# is used when it sends one.
RUN_NAME = "dense_voyage4l.paragraph.header_text"   # the ranking retrieve() gives
WORKERS = 4
TOP = 50


def run_path(folder, split):
    return folder / f"{RUN_NAME}.{split}.jsonl"


def document(chunk):
    """The text the reranker reads: the same header the embedding run had."""
    return chunk["header"] + "\n" + chunk["text"]


def excerpts(chunk_ids, chunks, words):
    """The chunk ids answer_far.py would hand to a model, best first."""
    picked, used = [], 0
    for chunk_id in chunk_ids:
        used += chunks[chunk_id]["words"]
        if used > words and picked:
            break
        picked.append(chunk_id)
    return picked


def both_in(questions, ranking, chunks, words):
    """Questions whose every labeled passage is among the excerpts."""
    got = 0
    by_kind = {}
    for item in questions:
        have = excerpts(ranking[item["id"]], chunks, words)
        ok = all(any(is_hit(chunks[c], {"relevant": [label]}) for c in have)
                 for label in item["relevant"])
        got += ok
        if "kind" in item:
            kind = by_kind.setdefault(item["kind"], [0, 0])
            kind[0] += 1
            kind[1] += ok
    return got, by_kind


def first_hits(questions, ranking, chunks):
    """What score_runs.py would say about this ranking, for one labeled passage."""
    from score_runs import first_hit

    found = [first_hit(ranking[item["id"]], chunks, item) for item in questions]
    return metrics(found)


class Reranker:
    """One rerank request per question, kept on disk."""

    def __init__(self, key, cache):
        self.key = key
        self.cache = cache
        cache.mkdir(parents=True, exist_ok=True)
        self.cost = 0.0
        self.calls = 0
        self.from_cache = 0
        self.lock = threading.Lock()

    def order(self, question, chunk_ids, chunks):
        """The same chunk ids, best first, with the reranker's score."""
        docs = [document(chunks[c]) for c in chunk_ids]
        # the chunk text is part of the key, so a rebuilt chunk file is not served stale
        name = json.dumps([RERANKER["id"], question, chunk_ids, docs], ensure_ascii=False)
        path = self.cache / (hashlib.sha256(name.encode()).hexdigest()[:32] + ".json")
        if path.is_file():
            saved = json.loads(path.read_text(encoding="utf-8"))
            with self.lock:
                self.from_cache += 1
            return saved["results"]

        body = {"model": RERANKER["id"], "query": question, "documents": docs,
                "top_n": len(docs),
                "providerOptions": {"gateway": {"only": [RERANKER["provider"]]}}}
        status, headers, payload = self._post(body)
        if status != 200:
            message = " ".join(str((payload.get("error") or payload).get("message")
                                   or payload).split())[:240]
            if status == 402:
                raise Stop(f"no credits left on the gateway account ({message})")
            if status == 401:
                sys.exit(f"The gateway refused the key (401): {message}")
            raise Unreachable(f"{status}: {message}")

        ranked = payload.get("results") or []
        if not ranked or any("index" not in row for row in ranked):
            raise Unreachable(f"no ranking in the reply: {str(payload)[:200]}")
        by_index = {}
        for row in ranked:
            index = row["index"]
            if not 0 <= index < len(chunk_ids) or index in by_index:
                raise Unreachable(f"reranker returned index {index} for {len(chunk_ids)} chunks")
            by_index[index] = row.get("relevance_score", 0)
        # best score first. A chunk the reranker left out keeps its old place.
        order = sorted(by_index, key=lambda i: -by_index[i])
        order += [i for i in range(len(chunk_ids)) if i not in by_index]
        results = [{"chunk_id": chunk_ids[i], "score": round(float(by_index.get(i, 0)), 4)}
                   for i in order]

        meta = payload.get("providerMetadata") or {}
        gateway = meta.get("gateway") or {}
        cost = float(gateway.get("cost") or RERANKER["price"] / 1000)
        saved = {"results": results, "cost": cost,
                 "provider": (gateway.get("routing") or {}).get("finalProvider")}
        tmp = path.with_suffix(".writing")
        tmp.write_text(json.dumps(saved), encoding="utf-8")
        tmp.replace(path)
        with self.lock:
            self.cost += cost
            self.calls += 1
        return results

    def _post(self, body):
        failures = 0
        while True:
            request = urllib.request.Request(
                API_URL, data=json.dumps(body).encode(),
                headers={"Authorization": f"Bearer {self.key}",
                         "Content-Type": "application/json", "User-Agent": "far-rag/1.0"})
            try:
                with urllib.request.urlopen(request, timeout=180) as r:
                    return r.status, r.headers, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "replace")
                try:
                    payload = json.loads(raw)
                except ValueError:
                    payload = {"error": {"message": raw[:300]}}
                if not isinstance(payload, dict):
                    payload = {}
                if e.code == 429 or e.code >= 500:
                    failures += 1
                    if failures > 6:
                        raise Stop(f"gateway error {e.code} after {failures - 1} retries")
                    wait = e.headers.get("retry-after")
                    time.sleep(float(wait) if wait else 2 ** failures)
                    continue
                return e.code, e.headers, payload
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                failures += 1
                if failures > 5:
                    raise Stop(f"cannot reach the gateway: {e}")
                time.sleep(2 ** failures)


def ranking_of(lines):
    return {line["id"]: [r["chunk_id"] for r in line["results"]] for line in lines}


def report(title, questions, ranking, chunks):
    """Print the baseline number and the new one in the same terms."""
    print(f"  {title}")
    if questions and "kind" in questions[0]:
        got, by_kind = both_in(questions, ranking, chunks, WORD_BUDGETS[1])
        wider, _ = both_in(questions, ranking, chunks, WORD_BUDGETS[2])
        top = sum(1 for item in questions
                  if all(any(is_hit(chunks[c], {"relevant": [label]})
                             for c in ranking[item["id"]][:TOP])
                         for label in item["relevant"]))
        print(f"    both passages in {WORD_BUDGETS[1]} words: {got} of {len(questions)}"
              f"    in {WORD_BUDGETS[2]}: {wider}    in the top {TOP}: {top}")
        for kind, (n, ok) in by_kind.items():
            print(f"      {kind:<14} {ok} of {n}")
        return
    scores = first_hits(questions, ranking, chunks)
    print(f"    hit@1 {scores['hit@1']:.1%}    "
          f"in {WORD_BUDGETS[1]} words {scores['hit_in_600_words']:.1%}    "
          f"in {WORD_BUDGETS[2]} words {scores['hit_in_1200_words']:.1%}")


def parse_args():
    ap = argparse.ArgumentParser(description="Rerank the top 50 of an existing run.")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--runs", type=Path, default=Path("data/runs"),
                    help="folder that holds the run to rerank")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks/paragraph.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/runs/rerank"))
    ap.add_argument("--cache", type=Path, default=Path("data/runs/cache/rerank"))
    ap.add_argument("--split", choices=("dev", "test"), default="dev")
    ap.add_argument("--probe", action="store_true", help="rerank one question and stop")
    return ap.parse_args()


def main():
    args = parse_args()
    source = run_path(args.runs, args.split)
    for path in (args.gold, source, args.chunks):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    if args.split == "test":
        print("warning: these are the test questions. Use them for final numbers only, "
              "all tuning belongs on dev.", file=sys.stderr)

    questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
    if args.probe:
        questions = questions[:1]
    wanted = {q["id"] for q in questions}
    lines = [line for line in read_jsonl(source) if line["id"] in wanted]
    by_id = {line["id"]: line for line in lines}
    missing = [q["id"] for q in questions if q["id"] not in by_id]
    if missing:
        print(f"error: {source.name} has no ranking for {missing[0]} and "
              f"{len(missing) - 1} more", file=sys.stderr)
        return 2
    questions = [q for q in questions if q["id"] in by_id]

    chunks = {}
    for chunk_id, chunk in load_chunks(args.chunks).items():
        chunks[chunk_id] = chunk
    # load_chunks keeps only what the scorer needs. The reranker needs the words.
    full = {c["chunk_id"]: c for c in read_jsonl(args.chunks)}
    for chunk_id, chunk in chunks.items():
        chunk["header"] = full[chunk_id]["header"]
        chunk["text"] = full[chunk_id]["text"]

    before = ranking_of(lines)
    print(f"{len(questions)} {args.split} questions, {source.name}")
    report("before", questions, before, chunks)

    reranker = Reranker(read_key(), args.cache)
    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            jobs = {q["id"]: pool.submit(reranker.order, q["question"], before[q["id"]], full)
                    for q in questions}
            ordered = {}
            for question_id, job in jobs.items():
                ordered[question_id] = job.result()
    except (Stop, Unreachable) as problem:
        print(f"error: {problem}\nThe replies so far are on disk. Run the same command "
              "again to go on from there.", file=sys.stderr)
        return 2

    after = {question_id: [r["chunk_id"] for r in rows] for question_id, rows in ordered.items()}
    report("reranked", questions, after, chunks)
    print(f"  {reranker.calls} API calls, {reranker.from_cache} from cache, "
          f"${reranker.cost:.4f}")

    if args.probe:
        question = questions[0]
        print(f"\n  {question['id']}")
        print(f"  {question['question']}")
        for row in ordered[question["id"]][:5]:
            print(f"    {row['score']:.4f}  {row['chunk_id']}")
        return 0

    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / f"rerank_cohere.paragraph.header_text.{args.split}.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for question in questions:
            line = {"id": question["id"], "results": ordered[question["id"]]}
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(f"  wrote      {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
