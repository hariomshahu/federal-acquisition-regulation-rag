#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["bm25s>=0.3"]
# ///
"""
BM25 over the chunk files: the baseline every later retriever is measured against.

    uv run search_bm25.py                       all three chunk files, dev questions
    uv run search_bm25.py --strategy merged     one of them
    uv run search_bm25.py --split test          the test questions, for final numbers only

Reads data/chunks/*.jsonl and the questions of one split out of
data/gold/gold.jsonl. Writes one run file per chunk file and per field setting
into data/runs/:

    bm25.<strategy>.text.<split>.jsonl          only the chunk text is indexed
    bm25.<strategy>.header_text.<split>.jsonl   the header line and the text

A run file has one line per question with the 50 best chunks, best first.
Nothing is scored here, that is score_runs.py.

This is plain BM25 with the usual k1 = 1.5 and b = 0.75, and no stemming.
Nothing is tuned, a baseline should be boring. The one thing that is specific
to the FAR is that a section or clause number stays in one piece.
"""

import argparse
import json
import re
import sys
from pathlib import Path

import bm25s

STRATEGIES = ("paragraph", "merged", "section")
FIELDS = ("text", "header_text")

K1, B = 1.5, 0.75
TOP = 50

# A FAR number is one word: 52.216-8, 15.404-4, 2.101. Cut at the dot and the
# hyphen it is "52", "216" and "8", and "52" alone matches all of part 52.
WORD = re.compile(r"\d+\.\d+(?:-\d+)?|[a-z0-9]+")
POSSESSIVE = re.compile(r"['’]s\b")        # contractor's -> contractor
# Lucene's English stop words, and the words a question opens with. "What"
# and "does" say nothing about the answer, but they are rare in the FAR, so
# BM25 would give them a lot of weight.
STOPWORDS = frozenset("""
    a an and are as at be but by for if in into is it no not of on or such that
    the their then there these they this to was will with
    what when where which who whom whose why how do does did
""".split())


def tokens(text):
    """Lower-case words and numbers, a FAR number in one piece. The same for chunks and questions."""
    text = POSSESSIVE.sub("", text.lower())
    return [w for w in WORD.findall(text) if w not in STOPWORDS]


def read_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def search(chunks, fields, questions, top):
    """The `top` best chunks for every question, as (chunk id, score) pairs."""
    if fields == "header_text":
        texts = [c["header"] + "\n" + c["text"] for c in chunks]
    else:
        texts = [c["text"] for c in chunks]

    index = bm25s.BM25(method="lucene", k1=K1, b=B)
    index.index([tokens(t) for t in texts], show_progress=False)
    found, scores = index.retrieve([tokens(q["question"]) for q in questions],
                                   k=min(top, len(chunks)), show_progress=False)

    ranked = []
    for row, row_scores in zip(found.tolist(), scores.tolist()):
        # a score of 0 is a chunk that shares no word with the question
        pairs = [(chunks[i]["chunk_id"], round(s, 4), i)
                 for i, s in zip(row, row_scores) if s > 0]
        pairs.sort(key=lambda p: (-p[1], p[2]))      # ties in the order of the FAR
        ranked.append([(chunk_id, score) for chunk_id, score, _ in pairs])
    return ranked


def parse_args():
    ap = argparse.ArgumentParser(description="BM25 baseline over the chunk files.")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/runs"), help="output folder")
    ap.add_argument("--strategy", choices=STRATEGIES, help="one chunk file (default: all)")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="which questions to run (default: dev)")
    ap.add_argument("--top", type=int, default=TOP, help="chunks kept per question")
    return ap.parse_args()


def main():
    args = parse_args()
    strategies = [args.strategy] if args.strategy else STRATEGIES
    for path in [args.gold] + [args.chunks / f"{s}.jsonl" for s in strategies]:
        if not path.is_file():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 2

    questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
    if args.split == "test":
        print("warning: these are the test questions. Use them for final numbers only, "
              "all tuning belongs on dev.", file=sys.stderr)

    args.output.mkdir(parents=True, exist_ok=True)
    print(f"BM25 (k1={K1}, b={B}), {len(questions)} {args.split} questions, top {args.top}")
    for strategy in strategies:
        chunks = read_jsonl(args.chunks / f"{strategy}.jsonl")
        for fields in FIELDS:
            ranked = search(chunks, fields, questions, args.top)
            path = args.output / f"bm25.{strategy}.{fields}.{args.split}.jsonl"
            with path.open("w", encoding="utf-8") as f:
                for q, results in zip(questions, ranked):
                    f.write(json.dumps({"id": q["id"], "results": [
                        {"chunk_id": c, "score": s} for c, s in results]}) + "\n")
            short = sum(1 for results in ranked if len(results) < args.top)
            print(f"  {path.name:<40} {len(chunks):>6} chunks"
                  + (f", {short} questions with under {args.top} results" if short else ""))
    print(f"  wrote      {args.output}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
