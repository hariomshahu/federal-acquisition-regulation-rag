#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
Score retrieval runs against the gold question set.

    uv run score_runs.py                  every run in data/runs/, dev questions
    uv run score_runs.py --split test     the test questions, for final numbers only
    uv run score_runs.py --compare bm25.section.header_text hybrid_qwen8b.section.header_text
                                          also: the questions only one of the two finds

A run is what a retriever gave back: one line per question, with the chunks it
ranked, best first.

    {"id": "fact-22.503-5e7ae23b", "results": [{"chunk_id": "paragraph:22.503:4", "score": 14.2}, ...]}

How the run was made does not matter here. BM25, dense and hybrid all write
this format and are scored the same way. Which chunk file a run belongs to is
read off its chunk ids, and which split off its question ids.

Writes into data/eval/ (with ".test" in the name for the test split):

    scores.json    the metrics of every run, overall and by question type
    ranks.jsonl    per question, the rank at which each run had its first hit

The questions of data/gold/hard.jsonl also have a style (cited, keyword,
summary). For them the scores are broken down by style as well.

A retrieved chunk is a hit if it is from the gold section and owns at least
one of the gold blocks. A "which clause?" question has no paragraph label, and
there any chunk of the clause is a hit. A lead-in that a chunk only repeats
(context_block_ids) is not owned by it and does not count.

The questions have one labeled passage each, and other FAR text may answer
them too. So a miss means "did not find the labeled passage", and the scores
are a lower bound.
"""

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

STRATEGIES = ("paragraph", "merged", "section")
TYPE_ORDER = ("fact", "definition", "clause_selection", "prescription", "exception", "table")
STYLE_ORDER = ("cited", "keyword", "summary")      # only the questions of make_hard.py have one

KS = (1, 3, 5, 10, 20)
MRR_DEPTH = 20
# The chunk strategies differ in size, so the same k is not the same amount of
# text. These count a hit only if it is within the first so many words. The
# smallest one is the chunk limit of chunk_far.py, so the first chunk always fits.
WORD_BUDGETS = (300, 600, 1200)
COMPARE_BUDGET = 600   # --compare counts hits within this many words

RANDOM_SEED = 202601
RANDOM_MAX = 0.05      # a random run must stay under this at hit@20


class BadRun(Exception):
    pass


def read_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_chunks(path):
    """chunk id -> the three things the scorer needs to know about a chunk."""
    return {c["chunk_id"]: {"section": c["section_number"],
                            "blocks": frozenset(c["block_ids"]),
                            "words": c["word_count"]}
            for c in read_jsonl(path)}


def is_hit(chunk, item):
    for label in item["relevant"]:
        if chunk["section"] != label["section_number"]:
            continue
        # paths is null for "which clause?": finding the clause is the answer
        if label["paths"] is None or chunk["blocks"] & set(label["block_ids"]):
            return True
    return False


def first_hit(results, chunks, item):
    """Walk down a ranking until the first hit.

    rank          position of the first hit, None if there is none
    section_rank  position of the first chunk out of the gold section
    words         words of text down to the hit, the hit included
    """
    sections = {label["section_number"] for label in item["relevant"]}
    found = {"rank": None, "section_rank": None, "words": None}
    words = 0
    for rank, chunk_id in enumerate(results, 1):
        chunk = chunks[chunk_id]
        words += chunk["words"]
        if found["section_rank"] is None and chunk["section"] in sections:
            found["section_rank"] = rank
        if is_hit(chunk, item):
            found["rank"], found["words"] = rank, words
            break
    return found


def metrics(found):
    """Shares over a list of first_hit() results."""
    n = len(found)

    def share(key, limit):
        return round(sum(1 for f in found if f[key] is not None and f[key] <= limit) / n, 4)

    out = {"questions": n}
    for k in KS:
        out[f"hit@{k}"] = share("rank", k)
    out[f"mrr@{MRR_DEPTH}"] = round(
        sum(1 / f["rank"] for f in found if f["rank"] and f["rank"] <= MRR_DEPTH) / n, 4)
    for budget in WORD_BUDGETS:
        out[f"hit_in_{budget}_words"] = share("words", budget)
    for k in KS:
        out[f"section_hit@{k}"] = share("section_rank", k)
    return out


def split_of(path, lines, gold):
    """The split a run was made for. All its questions have to be from the same one."""
    seen = set()
    for line in lines:
        if line["id"] not in gold:
            raise BadRun(f"{path.name}: question {line['id']} is not in the gold file")
        if line["id"] in seen:
            raise BadRun(f"{path.name}: question {line['id']} is in there twice")
        seen.add(line["id"])
    splits = {gold[i]["split"] for i in seen}
    if len(splits) != 1:
        raise BadRun(f"{path.name}: has questions of {len(splits)} splits, expected one")
    return splits.pop()


def strategy_of(path, lines):
    """The chunk file a run was made from: the first part of its chunk ids."""
    names = {r["chunk_id"].split(":", 1)[0] for line in lines for r in line["results"]}
    if len(names) != 1 or not names <= set(STRATEGIES):
        raise BadRun(f"{path.name}: chunk ids of {sorted(names)}, "
                     f"expected one of {', '.join(STRATEGIES)}")
    return names.pop()


def score_run(path, lines, strategy, chunks, questions):
    by_id = {line["id"]: [r["chunk_id"] for r in line["results"]] for line in lines}
    missing = [q["id"] for q in questions if q["id"] not in by_id]
    if missing:
        raise BadRun(f"{path.name}: {len(missing)} of {len(questions)} questions are "
                     f"not in the run, e.g. {missing[0]}")
    unknown = [c for results in by_id.values() for c in results if c not in chunks]
    if unknown:
        raise BadRun(f"{path.name}: {unknown[0]} is not in {strategy}.jsonl. "
                     f"Were the chunks rebuilt after the run was made?")

    found = {q["id"]: first_hit(by_id[q["id"]], chunks, q) for q in questions}
    by_type, by_style = defaultdict(list), defaultdict(list)
    for q in questions:
        by_type[q["question_type"]].append(found[q["id"]])
        if "style" in q:
            by_style[q["style"]].append(found[q["id"]])

    def mean_words(k):
        return round(sum(sum(chunks[c]["words"] for c in by_id[q["id"]][:k])
                         for q in questions) / len(questions))

    scores = {
        "strategy": strategy,
        "file": path.name,
        "results_per_question": {"min": min(len(r) for r in by_id.values()),
                                 "max": max(len(r) for r in by_id.values())},
        "mean_words_in_top": {str(k): mean_words(k) for k in (5, 10)},
        "all": metrics(list(found.values())),
        "by_type": {t: metrics(by_type[t]) for t in TYPE_ORDER if t in by_type},
    }
    if by_style:
        scores["by_style"] = {s: metrics(by_style[s]) for s in STYLE_ORDER if s in by_style}
    return scores, found


def known_answers(chunks, questions):
    """Score two made-up runs to see that the scorer itself is right.

    The first holds, for every question, only the chunk that owns the first
    gold block. All of it has to come out as a hit at rank 1. The second holds
    50 chunks drawn at random and has to score next to nothing.
    """
    owner = {}
    for chunk_id, chunk in chunks.items():
        for block_id in chunk["blocks"]:
            owner.setdefault(block_id, chunk_id)
    rng = random.Random(RANDOM_SEED)
    ids = sorted(chunks)

    perfect, by_chance = [], []
    for q in questions:
        block_id = q["relevant"][0]["block_ids"][0]
        perfect.append(first_hit([owner[block_id]] if block_id in owner else [], chunks, q))
        by_chance.append(first_hit(rng.sample(ids, 50), chunks, q))
    return {"perfect_run_hit@1": metrics(perfect)["hit@1"],
            "perfect_run_hit_in_budget": metrics(perfect)[f"hit_in_{WORD_BUDGETS[0]}_words"],
            "random_run_hit@20": metrics(by_chance)["hit@20"]}


def sign_test(a, b):
    """Two-sided exact sign test: how likely is a split this uneven by chance?"""
    n = a + b
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n
    return round(min(1.0, 2 * tail), 6)


def compare(found, first, second):
    """The questions only one of two runs finds within the word budget.

    Two runs can be a point apart because one finds four questions more, or
    because each finds twenty the other misses. The counts tell which.
    """
    def hits(name):
        return {q for q, f in found[name].items()
                if f["words"] is not None and f["words"] <= COMPARE_BUDGET}

    a, b = hits(first), hits(second)
    return {"first": first, "second": second, "word_budget": COMPARE_BUDGET,
            "both": len(a & b), "only_first": len(a - b), "only_second": len(b - a),
            "neither": len(found[first]) - len(a | b),
            "sign_test_p": sign_test(len(a - b), len(b - a))}


def print_rows(runs, width, cells):
    """One line per run, under a line for its retriever: bm25, dense_<model>, ..."""
    retriever = None
    for name, run in runs.items():
        if name.split(".")[0] != retriever:
            retriever = name.split(".")[0]
            print(f"  {retriever}")
        print(f"    {name.split('.', 1)[-1]:<{width}}" + cells(run))


def print_scores(report):
    runs = report["runs"]
    # bm25.paragraph.text is printed as "paragraph.text" under a line "bm25"
    width = max(len(name.split(".", 1)[-1]) for name in runs) + 2
    columns = ([f"hit@{k}" for k in KS] + [f"mrr@{MRR_DEPTH}"]
               + [f"hit_in_{b}_words" for b in WORD_BUDGETS] + ["section_hit@5"])
    heads = ([f"hit@{k}" for k in KS] + ["mrr"]
             + [f"{b}w" for b in WORD_BUDGETS] + ["sec@5"])

    print(f"{report['split']}: {report['questions']} questions, "
          f"{len(runs)} run{'s' if len(runs) != 1 else ''}")
    print(f"    {'':<{width}}" + " ".join(f"{h:>6}" for h in heads) + "   words in top 5")
    print_rows(runs, width, lambda run: " ".join(f"{run['all'][c]:>6.3f}" for c in columns)
               + f"   {run['mean_words_in_top']['5']}")

    budget = WORD_BUDGETS[1]
    types = [t for t in TYPE_ORDER if any(t in run["by_type"] for run in runs.values())]
    print(f"\n  hit within {budget} words, by question type")
    print(f"    {'':<{width}}" + " ".join(f"{t[:10]:>10}" for t in types))
    print_rows(runs, width, lambda run: " ".join(
        f"{run['by_type'][t][f'hit_in_{budget}_words']:>10.3f}" for t in types))

    styles = [s for s in STYLE_ORDER
              if any(s in run.get("by_style", {}) for run in runs.values())]
    if styles:
        # two numbers per style: the passage is first, the passage is within the budget
        print(f"\n  hit@1 and hit within {budget} words, by style")
        print(f"    {'':<{width}}" + " ".join(f"{s:>14}" for s in styles))
        print_rows(runs, width, lambda run: " ".join(
            f"{run['by_style'][s]['hit@1']:>7.3f} {run['by_style'][s][f'hit_in_{budget}_words']:>6.3f}"
            for s in styles))

    if report["comparisons"]:
        print(f"\n  questions found within {COMPARE_BUDGET} words by only one of two runs")
    for pair in report["comparisons"]:
        p = pair["sign_test_p"]
        print(f"    {pair['first']}  /  {pair['second']}")
        print(f"      both {pair['both']}, only the first {pair['only_first']}, "
              f"only the second {pair['only_second']}, neither {pair['neither']}"
              f"   (sign test p {'< 0.0001' if p < 0.0001 else f'= {p:.4f}'})")


def parse_args():
    ap = argparse.ArgumentParser(description="Score retrieval runs against the gold set.")
    ap.add_argument("--runs", type=Path, default=Path("data/runs"), help="folder of run files")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/eval"), help="output folder")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="score the runs of this split (default: dev)")
    ap.add_argument("--compare", nargs=2, action="append", default=[],
                    metavar=("RUN", "OTHER"),
                    help=f"count the questions only one of two runs finds within "
                         f"{COMPARE_BUDGET} words; can be given more than once")
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.gold, args.runs, args.chunks):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2

    gold = {item["id"]: item for item in read_jsonl(args.gold)}
    questions = [item for item in gold.values() if item["split"] == args.split]

    chunk_files = {}        # strategy -> chunks, read when a run needs it

    def chunks_for(strategy):
        if strategy not in chunk_files:
            chunk_files[strategy] = load_chunks(args.chunks / f"{strategy}.jsonl")
        return chunk_files[strategy]

    runs, found, skipped = {}, {}, []
    try:
        for path in sorted(args.runs.glob("*.jsonl")):
            lines = read_jsonl(path)
            if not lines:
                raise BadRun(f"{path.name}: empty")
            if split_of(path, lines, gold) != args.split:
                skipped.append(path.name)      # a run of the other split, not mixed in
                continue
            strategy = strategy_of(path, lines)
            name = path.stem[:-len(args.split) - 1] if path.stem.endswith(
                "." + args.split) else path.stem
            runs[name], found[name] = score_run(path, lines, strategy,
                                                chunks_for(strategy), questions)
    except BadRun as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    if not runs:
        print(f"error: no runs for the {args.split} split in {args.runs}", file=sys.stderr)
        return 2

    # bm25.paragraph.* before bm25.merged.*, in the order of chunk_far.py
    order = sorted(runs, key=lambda n: (n.split(".")[0],
                                        STRATEGIES.index(runs[n]["strategy"]), n))
    runs = {name: runs[name] for name in order}

    unknown = [name for pair in args.compare for name in pair if name not in runs]
    if unknown:
        print(f"error: --compare: no run named {unknown[0]}. "
              f"The runs are named like {order[0]}", file=sys.stderr)
        return 2
    comparisons = [compare(found, first, second) for first, second in args.compare]

    checks = {s: known_answers(chunks_for(s), questions)
              for s in STRATEGIES if s in chunk_files}
    report = {
        "split": args.split,
        "questions": len(questions),
        "settings": {"ks": KS, "mrr_depth": MRR_DEPTH, "word_budgets": WORD_BUDGETS},
        "note": "one labeled passage per question, so a miss is not always a wrong "
                "answer and the scores are a lower bound",
        "runs": runs,
        "comparisons": comparisons,
        "runs_of_other_split": skipped,
        "scorer_checks": checks,
    }

    suffix = "" if args.split == "dev" else "." + args.split
    args.output.mkdir(parents=True, exist_ok=True)
    scores_path = args.output / f"scores{suffix}.json"
    scores_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    ranks_path = args.output / f"ranks{suffix}.jsonl"
    with ranks_path.open("w", encoding="utf-8") as f:
        for q in questions:
            line = {"id": q["id"], "question_type": q["question_type"]}
            if "style" in q:
                line["style"] = q["style"]
            line["rank"] = {name: found[name][q["id"]]["rank"] for name in runs}
            line["section_rank"] = {name: found[name][q["id"]]["section_rank"] for name in runs}
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    print_scores(report)
    if args.split == "test":
        print("\n  These are test scores. Do not tune anything on them.")
    print(f"\n  wrote      {scores_path}, {ranks_path}")

    failed = [s for s, c in checks.items()
              if c["perfect_run_hit@1"] != 1 or c["perfect_run_hit_in_budget"] != 1
              or c["random_run_hit@20"] > RANDOM_MAX]
    if failed:
        print(f"  FAILED scorer checks for {', '.join(failed)}; see scorer_checks in "
              f"{scores_path.name}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
