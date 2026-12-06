#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
"""
Time the dense search in Qdrant with several questions in flight at once.

    uv run bench_qdrant.py                        1, 5, 20 and 50 clients
    uv run bench_qdrant.py --clients 1 10 100 --rounds 10

search_qdrant.py times one question at a time. Here a number of clients ask
at the same moment, each sending its next question as soon as the answer to
the last one is in. The same questions go through the exact search and
through the HNSW index, so the two can be compared at every load.

The question is the one retrieve() sends: the dev questions of the gold file,
their vectors from data/embeddings/, 60 hits asked for, chunk id and order
back. Every question is sent --rounds times at every number of clients.

Two times are kept per query. What the client waited, from sending the
request to having read the answer, and what Qdrant says it spent on it (the
"time" field of the answer). The client and Qdrant are on the same machine
here and share its cores, so the first is the upper bound.

The numbers go to data/eval/qdrant_load.json.
"""

import argparse
import http.client
import json
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from index_qdrant import DENSE, collection_name, connect, setting
from search_dense import MODELS, STRATEGIES, Stop, Store, read_jsonl
from search_qdrant import HNSW_EF, MARGIN, TOP, question_vectors

CLIENTS = (1, 5, 20, 50)    # questions in flight at once
ROUNDS = 5                  # times every question is sent at each number of clients


def request_body(vector, top, exact, ef):
    """The dense query of search_qdrant.py, as the JSON that goes over the wire."""
    params = {"exact": True} if exact else {"hnsw_ef": ef}
    return json.dumps({"query": vector.tolist(), "using": DENSE, "limit": top + MARGIN,
                       "params": params, "with_payload": ["chunk_id", "order"]}).encode()


def client(url, path, headers, bodies, start):
    """One client: its questions one after the other, over one connection.

    Returns the milliseconds it waited for each answer, and the milliseconds
    Qdrant reported.
    """
    address = urlsplit(url)
    secure = address.scheme == "https"
    connection = (http.client.HTTPSConnection if secure else http.client.HTTPConnection)(
        address.hostname, address.port or (443 if secure else 80), timeout=60)
    connection.connect()
    start.wait(30)              # all clients begin together
    waited, inside = [], []
    for body in bodies:
        began = time.perf_counter()
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        answer = response.read()
        waited.append((time.perf_counter() - began) * 1000)
        if response.status != 200:
            said = answer[:200].decode("utf-8", "replace")
            raise Stop(f"Qdrant answered {response.status}: {said}")
        inside.append(json.loads(answer)["time"] * 1000)
    connection.close()
    return waited, inside


def run(url, path, headers, bodies, clients):
    """All bodies, shared out over this many clients.

    Returns what the clients waited, what Qdrant reported, and queries per second.
    """
    start = threading.Barrier(clients + 1)
    with ThreadPoolExecutor(clients) as pool:
        jobs = [pool.submit(client, url, path, headers, bodies[i::clients], start)
                for i in range(clients)]
        try:
            start.wait(30)
        except threading.BrokenBarrierError:
            pass                # a client failed before the start, its job says why
        began = time.perf_counter()
        done = [job.result() for job in jobs]
        took = time.perf_counter() - began
    waited = sorted(t for w, _ in done for t in w)
    inside = sorted(t for _, i in done for t in i)
    return waited, inside, len(bodies) / took


def summary(ordered):
    return {"median": round(statistics.median(ordered), 2),
            "p95": round(ordered[int(0.95 * (len(ordered) - 1))], 2),
            "slowest": round(ordered[-1], 2)}


def parse_args():
    ap = argparse.ArgumentParser(description="Time the dense search in Qdrant under load.")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/eval"),
                    help="folder for qdrant_load.json")
    ap.add_argument("--embeddings", type=Path, default=Path("data/embeddings"),
                    help="where search_dense.py keeps the vectors")
    ap.add_argument("--strategy", choices=STRATEGIES, default="paragraph")
    ap.add_argument("--model", choices=tuple(MODELS), default="voyage4l")
    ap.add_argument("--clients", type=int, nargs="+", default=list(CLIENTS),
                    help="how many questions are in flight at once (default: 1 5 20 50)")
    ap.add_argument("--rounds", type=int, default=ROUNDS,
                    help=f"times every question is sent at each load (default: {ROUNDS})")
    ap.add_argument("--top", type=int, default=TOP, help="chunks kept per question")
    ap.add_argument("--ef", type=int, default=HNSW_EF,
                    help=f"hnsw_ef of the HNSW search (default: {HNSW_EF})")
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.gold, args.embeddings / args.model):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    if min(args.clients) < 1 or args.rounds < 1:
        print("error: --clients and --rounds have to be 1 or more", file=sys.stderr)
        return 2
    name = collection_name(args.strategy, args.model)

    try:
        qdrant, url = connect()
        if not qdrant.collection_exists(name):
            raise Stop(f"no collection {name} at {url}. Run: uv run index_qdrant.py "
                       f"--strategy {args.strategy} --model {args.model}")
        info = qdrant.get_collection(name)
        questions = [q for q in read_jsonl(args.gold) if q["split"] == "dev"]
        vectors = question_vectors(Store(args.embeddings / args.model, MODELS[args.model]),
                                   questions, args.gold, "data/runs")
    except Stop as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    path = f"/collections/{name}/points/query"
    headers = {"Content-Type": "application/json"}
    if setting("QDRANT_API_KEY"):
        headers["api-key"] = setting("QDRANT_API_KEY")
    searches = {"exact": ("dense, exact", True), "hnsw": (f"dense, HNSW with ef {args.ef}", False)}

    print(f"{name} at {url}: {info.points_count:,} points, {len(questions)} dev questions, "
          f"each sent {args.rounds} times")
    results = {}
    try:
        for kind, (label, exact) in searches.items():
            once = [request_body(v, args.top, exact, args.ef) for v in vectors]
            run(url, path, headers, once, min(5, len(once)))        # warm up, not counted
            print(f"\n  {label}")
            print(f"  {'clients':>7} {'queries/s':>10}   {'waited: median':>14} {'p95':>7} "
                  f"{'slowest':>8}   {'in Qdrant: median':>17} {'p95':>7}")
            results[kind] = {}
            for clients in args.clients:
                waited, inside, rate = run(url, path, headers, once * args.rounds, clients)
                row = results[kind][str(clients)] = {
                    "queries": len(waited), "queries_per_second": round(rate),
                    "waited_ms": summary(waited), "in_qdrant_ms": summary(inside)}
                print(f"  {clients:>7} {row['queries_per_second']:>10,}   "
                      f"{row['waited_ms']['median']:>14.1f} {row['waited_ms']['p95']:>7.1f} "
                      f"{row['waited_ms']['slowest']:>8.1f}   "
                      f"{row['in_qdrant_ms']['median']:>17.1f} {row['in_qdrant_ms']['p95']:>7.1f}")
    except Stop as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    report = {
        "collection": name, "qdrant": qdrant.info().version, "points": info.points_count,
        "segments": info.segments_count, "indexed_vectors": info.indexed_vectors_count,
        "gold": str(args.gold), "split": "dev", "questions": len(questions),
        "rounds": args.rounds, "top": args.top, "hnsw_ef": args.ef, "searches": results,
        "note": "Each client sends its next query when the answer to the last one is in. "
                "waited_ms is from sending the request to having read the answer, "
                "in_qdrant_ms is the time field of the answer. Client and Qdrant are on "
                "the same machine.",
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "qdrant_load.json").write_text(json.dumps(report, indent=1) + "\n",
                                                  encoding="utf-8")
    print(f"\n  wrote      {args.output / 'qdrant_load.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
