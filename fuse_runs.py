#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
Hybrid retrieval: fuse every dense run with the BM25 run of the same chunks.

    uv run fuse_runs.py                   the dev runs in data/runs/
    uv run fuse_runs.py --split test      the test runs, for final numbers only

For each dense_<model>.<strategy>.<fields>.<split>.jsonl in data/runs/ it
takes bm25.<strategy>.<fields>.<split>.jsonl and writes

    hybrid_<model>.<strategy>.<fields>.<split>.jsonl

The two rankings are put together by reciprocal rank fusion. A chunk gets
1 / (60 + rank) from each run that has it, and the sums are sorted. Only the
ranks are used. BM25 scores and cosines are on different scales, and adding
them up would need a weight that has to be tuned.

The 60 is the constant of the paper that introduced the method (Cormack et
al., 2009). It is not tuned here.
"""

import argparse
import json
import sys
from pathlib import Path

RRF_K = 60
TOP = 50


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


def fuse(first, second, top):
    """Reciprocal rank fusion of two rankings, as (chunk id, score) pairs.

    On equal scores the chunk with the better single rank goes first, and
    after that the one from the first ranking.
    """
    score, best = {}, {}
    for which, ranking in enumerate((first, second)):
        for rank, chunk_id in enumerate(ranking, 1):
            score[chunk_id] = score.get(chunk_id, 0) + 1 / (RRF_K + rank)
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
    return ap.parse_args()


def main():
    args = parse_args()
    dense_paths = sorted(args.runs.glob(f"dense_*.{args.split}.jsonl"))
    if not dense_paths:
        print(f"error: no dense runs for the {args.split} split in {args.runs}", file=sys.stderr)
        return 2

    print(f"reciprocal rank fusion (k={RRF_K}) of BM25 and dense, top {args.top}")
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

            path = args.runs / dense_path.name.replace("dense_", "hybrid_", 1)
            in_both = 0
            with path.open("w", encoding="utf-8") as f:
                for question_id, ranking in dense.items():
                    in_both += len(set(ranking) & set(bm25[question_id]))
                    f.write(json.dumps({"id": question_id, "results": [
                        {"chunk_id": c, "score": s}
                        for c, s in fuse(bm25[question_id], ranking, args.top)]}) + "\n")
            print(f"  {path.name:<50} {in_both / len(dense):>5.1f} chunks per question "
                  f"in both runs")
    except BadPair as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    print(f"  wrote      {args.runs}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
