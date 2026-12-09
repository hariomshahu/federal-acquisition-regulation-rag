#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
"""
Search the Qdrant collection, and check it against the runs it has to repeat.

    uv run search_qdrant.py                       the dev questions
    uv run search_qdrant.py --gold data/gold/hard.jsonl --runs data/runs/hard \\
                            --output data/eval/hard
    uv run search_qdrant.py --ask "When must 52.215-19 be inserted?"

retrieve() is the retriever that came out of the experiments. The nearest
chunks by the dense vector, and if the question names a section or clause
("52.216-8", "19.1406") the BM25 ranking fused in at half weight. Both
rankings come from Qdrant. The fusion is fuse() of fuse_runs.py, here in
Python, because that is the formula the weight was picked with. Then hop.py
follows the section a top chunk cites and the defined term it uses, and
puts those chunks in after the first 250 words.

For the questions of a gold file it writes three runs into data/runs/

    qdrant_dense_<model>.<strategy>.header_text.<split>.jsonl      dense only
    qdrant_bm25.<strategy>.header_text.<split>.jsonl               BM25 only
    qdrant_numbered_<model>.<strategy>.header_text.<split>.jsonl   before the hop

and compares each with the run of search_dense.py, search_bm25.py and
fuse_runs.py that it should be equal to. The dense search is done twice, with
the HNSW index and exact, so that what the index loses can be told apart
from a mistake in the vectors. Agreement and the time per query go to
data/eval/qdrant.json. score_runs.py scores the three runs like any other.

The HNSW search keeps 256 candidates (hnsw_ef). Left to Qdrant it gave the
results of 100, and a few questions lost a chunk out of their first ten. With
256 none did. Both are in the table that is printed, --ef tries another value.

The question vectors are read from data/embeddings/, where search_dense.py
left them. Only --ask calls the embedding API, for a question that is new.
"""

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from qdrant_client import models

from fuse_runs import FAR_NUMBER, fuse
from hop import apply
from index_qdrant import DENSE, SPARSE, collection_name, connect, point_id, token_id
from search_bm25 import tokens
from search_dense import (MODELS, STRATEGIES, TOP, Gateway, Stop, Store, Unreachable,
                          as_sent, read_jsonl, read_key, unit)

BM25_WEIGHT = 0.5       # what a BM25 rank counts against a dense rank, from sweep_fusion.py
HNSW_EF = 256           # candidates the HNSW search keeps. Qdrant's own setting is lower.
MARGIN = 10             # hits asked for beyond the cut, so that a tie at the cut can be settled
SHOWN = 5               # chunks printed by --ask
FIELDS = "header_text"  # what index_qdrant.py puts in the collection


def in_order(points, top):
    """(chunk id, score) pairs, best first. Equal scores in the order of the FAR, like the other runs."""
    pairs = sorted(((round(p.score, 4), p.payload["order"], p.payload["chunk_id"])
                    for p in points if p.score > 0), key=lambda p: (-p[0], p[1]))
    return [(chunk_id, score) for score, _, chunk_id in pairs[:top]]


def dense_search(client, name, vector, top, exact=False, ef=HNSW_EF):
    """The nearest chunks by cosine. exact compares with every vector and skips the HNSW index.

    ef=None leaves hnsw_ef to Qdrant.
    """
    found = client.query_points(
        name, query=vector.tolist(), using=DENSE, limit=top + MARGIN,
        search_params=models.SearchParams(exact=exact, hnsw_ef=ef),
        with_payload=["chunk_id", "order"])
    return in_order(found.points, top)


def bm25_search(client, name, question, top):
    """BM25 over the sparse vectors. The question side is how often each word is in it."""
    counts = {}
    for token, n in Counter(tokens(question)).items():
        # a word that is in no chunk matches nothing, so it can go along
        counts[token_id(token)] = counts.get(token_id(token), 0) + n
    if not counts:
        return []
    query = models.SparseVector(indices=list(counts),
                                values=[float(n) for n in counts.values()])
    found = client.query_points(name, query=query, using=SPARSE, limit=top + MARGIN,
                                with_payload=["chunk_id", "order"])
    return in_order(found.points, top)


def fused(client, name, question, vector, top=TOP, ef=HNSW_EF):
    """The dense ranking, and BM25 fused in when the question names a section.

    The scores are those of the fusion, for every question, so that they are
    on one scale. This is the ranking search_qdrant.py compares with the
    earlier runs. retrieve() follows the citation after it.
    """
    dense = [c for c, _ in dense_search(client, name, vector, top, ef=ef)]
    if not FAR_NUMBER.search(question):
        return fuse([], dense, top, 0)
    bm25 = [c for c, _ in bm25_search(client, name, question, top)]
    return fuse(bm25, dense, top, BM25_WEIGHT)


def retrieve(client, name, question, vector, top=TOP, ef=HNSW_EF):
    """The chunks for a question, as (chunk id, score) pairs.

    fused(), then the section a top chunk cites and the defined term it uses.
    A fetched chunk has no fusion score, so its score is 0. The order of the
    list is the ranking.
    """
    ranked = fused(client, name, question, vector, top, ef)
    scores = {chunk_id: score for chunk_id, score in ranked}
    followed = apply(question, [chunk_id for chunk_id, _ in ranked])
    return [(chunk_id, scores.get(chunk_id, 0.0)) for chunk_id in followed[:top]]


def question_vectors(store, questions, gold, runs):
    keys = [store.key("question", text)
            for text in as_sent(store.model, "question", [q["question"] for q in questions])]
    missing = sum(1 for key in keys if key not in store.vectors)
    if missing:
        raise Stop(f"{missing} of {len(questions)} questions have no vector in {store.folder}. "
                   f"Run: uv run search_dense.py --model {store.folder.name} "
                   f"--gold {gold} --output {runs}")
    return unit([store.vectors[key] for key in keys])


def read_scored(path, command):
    """question id -> (chunk id, score) pairs of a run file."""
    if not path.is_file():
        raise Stop(f"no run to compare with: {path}. Run: uv run {command}")
    return {record["id"]: [(r["chunk_id"], r["score"]) for r in record["results"]]
            for record in read_jsonl(path)}


def agreement(run, reference):
    """How far two runs of the same questions are the same."""
    first = in_order_10 = same_10 = shared = total = 0
    gap, differ = 0.0, []
    for question_id, theirs in reference.items():
        mine = run[question_id]
        ids, their_ids = [c for c, _ in mine], [c for c, _ in theirs]
        first += ids[:1] == their_ids[:1]
        in_order_10 += ids[:10] == their_ids[:10]
        if set(ids[:10]) == set(their_ids[:10]):
            same_10 += 1
        else:
            differ.append(question_id)
        shared += len(set(ids) & set(their_ids))
        total += len(their_ids)
        scores = dict(theirs)
        gap = max([gap] + [abs(s - scores[c]) for c, s in mine if c in scores])
    return {"questions": len(reference), "same_first": first,
            "same_top10_in_order": in_order_10, "same_top10": same_10,
            "top10_differs": differ, "shared_of_top": round(shared / max(total, 1), 4),
            "largest_score_gap": round(gap, 6)}


def write_run(path, questions, run):
    with path.open("w", encoding="utf-8") as f:
        for q in questions:
            f.write(json.dumps({"id": q["id"], "results": [
                {"chunk_id": c, "score": s} for c, s in run[q["id"]]]}) + "\n")


def ask(client, name, store, question, top, ef):
    """One question, typed in. Prints the chunks it brings back."""
    (text,) = as_sent(store.model, "question", [question])
    key = store.key("question", text)
    if key in store.vectors:
        vector = store.vectors[key]
    else:
        (vector,), _ = Gateway(read_key()).embed(store.model, "question", [text])
    started = time.perf_counter()
    results = retrieve(client, name, question, unit([vector])[0], top, ef)[:SHOWN]
    took = (time.perf_counter() - started) * 1000

    points = client.retrieve(name, ids=[point_id(c) for c, _ in results], with_payload=True)
    chunks = {p.payload["chunk_id"]: p.payload for p in points}
    found = FAR_NUMBER.search(question)
    print(f"{question}\n  " + (f"names {found.group()}: dense and BM25, fused" if found else
                               "no section or clause number: dense only")
          + f", then the citation, {took:.0f} ms\n")
    for rank, (chunk_id, _) in enumerate(results, 1):
        chunk = chunks[chunk_id]
        text = " ".join(chunk["text"].split())
        print(f"  {rank}  {chunk_id}  ({chunk['word_count']} words)\n     {chunk['header']}\n"
              f"     {text[:300]}{'...' if len(text) > 300 else ''}\n")


def parse_args():
    ap = argparse.ArgumentParser(description="Search the Qdrant collection.")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--runs", type=Path, default=Path("data/runs"),
                    help="folder of run files, also where the qdrant_ runs go")
    ap.add_argument("--output", type=Path, default=Path("data/eval"),
                    help="folder for qdrant.json")
    ap.add_argument("--embeddings", type=Path, default=Path("data/embeddings"),
                    help="where search_dense.py keeps the vectors")
    ap.add_argument("--strategy", choices=STRATEGIES, default="paragraph")
    ap.add_argument("--model", choices=tuple(MODELS), default="voyage4l")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="which questions to run (default: dev)")
    ap.add_argument("--top", type=int, default=TOP, help="chunks kept per question")
    ap.add_argument("--ef", type=int, default=HNSW_EF,
                    help=f"hnsw_ef, how many candidates the HNSW search keeps (default: {HNSW_EF})")
    ap.add_argument("--ask", metavar="QUESTION",
                    help="search for one question and print the chunks")
    return ap.parse_args()


def main():
    args = parse_args()
    chunk_path = args.chunks / f"{args.strategy}.jsonl"
    for path in (chunk_path, args.gold, args.embeddings / args.model):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    name = collection_name(args.strategy, args.model)
    with chunk_path.open(encoding="utf-8") as f:
        chunk_count = sum(1 for line in f if line.strip())
    build = f"uv run index_qdrant.py --strategy {args.strategy} --model {args.model}"

    try:
        client, url = connect()
        if not client.collection_exists(name):
            raise Stop(f"no collection {name} at {url}. Run: {build}")
        points = client.count(name, exact=True).count
        if points != chunk_count:
            # another chunk file than the one the reference runs were made from
            raise Stop(f"{name} has {points:,} points, {chunk_path} has {chunk_count:,} chunks. "
                       f"Run: {build} --recreate")
        store = Store(args.embeddings / args.model, MODELS[args.model])
        if args.ask:
            ask(client, name, store, args.ask, args.top, args.ef)
            return 0

        questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
        if args.split == "test":
            print("warning: these are the test questions. Use them for final numbers only, "
                  "all tuning belongs on dev.", file=sys.stderr)
        vectors = question_vectors(store, questions, args.gold, args.runs)
        tail = f"{args.strategy}.{FIELDS}.{args.split}.jsonl"
        there = f"--gold {args.gold} --output {args.runs} --split {args.split}"
        ref_dense = read_scored(args.runs / f"dense_{args.model}.{tail}",
                                f"search_dense.py --model {args.model} {there}")
        ref_bm25 = read_scored(args.runs / f"bm25.{tail}", f"search_bm25.py {there}")
    except (Stop, Unreachable) as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    numbered = sum(1 for q in questions if FAR_NUMBER.search(q["question"]))
    print(f"{name} at {url}: {points:,} points, {len(questions)} {args.split} questions, "
          f"top {args.top}, {numbered} name a section or clause")

    runs = {"default_ef": {}, "dense": {}, "exact": {}, "bm25": {}, "numbered": {}}
    times = {kind: [] for kind in runs}

    def timed(kind, question, search, *more):
        started = time.perf_counter()
        runs[kind][question["id"]] = search(client, name, *more)
        times[kind].append((time.perf_counter() - started) * 1000)

    for q, vector in zip(questions, vectors):
        timed("default_ef", q, dense_search, vector, args.top, False, None)
        timed("dense", q, dense_search, vector, args.top, False, args.ef)
        timed("exact", q, dense_search, vector, args.top, True)
        timed("bm25", q, bm25_search, q["question"], args.top)
        # the file and the agreement are the ranking before the citation hop.
        # retrieve() is that ranking with the hop, which is what answer_far.py reads.
        timed("numbered", q, fused, q["question"], vector, args.top, args.ef)

    # what fuse_runs.py --bm25-weight 0.5 --numbered-only makes of the two reference runs
    ref_numbered = {}
    for q in questions:
        weight = BM25_WEIGHT if FAR_NUMBER.search(q["question"]) else 0
        ref_numbered[q["id"]] = fuse([c for c, _ in ref_bm25[q["id"]]],
                                     [c for c, _ in ref_dense[q["id"]]], args.top, weight)

    args.runs.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    files = {"dense": f"qdrant_dense_{args.model}.{tail}", "bm25": f"qdrant_bm25.{tail}",
             "numbered": f"qdrant_numbered_{args.model}.{tail}"}
    for kind, file in files.items():
        write_run(args.runs / file, questions, runs[kind])

    labels = {"default_ef": "dense, Qdrant's ef", "dense": f"dense, ef {args.ef}",
              "exact": "dense, exact", "bm25": "BM25", "numbered": "fused, before the hop"}
    fused = f"bm25 and dense_{args.model}, fused"
    references = {"default_ef": (f"dense_{args.model}", ref_dense),
                  "dense": (f"dense_{args.model}", ref_dense),
                  "exact": (f"dense_{args.model}", ref_dense),
                  "bm25": ("bm25", ref_bm25), "numbered": (fused, ref_numbered)}
    agree = {}
    print(f"\n  {'Qdrant':<19} {'same as':<34} {'first':>6} {'top 10':>7} {'in order':>9} "
          f"{'of the top ' + str(args.top):>14} {'score gap':>10}")
    for kind, (reference_name, reference) in references.items():
        a = agree[kind] = {"reference": reference_name, **agreement(runs[kind], reference)}
        print(f"  {labels[kind]:<19} {reference_name:<34} {a['same_first']:>6} "
              f"{a['same_top10']:>7} {a['same_top10_in_order']:>9} {a['shared_of_top']:>14.1%} "
              f"{a['largest_score_gap']:>10.4f}")
    print(f"  of {len(questions)} questions. first: the same first chunk. top 10: the same ten "
          "chunks, in any order.")

    speed = {}
    print(f"\n  {'milliseconds per query':<26} {'median':>7} {'95th':>7} {'slowest':>8}")
    for kind, label in labels.items():
        ordered = sorted(times[kind])
        speed[kind] = {"median": round(statistics.median(ordered), 2),
                       "p95": round(ordered[int(0.95 * (len(ordered) - 1))], 2),
                       "slowest": round(ordered[-1], 2)}
        print(f"  {label:<26} {speed[kind]['median']:>7.1f} {speed[kind]['p95']:>7.1f} "
              f"{speed[kind]['slowest']:>8.1f}")

    info = client.get_collection(name)
    report = {
        "collection": name, "qdrant": client.info().version, "points": points,
        "segments": info.segments_count, "indexed_vectors": info.indexed_vectors_count,
        "hnsw": {"m": info.config.hnsw_config.m,
                 "ef_construct": info.config.hnsw_config.ef_construct, "hnsw_ef": args.ef},
        "gold": str(args.gold), "split": args.split, "questions": len(questions),
        "numbered_questions": numbered, "top": args.top, "bm25_weight": BM25_WEIGHT,
        "runs": files, "agreement": agree, "milliseconds_per_query": speed,
        "note": "A query is one request from this machine to Qdrant on localhost, one at a "
                "time, with the answer parsed. The fused row is one or two of them and the "
                "fusion. retrieve() is that ranking with the citation hop of hop.py.",
    }
    (args.output / "qdrant.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"\n  wrote      {args.runs}/qdrant_*.{tail}")
    print(f"  wrote      {args.output / 'qdrant.json'}")

    if agree["exact"]["same_top10"] < 0.99 * len(questions):
        print("  FAILED: the exact search in Qdrant does not give the ranking of "
              "search_dense.py. The vectors in the collection are not those of the cache.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
