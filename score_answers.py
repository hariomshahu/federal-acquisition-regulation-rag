#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
# The dependencies are those of answer_far.py, which this imports the chat client from.
"""
Check and judge the answers of answer_far.py against the gold questions.

    uv run score_answers.py                     the answer files in data/answers/, dev questions
    uv run score_answers.py --gold data/gold/hard.jsonl --answers data/answers/hard \\
                            --output data/eval/hard --second 25 --review 10
    uv run score_answers.py --no-judge          the checks in code only, no API call

Two kinds of checks. The first is done in code, on every answer:

    answered or refused        the model said the excerpts do not hold the answer
    unknown citation           a number in brackets that is not one of the excerpts
    cites the passage          one of the cited chunks is the labeled passage
    passage in context         the passage was among the excerpts at all. If it was
                               not, retrieval lost the question, not the model.

The second is a judge model. It gets the question, the labeled passage, the
gold quote, the answer and the excerpts the answer cites, and gives two
verdicts:

    correct      the answer says what the passage says in reply to the question:
                 correct, partly or wrong. The passage decides. The quote only
                 shows where in the passage the answer sits.
    supported    every statement is backed by the excerpt it cites

An answer counts as supported only if the judge found no statement to object
to, every citation is a real excerpt and there is at least one. A refusal is
not judged. It counts as not correct, also where the passage was not among
the excerpts and refusing was the right thing to do. So "correct" is a lower
bound, like the retrieval scores.

The judge is checked two ways. A second judge of another model family grades
a sample of the same answers, and the agreement is reported. And
answer_review.md puts some answers next to their passage, excerpts and
verdicts, to be read by hand.

Writes into data/eval/ (with ".test" in the names for the test split):

    answers.json             per model: the shares, by question type and style, tokens, cost, seconds
    answer_verdicts.jsonl    per answer: the checks and the verdicts
    answer_review.md         answers to read, half of them ones the judge found fault with

Judge replies are kept in data/answers/cache/ with the answers. A second run
makes no API call.
"""

import argparse
import json
import random
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from answer_far import JUDGES, MODELS, SEED, Chat, percentile
from make_gold import parse_json
from score_runs import STYLE_ORDER, TYPE_ORDER, is_hit, load_chunks
from search_dense import Stop, Unreachable, read_jsonl, read_key

JUDGE = "qwen"              # grades every answer
SECOND_JUDGE = "kimi"       # grades a sample, to check the first
SECOND_ANSWERS = 75         # 75 here and 25 of the hard questions make 100
REVIEW_ITEMS = 20           # 20 here and 10 of the hard questions make 30
JUDGE_TOKENS = 1500
WORKERS = 6                 # requests in flight

GRADES = ("correct", "partly", "wrong")

JUDGE_SYSTEM = """\
You grade the answers of a question answering system over the Federal Acquisition Regulation \
(FAR). You get a question, the reference passage of the FAR that answers it, a quote that shows \
where in the passage the answer sits, the answer to grade, and the excerpts the answer cites \
by number. Give two verdicts.

1. "correct": does the answer say what the reference passage says in reply to the question?
   "correct" - it gives the passage's answer and nothing in it contradicts the passage. Other \
wording is fine, and so is more detail than the quote has.
   "partly" - it gives a part of the passage's answer but leaves out something the question \
asks for, such as a condition, an exception or one of several items, or it mixes right and wrong.
   "wrong" - it does not give the passage's answer, or it contradicts the passage.
   The passage decides, not the quote. A correct answer need not repeat the quote. If the \
question is only a few keywords, the answer is correct if it gives what the passage says on \
that subject.

2. "supported": is every statement of the answer backed by the excerpt whose number stands \
after it?
   true - each statement is said, in substance, by the excerpts it cites. For a statement \
with several numbers it is enough that those excerpts say it between them. A number too many \
is not a fault.
   false - a statement says more than its cited excerpts do, changes a number or a condition, \
or has no citation.
   Judge this against the cited excerpts only. Not against the reference passage, and not \
against what you know about the FAR.

Return one JSON object and nothing else, with these four keys:
"compared": what the passage says and what the answer says, at most 30 words
"correct": "correct", "partly" or "wrong"
"unsupported": a list of the statements of the answer that their cited excerpts do not back, \
as written. [] if there is none
"supported": true or false"""
# the last line of the user message, so that the reply starts from the task and not from the answer
JUDGE_ASK = ('Grade this one answer. Return one JSON object with the keys "compared", '
             '"correct", "unsupported" and "supported".')


def passages(questions, sections):
    """question id -> the labeled passage of the question: its section and its text."""
    by_number = {s["section_number"]: s for s in sections}
    found = {}
    for item in questions:
        label = item["relevant"][0]
        section = by_number[label["section_number"]]
        wanted = set(label["block_ids"])
        blocks = [b for b in section["blocks"] if b["block_id"] in wanted]
        if len(blocks) != len(wanted):
            raise Stop(f"{item['id']}: its blocks are not in sections.jsonl. "
                       "Was the FAR parsed again after the gold set was made?")
        found[item["id"]] = {"section": section, "text": "\n".join(b["text"] for b in blocks)}
    return found


def judge_prompt(item, passage, line, chunks):
    known = [n for n in line["citations"] if 1 <= n <= len(line["context"])]
    excerpts = "\n\n".join(
        f"[{n}] {chunks[line['context'][n - 1]]['header']}\n{chunks[line['context'][n - 1]]['text']}"
        for n in known) or "(the answer cites no excerpt)"
    section = passage["section"]
    note = ""
    if item["question_type"] == "clause_selection":
        # for "which clause?" the passage is only the opening of the clause
        note = (f"\n\nNote: the question asks which clause or provision applies. The reference "
                f"passage is the opening of the {section['kind']} at {section['section_number']}, "
                f"{section['clause_title']}. The answer is correct if it names that "
                f"{section['kind']}, by number or by title.")
    return [{"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content":
                f"Question: {item['question']}\n\n"
                f"Reference passage (FAR {section['section_number']}):\n{passage['text']}\n\n"
                f"Quote: {item['answer_span']}{note}\n\n"
                f"Excerpts the answer cites:\n{excerpts}\n\n"
                f"Answer to grade:\n{line['answer']}\n\n{JUDGE_ASK}"}]


def verdict(text):
    """The two verdicts out of a judge reply. None if the reply is not what was asked for."""
    reply = parse_json(text)
    if (not reply or reply.get("correct") not in GRADES
            or not isinstance(reply.get("supported"), bool)):
        return None
    unsupported = reply.get("unsupported") or []
    if isinstance(unsupported, str):
        unsupported = [unsupported]
    return {"correct": reply["correct"],
            # a judge that names a statement and still says true has named a statement
            "supported": reply["supported"] and not unsupported,
            "unsupported": [str(s) for s in unsupported],
            "compared": str(reply.get("compared") or "")}


def judge(chat, model, item, passage, line, chunks):
    # No JSON mode. With it the first judge now and then replied with a list of
    # its own making. parse_json() copes with a bit of text around the object.
    messages = judge_prompt(item, passage, line, chunks)
    reply = chat.ask(model, messages, JUDGE_TOKENS)
    if verdict(reply["text"]) is None:
        # not the object that was asked for. Once more, and that reply is the one kept.
        reply = chat.ask(model, messages, JUDGE_TOKENS, replace=True)
    return verdict(reply["text"]), reply


def judge_all(chat, model, jobs):
    """jobs: (key, item, passage, line, chunks). Returns key -> verdict, and what it cost."""
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [(key, pool.submit(judge, chat, model, *rest)) for key, *rest in jobs]
        try:
            done = [(key, *future.result()) for key, future in futures]
        except BaseException:
            for _, future in futures:
                future.cancel()
            raise
    used = {"answers": len(done),
            "no_verdict": sum(1 for _, found, _ in done if found is None),
            "cost": round(sum(reply["cost"] for _, _, reply in done), 4),
            "cost_this_run": round(sum(reply["cost"] for _, _, reply in done
                                       if not reply["cached"]), 4),
            "tokens_in": sum(reply["tokens_in"] for _, _, reply in done),
            "tokens_out": sum(reply["tokens_out"] for _, _, reply in done),
            "tokens_thinking": sum(reply["tokens_thinking"] for _, _, reply in done)}
    return {key: found for key, found, _ in done}, used


def check(line, item, labels):
    """What can be said about an answer without a judge."""
    context = line["context"]
    known = [n for n in line["citations"] if 1 <= n <= len(context)]
    state = "empty" if not line["answer"] else "refused" if line["refused"] else "answered"
    return {
        "state": state,
        "citations": len(line["citations"]),
        "unknown_citations": len(line["citations"]) - len(known),
        "passage_in_context": any(is_hit(labels[c], item) for c in context),
        "cites_passage": any(is_hit(labels[context[n - 1]], item) for n in known),
    }


def tally(records, judged):
    """Shares over the questions. Every share has all questions under the line."""
    n = len(records)

    def share(test):
        return round(sum(1 for r in records if test(r)) / n, 4)

    out = {
        "questions": n,
        "answered": share(lambda r: r["state"] == "answered"),
        "refused": share(lambda r: r["state"] == "refused"),
        "empty": share(lambda r: r["state"] == "empty"),
        "passage_in_context": share(lambda r: r["passage_in_context"]),
        "refused_with_passage": share(lambda r: r["state"] == "refused"
                                      and r["passage_in_context"]),
        "cites_passage": share(lambda r: r["cites_passage"]),
        "unknown_citation": share(lambda r: r["unknown_citations"] > 0),
        "no_citation": share(lambda r: r["state"] == "answered" and not r["citations"]),
    }
    if judged:
        for grade in GRADES:
            out[grade] = share(lambda r: r.get("correct") == grade)
        out["unsupported"] = share(lambda r: r.get("supported") is False)
        out["correct_and_supported"] = share(lambda r: r.get("correct") == "correct"
                                             and r.get("supported") is True)
        out["no_verdict"] = share(lambda r: r["state"] == "answered" and "correct" not in r)
    return out


def usage(model, lines):
    """Tokens, cost and seconds of one answer file."""
    n = len(lines)
    seconds = [line["seconds"] for line in lines]
    price_in, price_out = model["price"]
    tokens_in = sum(line["tokens"]["in"] for line in lines)
    tokens_out = sum(line["tokens"]["out"] for line in lines)
    return {
        "tokens_per_answer": {"in": round(tokens_in / n), "out": round(tokens_out / n),
                              "thinking": round(sum(line["tokens"]["thinking"]
                                                    for line in lines) / n)},
        "answer_words": round(statistics.mean(len(line["answer"].split()) for line in lines)),
        "citations_per_answer": round(statistics.mean(len(line["citations"])
                                                      for line in lines), 2),
        # what the gateway charged, and the same tokens at the price in MODELS
        "dollars_per_1000": round(sum(line["cost"] for line in lines) / n * 1000, 4),
        "dollars_per_1000_at_list_price": round(
            (tokens_in * price_in + tokens_out * price_out) / 1e6 / n * 1000, 4),
        "seconds": {"median": round(statistics.median(seconds), 2),
                    "p95": round(percentile(seconds, 0.95), 2),
                    "slowest": round(max(seconds), 2)},
        "providers": sorted({line["provider"] or "?" for line in lines}),
    }


def agreement(pairs):
    """How far two judges give the same verdicts. pairs: (first, second) verdicts of one answer."""
    table = {a: {b: 0 for b in GRADES} for a in GRADES}
    for first, second in pairs:
        table[first["correct"]][second["correct"]] += 1
    return {
        "answers": len(pairs),
        "same_correct": sum(table[g][g] for g in GRADES),
        # the line that matters for the scores: correct against partly or wrong
        "same_correct_or_not": sum(1 for a, b in pairs
                                   if (a["correct"] == "correct") == (b["correct"] == "correct")),
        "same_supported": sum(1 for a, b in pairs if a["supported"] == b["supported"]),
        "correct_first_by_second": table,
        "supported": {"both": sum(1 for a, b in pairs if a["supported"] and b["supported"]),
                      "only_first": sum(1 for a, b in pairs
                                        if a["supported"] and not b["supported"]),
                      "only_second": sum(1 for a, b in pairs
                                         if not a["supported"] and b["supported"]),
                      "neither": sum(1 for a, b in pairs
                                     if not a["supported"] and not b["supported"])},
    }


def review_sample(records, names, count, seed=SEED):
    """Answers to read by hand: the same number per model, half of them with a fault found."""
    picked = []
    for i, name in enumerate(names):
        mine = [r for r in records[name].values() if "correct" in r]
        faulty = [r for r in mine if r["correct"] != "correct" or not r["supported"]]
        fine = [r for r in mine if r["correct"] == "correct" and r["supported"]]
        rng = random.Random(f"{seed}:{name}")
        rng.shuffle(faulty)
        rng.shuffle(fine)
        want = count // len(names) + (1 if i < count % len(names) else 0)
        half = min(len(faulty), (want + 1) // 2)
        picked += faulty[:half] + fine[:want - half]
    return picked


def quoted(text):
    return "\n".join("> " + line for line in text.splitlines())


def write_review(path, picked, gold, passage_of, answers, chunks, judge_id):
    lines = ["# Answers to read by hand", "",
             f"{len(picked)} answers with the verdicts of {judge_id}. Half were picked among the "
             "answers it found fault with, so this is not a picture of how good the answers are. "
             "It is for checking the judge: read the answer against the passage and the cited "
             "excerpts and see whether you would have said the same.", ""]
    for i, record in enumerate(picked, 1):
        item, passage = gold[record["id"]], passage_of[record["id"]]
        line = answers[record["model"]][record["id"]]
        lines += [f"## {i}. {record['id']}  ({record['model']})", "",
                  f"**Question:** {item['question']}", "",
                  f"**Passage**, FAR {passage['section']['section_number']}:", "",
                  quoted(passage["text"]), "",
                  f"**Quote:** {item['answer_span']}", "",
                  f"**Answer:** {line['answer']}", ""]
        for n in line["citations"]:
            if not 1 <= n <= len(line["context"]):
                lines += [f"[{n}] is not one of the {len(line['context'])} excerpts", ""]
                continue
            chunk = chunks[line["context"][n - 1]]
            lines += [f"[{n}] {chunk['header']}", "", quoted(chunk["text"]), ""]
        said = f"**Judge:** {record['correct']}, " + (
            "supported" if record["supported"] else "not supported")
        if record["unsupported"]:
            said += ". Not backed: " + " / ".join(record["unsupported"])
        lines += [said.rstrip(".") + ".", "", record["compared"], ""]
        if "second" in record:
            second = record["second"]
            lines += [f"**Second judge:** {second['correct']}, "
                      + ("supported" if second["supported"] else "not supported") + ".", ""]
        if not record["passage_in_context"]:
            lines += ["The passage was not among the excerpts the model was given.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def print_report(report):
    models = report["models"]
    judged = "judge" in report
    print(f"{report['split']}: {report['questions']} questions"
          + (f" of {report['questions_in_split']}" if report["questions"]
             != report["questions_in_split"] else "")
          + (f", judged by {report['judge']['model']}" if judged else ", not judged"))

    heads = ["answered", "refused"] + (["correct", "partly", "wrong", "unsupp.", "corr+supp"]
                                       if judged else []) + ["cites it", "in context"]
    keys = ["answered", "refused"] + (["correct", "partly", "wrong", "unsupported",
                                       "correct_and_supported"] if judged else []) + [
                                           "cites_passage", "passage_in_context"]
    print(f"  {'':<10}" + " ".join(f"{h:>10}" for h in heads))
    for name, model in models.items():
        print(f"  {name:<10}" + " ".join(f"{model['all'][k]:>10.1%}" for k in keys))
    if judged:
        print("  unsupp.: answered, and a statement is not backed by the excerpt it cites. "
              "corr+supp: correct and supported.")
    print("  cites it: the answer cites the labeled passage. in context: the passage was among "
          "the excerpts.")

    key = "correct_and_supported" if judged else "cites_passage"
    for title, groups, order in (("question type", "by_type", TYPE_ORDER),
                                 ("style", "by_style", STYLE_ORDER)):
        names = [g for g in order if any(g in m.get(groups, {}) for m in models.values())]
        if not names:
            continue
        print(f"\n  {key.replace('_', ' ')}, by {title}")
        sizes = next(iter(models.values()))[groups]
        print(f"  {'':<10}" + " ".join(f"{g[:12] + ' ' + str(sizes[g]['questions']):>16}"
                                       for g in names))
        for name, model in models.items():
            print(f"  {name:<10}" + " ".join(f"{model[groups][g][key]:>16.1%}" for g in names))

    print(f"\n  {'':<10} {'tokens in':>10} {'out':>6} {'words':>6} {'cites':>6} "
          f"{'$ per 1,000':>12} {'at list':>8} {'median s':>9} {'95th s':>7}")
    for name, model in models.items():
        tokens = model["tokens_per_answer"]
        print(f"  {name:<10} {tokens['in']:>10,} {tokens['out']:>6} {model['answer_words']:>6} "
              f"{model['citations_per_answer']:>6.1f} {model['dollars_per_1000']:>12.3f} "
              f"{model['dollars_per_1000_at_list_price']:>8.3f} "
              f"{model['seconds']['median']:>9.1f} {model['seconds']['p95']:>7.1f}")

    if judged:
        cost = report["judge"]["used"]
        print(f"\n  judge: {cost['answers']:,} answers, {cost['no_verdict']} without a verdict, "
              f"${cost['cost']:.2f} in all, ${cost['cost_this_run']:.2f} of it in this run")
    check = report.get("judge_check")
    if check:
        n = check["answers"]
        print(f"  second judge {report['second_judge']['model']} on {n} of the answers: the "
              f"same verdict on correct for {check['same_correct']} "
              f"({check['same_correct_or_not']} on correct or not), "
              f"on supported for {check['same_supported']}")


def parse_args():
    ap = argparse.ArgumentParser(description="Check and judge the answers of answer_far.py.")
    ap.add_argument("--answers", type=Path, default=Path("data/answers"),
                    help="folder of answer files")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--sections", type=Path, default=Path("data/parsed/sections.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/eval"), help="output folder")
    ap.add_argument("--cache", type=Path, default=Path("data/answers/cache"),
                    help="where the judge replies are kept")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="score the answers of this split (default: dev)")
    ap.add_argument("--second", type=int, default=SECOND_ANSWERS, metavar="N",
                    help=f"answers the second judge grades too (default: {SECOND_ANSWERS})")
    ap.add_argument("--review", type=int, default=REVIEW_ITEMS, metavar="N",
                    help=f"answers in answer_review.md (default: {REVIEW_ITEMS})")
    ap.add_argument("--no-judge", action="store_true", help="only the checks in code")
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.answers, args.gold, args.chunks, args.sections):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2

    gold = {item["id"]: item for item in read_jsonl(args.gold) if item["split"] == args.split}
    answers = {}        # model -> question id -> line of its answer file
    for name in MODELS:
        path = args.answers / f"{name}.{args.split}.jsonl"
        if path.is_file():
            answers[name] = {line["id"]: line for line in read_jsonl(path)}
    if not answers:
        print(f"error: no answer files for the {args.split} split in {args.answers}. "
              "Run: uv run answer_far.py", file=sys.stderr)
        return 2
    names = list(answers)
    ids = set(answers[names[0]])
    if any(set(answers[name]) != ids for name in names) or not ids <= set(gold):
        print(f"error: the answer files in {args.answers} are not for the same questions of "
              f"{args.gold}. Run answer_far.py again for all models.", file=sys.stderr)
        return 2
    questions = [item for item in gold.values() if item["id"] in ids]
    if args.split == "test":
        print("warning: these are the test questions. Use them for final numbers only, "
              "all tuning belongs on dev.", file=sys.stderr)

    # which chunk file the excerpts are from is read off their ids, as in score_runs.py
    strategy = next(iter(answers[names[0]].values()))["context"][0].split(":", 1)[0]
    chunk_path = args.chunks / f"{strategy}.jsonl"
    chunks = {c["chunk_id"]: c for c in read_jsonl(chunk_path)}
    labels = load_chunks(chunk_path)
    try:
        passage_of = passages(questions, read_jsonl(args.sections))
    except Stop as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    records = {name: {} for name in names}      # model -> question id -> checks and verdicts
    for name in names:
        for q in questions:
            record = {"id": q["id"], "model": name, "question_type": q["question_type"]}
            if "style" in q:
                record["style"] = q["style"]
            record.update(check(answers[name][q["id"]], q, labels))
            records[name][q["id"]] = record

    report = {"split": args.split, "gold": str(args.gold), "questions": len(questions),
              "questions_in_split": len(gold), "chunks": strategy}
    if not args.no_judge:
        first, second = JUDGES[JUDGE], JUDGES[SECOND_JUDGE]
        chat = Chat(read_key(), args.cache)
        jobs = [((name, q["id"]), q, passage_of[q["id"]], answers[name][q["id"]], chunks)
                for name in names for q in questions
                if records[name][q["id"]]["state"] == "answered"]
        print(f"{len(jobs):,} answers to {first['id']}", flush=True)
        try:
            verdicts, used = judge_all(chat, first, jobs)
            for (name, question_id), found in verdicts.items():
                if found:
                    record = records[name][question_id]
                    record.update(found)
                    # a citation of an excerpt that is not there backs nothing
                    record["supported"] = (found["supported"] and record["citations"] > 0
                                           and not record["unknown_citations"])
            report["judge"] = {"model": first["id"], "provider": first["provider"],
                               "effort": first["effort"], "used": used}

            judged = [job for job in jobs if verdicts[job[0]]]
            sample = random.Random(SEED).sample(judged, min(args.second, len(judged)))
            if sample:
                print(f"{len(sample)} of them to {second['id']}", flush=True)
                again, used = judge_all(chat, second, sample)
                pairs = []
                for (name, question_id), found in again.items():
                    if found:
                        records[name][question_id]["second"] = {
                            "correct": found["correct"], "supported": found["supported"]}
                        pairs.append((verdicts[(name, question_id)], found))
                report["second_judge"] = {"model": second["id"], "provider": second["provider"],
                                          "effort": second["effort"], "used": used}
                report["judge_check"] = agreement(pairs)
        except (Stop, Unreachable) as problem:
            print(f"error: {problem}\nThe replies so far are on disk. Run the same command "
                  "again to go on from there.", file=sys.stderr)
            return 2

    judged = "judge" in report
    report["models"] = {}
    for name in names:
        mine = list(records[name].values())
        by_type = {t: [r for r in mine if r["question_type"] == t] for t in TYPE_ORDER}
        by_style = {s: [r for r in mine if r.get("style") == s] for s in STYLE_ORDER}
        model = {"model": MODELS[name]["id"], "provider": MODELS[name]["provider"],
                 "effort": MODELS[name]["effort"],
                 "all": tally(mine, judged),
                 "by_type": {t: tally(rs, judged) for t, rs in by_type.items() if rs}}
        if any(by_style.values()):
            model["by_style"] = {s: tally(rs, judged) for s, rs in by_style.items() if rs}
        model.update(usage(MODELS[name], list(answers[name].values())))
        report["models"][name] = model

    suffix = "" if args.split == "dev" else "." + args.split
    args.output.mkdir(parents=True, exist_ok=True)
    report_path = args.output / f"answers{suffix}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8")
    verdicts_path = args.output / f"answer_verdicts{suffix}.jsonl"
    with verdicts_path.open("w", encoding="utf-8") as f:
        for name in names:
            for record in records[name].values():
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
    wrote = f"{report_path}, {verdicts_path}"
    if judged and args.review:
        review_path = args.output / f"answer_review{suffix}.md"
        picked = review_sample(records, names, args.review)
        write_review(review_path, picked, gold, passage_of, answers, chunks,
                     report["judge"]["model"])
        wrote += f", {review_path}"

    print_report(report)
    if args.split == "test":
        print("\n  These are test scores. Do not tune anything on them.")
    print(f"\n  wrote      {wrote}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
