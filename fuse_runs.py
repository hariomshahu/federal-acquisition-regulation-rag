#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
Hybrid retrieval: fuse every dense run with the BM25 run of the same chunks.

    uv run fuse_runs.py                   the dev runs in data/runs/
    uv run fuse_runs.py --split test      the test runs, for final numbers only
    uv run fuse_runs.py --bm25-weight 0.5 --numbered-only --name numbered
                                          BM25 at half weight, and only for the
                                          questions that name a section or clause

For each dense_<model>.<strategy>.<fields>.<split>.jsonl in data/runs/ it
takes bm25.<strategy>.<fields>.<split>.jsonl and writes

    hybrid_<model>.<strategy>.<fields>.<split>.jsonl

The two rankings are put together by reciprocal rank fusion. A chunk gets
1 / (60 + rank) from each run that has it, and the sums are sorted. Only the
ranks are used. BM25 scores and cosines are on different scales and cannot
be added up as they are.

The 60 is the constant of the paper that introduced the method (Cormack et
al., 2009). It is not tuned here.

With no options BM25 and the dense run have an equal vote. --bm25-weight
makes a BM25 rank count less (or more) than the same dense rank. With
--numbered-only a question is fused only if it names a section or clause
("52.216-8", "19.1406"), and every other question keeps its dense ranking.
sweep_fusion.py is where these two were tried out. --name keeps such runs
apart from the hybrid_ ones.
"""

import argparse
import json
import re
import sys
from pathlib import Path

RRF_K = 60
TOP = 50
# A section or clause number in a question: 2.101, 19.1406, 52.216-8. Three
# digits after the dot, so that "7.5 million" is not one.
FAR_NUMBER = re.compile(r"\d+\.\d{3,}(?:-\d+)?")


class BadPair(Exception):
    pass


def read_run(path):
    """question id -> chunk ids, best first."""
    run = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                record = json.loads(line)
                run[record["id"]] = [r["chunk_id"] for r in record["results"]]
    return run


def check_pair(bm25_path, dense_path, bm25, dense, strategy):
    """Two runs can only be fused if they rank the same chunks for the same questions."""
    if set(bm25) != set(dense):
        raise BadPair(f"{bm25_path.name} and {dense_path.name} do not have the same "
                      f"questions ({len(bm25)} and {len(dense)}). Are they of the same split?")
    for path, run in ((bm25_path, bm25), (dense_path, dense)):
        prefixes = {c.split(":", 1)[0] for results in run.values() for c in results}
        if prefixes != {strategy}:
            raise BadPair(f"{path.name}: chunk ids of {sorted(prefixes)}, expected {strategy}")


def fuse(first, second, top, weight=1.0):
    """Reciprocal rank fusion of two rankings, as (chunk id, score) pairs.

    weight is how much a rank in the first ranking counts against the same
    rank in the second. With 0 the result is the second ranking.

    On equal scores the chunk with the better single rank goes first, and
    after that the one from the first ranking.
    """
    score, best = {}, {}
    for which, (ranking, share) in enumerate(((first, weight), (second, 1.0))):
        if not share:
            continue
        for rank, chunk_id in enumerate(ranking, 1):
            score[chunk_id] = score.get(chunk_id, 0) + share / (RRF_K + rank)
            best[chunk_id] = min(best.get(chunk_id, (rank, which)), (rank, which))
    order = sorted(score, key=lambda c: (-score[c], best[c]))
    return [(c, round(score[c], 6)) for c in order[:top]]


def parse_args():
    ap = argparse.ArgumentParser(description="Fuse dense runs with their BM25 runs.")
    ap.add_argument("--runs", type=Path, default=Path("data/runs"),
                    help="folder of run files, also where the hybrid runs go")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="which runs to fuse (default: dev)")
    ap.add_argument("--top", type=int, default=TOP, help="chunks kept per question")
    ap.add_argument("--bm25-weight", type=float, default=1.0,
                    help="what a BM25 rank counts against a dense rank (default: 1, an equal vote)")
    ap.add_argument("--numbered-only", action="store_true",
                    help="fuse only the questions that name a section or clause")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"),
                    help="the questions of the runs, read only with --numbered-only")
    ap.add_argument("--name", default="hybrid",
                    help="first part of the output file names (default: hybrid)")
    return ap.parse_args()


def main():
    args = parse_args()
    dense_paths = sorted(args.runs.glob(f"dense_*.{args.split}.jsonl"))
    if not dense_paths:
        print(f"error: no dense runs for the {args.split} split in {args.runs}", file=sys.stderr)
        return 2

    if args.bm25_weight < 0:
        print("error: --bm25-weight cannot be negative", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[a-z0-9]+", args.name) or args.name in ("bm25", "dense"):
        print("error: --name has to be a word of its own, like hybrid or numbered",
              file=sys.stderr)
        return 2
    numbered = None             # ids of the questions to fuse, None for all of them
    if args.numbered_only:
        if not args.gold.is_file():
            print(f"error: not found: {args.gold}", file=sys.stderr)
            return 2
        with args.gold.open(encoding="utf-8") as f:
            questions = [json.loads(line) for line in f if line.strip()]
        numbered = {q["id"] for q in questions if FAR_NUMBER.search(q["question"])}
        known = {q["id"] for q in questions}

    print(f"reciprocal rank fusion (k={RRF_K}) of BM25 and dense, top {args.top}, "
          f"BM25 weight {args.bm25_weight:g}"
          + (", only for questions that name a section or clause" if args.numbered_only else ""))
    try:
        for dense_path in dense_paths:
            parts = dense_path.name.split(".")
            if len(parts) != 5:
                raise BadPair(f"{dense_path.name}: expected "
                              "dense_<model>.<strategy>.<fields>.<split>.jsonl")
            retriever, strategy, fields = parts[:3]
            # same chunk file, same fields, same split. Anything else is not the same index.
            bm25_path = args.runs / f"bm25.{strategy}.{fields}.{args.split}.jsonl"
            if not bm25_path.is_file():
                raise BadPair(f"{dense_path.name}: no BM25 run to go with it ({bm25_path.name})")
            bm25, dense = read_run(bm25_path), read_run(dense_path)
            check_pair(bm25_path, dense_path, bm25, dense, strategy)

            if numbered is not None and not set(dense) <= known:
                raise BadPair(f"{dense_path.name}: has questions that are not in {args.gold}")

            path = args.runs / dense_path.name.replace("dense_", args.name + "_", 1)
            in_both = fused = 0
            with path.open("w", encoding="utf-8") as f:
                for question_id, ranking in dense.items():
                    in_both += len(set(ranking) & set(bm25[question_id]))
                    weight = args.bm25_weight
                    if numbered is not None and question_id not in numbered:
                        weight = 0          # the dense ranking as it is
                    fused += weight > 0
                    f.write(json.dumps({"id": question_id, "results": [
                        {"chunk_id": c, "score": s}
                        for c, s in fuse(bm25[question_id], ranking, args.top, weight)]}) + "\n")
            print(f"  {path.name:<52} {in_both / len(dense):>5.1f} chunks per question "
                  f"in both runs" + (f", {fused} of {len(dense)} questions fused"
                                     if numbered is not None else ""))
    except BadPair as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    print(f"  wrote      {args.runs}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
