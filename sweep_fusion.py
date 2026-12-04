#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
How much should BM25 count in the fusion? Try it on the runs that are there.

    uv run sweep_fusion.py                the dev runs in data/runs/
    uv run sweep_fusion.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard
    uv run sweep_fusion.py --strategy section

fuse_runs.py gives BM25 and the dense run an equal vote. Here the BM25 vote
goes from 0 (the dense run) to 1 (the hybrid run), in two ways:

    all         every question is fused with that weight
    numbered    only the questions that name a section or clause are fused,
                the others keep the dense ranking

Nothing is searched or embedded. The rankings are read from the run files,
fused in memory by fuse() of fuse_runs.py and scored by the functions of
score_runs.py. Writes fusion.json into the output folder.

A weight picked from this table is picked on the questions it is scored on,
so its score is on the high side. That is what the test split is for.
"""

import argparse
import json
import sys
from pathlib import Path

from fuse_runs import FAR_NUMBER, TOP, fuse, read_run
from score_runs import (STRATEGIES, STYLE_ORDER, first_hit, load_chunks, metrics, read_jsonl,
                        sign_test)

WEIGHTS = (0.1, 0.2, 0.3, 0.5, 0.75, 0.9, 1.0)     # of a BM25 rank; a dense rank counts 1
FIELDS = "header_text"      # every model has a run with the header
BUDGET = 600                # words, the budget the chunk strategy was picked on
COLUMNS = ("hit@1", "hit@5", "mrr@20", f"hit_in_{BUDGET}_words")


def score(bm25, dense, questions, chunks, weight, numbered=None):
    """first_hit() of every question, fused with this weight.

    numbered: ids of the questions to fuse. The others get weight 0, which is
    the dense ranking. None fuses all of them.
    """
    found = {}
    for q in questions:
        w = weight if numbered is None or q["id"] in numbered else 0
        ranking = [c for c, _ in fuse(bm25[q["id"]], dense[q["id"]], TOP, w)]
        found[q["id"]] = first_hit(ranking, chunks, q)
    return found


def row(found, questions, dense_found):
    """The numbers of one line of the table."""
    out = {c: metrics(list(found.values()))[c] for c in COLUMNS}
    first = {i for i, f in found.items() if f["rank"] == 1}
    before = {i for i, f in dense_found.items() if f["rank"] == 1}
    out["first_lost"], out["first_gained"] = len(before - first), len(first - before)
    out["sign_test_p"] = sign_test(out["first_lost"], out["first_gained"])
    by_style = {}
    for style in STYLE_ORDER:
        of_style = [found[q["id"]] for q in questions if q.get("style") == style]
        if of_style:
            by_style[style] = metrics(of_style)["hit@1"]
    if by_style:
        out["hit@1_by_style"] = by_style
    return out


def sweep(bm25, dense, questions, chunks, numbered):
    dense_found = score(bm25, dense, questions, chunks, 0)
    table = {"dense": row(dense_found, questions, dense_found), "all": {}, "numbered": {}}
    for weight in WEIGHTS:
        table["all"][str(weight)] = row(
            score(bm25, dense, questions, chunks, weight), questions, dense_found)
        if numbered:
            table["numbered"][str(weight)] = row(
                score(bm25, dense, questions, chunks, weight, numbered), questions, dense_found)
    return table


def print_table(model, table):
    def line(label, r):
        cells = " ".join(f"{r[c]:>6.3f}" for c in COLUMNS)
        # against the dense run: questions that lost the first place, and that gained it
        cells += f"   {r['first_lost']:>4} {r['first_gained']:>6}"
        if "hit@1_by_style" in r:
            cells += "   " + " ".join(f"{v:>7.3f}" for v in r["hit@1_by_style"].values())
        print(f"    {label:<14}{cells}")

    print(f"  {model}")
    line("dense", table["dense"])
    for kind in ("all", "numbered"):
        for weight, r in table[kind].items():
            line(f"{kind} {weight}", r)


def parse_args():
    ap = argparse.ArgumentParser(description="Try BM25 weights for the fusion.")
    ap.add_argument("--runs", type=Path, default=Path("data/runs"), help="folder of run files")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/eval"), help="output folder")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="a weight is picked on dev. test is for the one that was picked")
    ap.add_argument("--strategy", choices=STRATEGIES, default="paragraph",
                    help="chunk strategy of the runs (default: paragraph)")
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.gold, args.runs, args.chunks / f"{args.strategy}.jsonl"):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2

    questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
    numbered = {q["id"] for q in questions if FAR_NUMBER.search(q["question"])}
    chunks = load_chunks(args.chunks / f"{args.strategy}.jsonl")

    tail = f"{args.strategy}.{FIELDS}.{args.split}.jsonl"
    bm25_path = args.runs / f"bm25.{tail}"
    dense_paths = sorted(args.runs.glob(f"dense_*.{tail}"))
    if not bm25_path.is_file() or not dense_paths:
        print(f"error: need {bm25_path.name} and dense runs like dense_<model>.{tail} "
              f"in {args.runs}", file=sys.stderr)
        return 2
    bm25 = read_run(bm25_path)

    print(f"{args.split}: {len(questions)} questions, {len(numbered)} name a section or clause. "
          f"{args.strategy}.{FIELDS}")
    styles = [s for s in STYLE_ORDER if any(q.get("style") == s for q in questions)]
    heads = ["hit@1", "hit@5", "mrr", f"{BUDGET}w"]
    print(f"    {'BM25 weight':<14}" + " ".join(f"{h:>6}" for h in heads)
          + "   lost gained" + ("   " + " ".join(f"{s:>7}" for s in styles) if styles else ""))

    models = {}
    for dense_path in dense_paths:
        dense = read_run(dense_path)
        missing = [q["id"] for q in questions if q["id"] not in bm25 or q["id"] not in dense]
        if missing:
            print(f"error: {dense_path.name} or {bm25_path.name} has no ranking for "
                  f"{missing[0]}. Were the runs made with this gold file?", file=sys.stderr)
            return 2
        model = dense_path.name.split(".")[0][len("dense_"):]
        models[model] = sweep(bm25, dense, questions, chunks, numbered)
        print_table(model, models[model])

    print("\n  lost, gained: questions that lose or gain the first place against the dense run")
    if styles:
        print("  the style columns are hit@1")
    if not numbered:
        print("  no question names a section or clause, so \"numbered\" is the dense run")

    report = {
        "split": args.split,
        "questions": len(questions),
        "numbered_questions": len(numbered),
        "runs": f"{args.strategy}.{FIELDS}",
        "word_budget": BUDGET,
        "note": "all: every question fused with this BM25 weight. numbered: only the "
                "questions that name a section or clause. first_lost and first_gained "
                "are against the dense run.",
        "models": models,
    }
    name = "fusion.json" if args.strategy == "paragraph" else f"fusion.{args.strategy}.json"
    if args.split != "dev":
        name = name.replace(".json", f".{args.split}.json")
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / name
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n  wrote      {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
