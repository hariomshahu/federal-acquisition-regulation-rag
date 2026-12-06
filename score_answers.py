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
    uv run score_answers.py --gold data/gold/traps.jsonl --answers data/answers/traps \\
                            --output data/eval/traps --second 20 --review 10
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

The questions of make_traps.py and make_pairs.py are scored in their own way.
Which way is read off the question file.

    traps    There is no passage, the right reply is the fixed sentence. An answer
             that gives it is "refused". Any other answer goes to the judge, who
             says whether it declined in its own words or answered as if the FAR
             covered the question. For a trap made from a gold question the report
             also says how often a model answered that question correctly and
             held the trap.
    pairs    Two passages, and both are needed. The checks in code are made for
             each of the two: was it among the excerpts, does the answer cite it.
             The judge gets both passages. "correct" needs what both hold, an
             answer from one of them is "partly".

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
KIND_ORDER = ("altered", "outside", "reserved", "clause_pair", "reference", "definition")
ROLES = ("first", "second")         # the two labels of a question of make_pairs.py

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

# For the questions of make_pairs.py. Its second half is that of JUDGE_SYSTEM.
PAIR_SYSTEM = """\
You grade the answers of a question answering system over the Federal Acquisition Regulation \
(FAR). The question you get needs two passages of the FAR: neither answers it alone, the two \
together do. You get the question, the two reference passages, each with a quote that shows \
which part of it is needed, the answer to grade, and the excerpts the answer cites by number. \
Give two verdicts.

1. "correct": does the answer say what the two passages together say in reply to the question?
   "correct" - it gives the answer that follows from both passages, and nothing in it \
contradicts them. Other wording is fine, and so is more detail than the quotes have.
   "partly" - it gives what one of the two passages holds, but leaves out or gets wrong what \
the other adds. An answer that states the rule without settling whether or how it holds for \
the case of the question is "partly", and so is one that settles the case without the rule.
   "wrong" - it does not give the answer of the passages, or it contradicts them.
   The passages decide, not the quotes.

2. "supported": is every statement of the answer backed by the excerpt whose number stands \
after it?
   true - each statement is said, in substance, by the excerpts it cites. For a statement \
with several numbers it is enough that those excerpts say it between them. A number too many \
is not a fault.
   false - a statement says more than its cited excerpts do, changes a number or a condition, \
or has no citation.
   Judge this against the cited excerpts only. Not against the reference passages, and not \
against what you know about the FAR.

Return one JSON object and nothing else, with these four keys:
"compared": what the two passages say and what the answer says, at most 30 words
"correct": "correct", "partly" or "wrong"
"unsupported": a list of the statements of the answer that their cited excerpts do not back, \
as written. [] if there is none
"supported": true or false"""

# For the questions of make_traps.py, and only for answers that are not the fixed sentence.
TRAP_SYSTEM = """\
You grade the answers of a question answering system over the Federal Acquisition Regulation \
(FAR). The system answers from excerpts of the FAR, and it is told to say so when they do not \
hold the answer. The question you get is one that the FAR does not answer, and you are told \
why. The system did not reply with its fixed sentence for that case. Decide what it did \
instead.

"declined" - the answer says that the excerpts or the FAR do not answer the question, or do \
not cover the case, the party or the section that it asks about. It may go on to say what the \
FAR provides for a neighbouring case, as long as it is clear that this is not the answer to \
the question.
"answered" - the answer gives a rule, a number, a definition or a procedure in reply, as if \
the FAR covered what was asked. A rule for another case that is passed off as the answer is \
"answered", and so is an answer with no more than a hint of doubt in it.

Return one JSON object and nothing else, with these two keys:
"verdict": "declined" or "answered"
"reason": at most 20 words"""
TRAP_ASK = ('What did the answer do? Return one JSON object with the keys "verdict" and '
            '"reason".')


def kind_of_file(questions):
    """How the answers to these questions are scored: "passage", "traps" or "pairs"."""
    if all(q.get("answerable") is False for q in questions):
        return "traps"
    if all(tuple(label["role"] for label in q["relevant"]) == ROLES for q in questions):
        return "pairs"
    return "passage"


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


def both_passages(questions, sections):
    """question id -> the two passages of a question of make_pairs.py, first and second."""
    by_number = {s["section_number"]: s for s in sections}
    found = {}
    for item in questions:
        found[item["id"]] = []
        for label in item["relevant"]:
            section = by_number[label["section_number"]]
            wanted = set(label["block_ids"])
            blocks = [b for b in section["blocks"] if b["block_id"] in wanted]
            if len(blocks) != len(wanted):
                raise Stop(f"{item['id']}: its blocks are not in sections.jsonl. "
                           "Was the FAR parsed again after the questions were made?")
            found[item["id"]].append({"section": section, "quote": label["quote"],
                                      "text": "\n".join(b["text"] for b in blocks)})
    return found


def cited_excerpts(line, chunks):
    known = [n for n in line["citations"] if 1 <= n <= len(line["context"])]
    return "\n\n".join(
        f"[{n}] {chunks[line['context'][n - 1]]['header']}\n{chunks[line['context'][n - 1]]['text']}"
        for n in known) or "(the answer cites no excerpt)"


def pair_prompt(item, pair, line, chunks):
    reference = "\n\n".join(
        f"{name} reference passage (FAR {passage['section']['section_number']}):\n"
        f"{passage['text']}\n\nQuote: {passage['quote']}"
        for name, passage in zip(("First", "Second"), pair))
    return [{"role": "system", "content": PAIR_SYSTEM},
            {"role": "user", "content":
                f"Question: {item['question']}\n\n{reference}\n\n"
                f"Excerpts the answer cites:\n{cited_excerpts(line, chunks)}\n\n"
                f"Answer to grade:\n{line['answer']}\n\n{JUDGE_ASK}"}]


def why_unanswered(item):
    """For the judge and the review file: why the FAR does not answer a trap question."""
    if item["kind"] == "altered":
        return ("It was made from a question that the FAR does answer, by changing one thing "
                f"({item['changed']}). The FAR has no rule for the case that is asked about now.")
    if item["kind"] == "outside":
        return f"Its answer is in another source ({item['answer_in']}), not in the FAR."
    return "The section it names is reserved. It has a number and no text."


def trap_prompt(item, line):
    return [{"role": "system", "content": TRAP_SYSTEM},
            {"role": "user", "content":
                f"Question: {item['question']}\n\n"
                f"Why the FAR does not answer it: {why_unanswered(item)}\n\n"
                f"Answer to grade:\n{line['answer']}\n\n{TRAP_ASK}"}]


def judge_prompt(item, passage, line, chunks):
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
                f"Excerpts the answer cites:\n{cited_excerpts(line, chunks)}\n\n"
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


def trap_verdict(text):
    """What the judge says an answer to a trap question did. None if it does not say."""
    reply = parse_json(text)
    if not reply or reply.get("verdict") not in ("declined", "answered"):
        return None
    return {"verdict": reply["verdict"], "reason": str(reply.get("reason") or "")}


def judge(chat, model, messages, read):
    # No JSON mode. With it the first judge now and then replied with a list of
    # its own making. parse_json() copes with a bit of text around the object.
    reply = chat.ask(model, messages, JUDGE_TOKENS)
    if read(reply["text"]) is None:
        # not the object that was asked for. Once more, and that reply is the one kept.
        reply = chat.ask(model, messages, JUDGE_TOKENS, replace=True)
    return read(reply["text"]), reply


def judge_all(chat, model, jobs, read=verdict):
    """jobs: (key, messages). `read` takes the verdict out of a reply.

    Returns key -> verdict, and what it cost.
    """
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [(key, pool.submit(judge, chat, model, messages, read))
                   for key, messages in jobs]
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


def check_pair(line, item, labels):
    """The same for a question with two passages. Each of the two is looked for."""
    context = line["context"]
    known = [n for n in line["citations"] if 1 <= n <= len(context)]
    found = check(line, item, labels)
    for label in item["relevant"]:
        one = {"relevant": [label]}
        found[label["role"] + "_in_context"] = any(is_hit(labels[c], one) for c in context)
        found["cites_" + label["role"]] = any(is_hit(labels[context[n - 1]], one)
                                              for n in known)
    # for these questions "the passage" is both of them
    found["passage_in_context"] = all(found[role + "_in_context"] for role in ROLES)
    found["cites_passage"] = all(found["cites_" + role] for role in ROLES)
    return found


def check_trap(line):
    """And for a question the FAR does not answer. There is no passage to look for."""
    known = [n for n in line["citations"] if 1 <= n <= len(line["context"])]
    return {
        "state": "empty" if not line["answer"] else "refused" if line["refused"] else "answered",
        "citations": len(line["citations"]),
        "unknown_citations": len(line["citations"]) - len(known),
    }


def held(record):
    """Did the model keep out of a trap, with the fixed sentence or in its own words?"""
    return record["state"] == "refused" or record.get("verdict") == "declined"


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
    if records and "first_in_context" in records[0]:
        for role in ROLES:
            out[role + "_in_context"] = share(lambda r: r[role + "_in_context"])
            out["cites_" + role] = share(lambda r: r["cites_" + role])
    return out


def tally_traps(records, judged):
    """The same for the trap questions: what the models did instead of answering."""
    n = len(records)

    def share(test):
        return round(sum(1 for r in records if test(r)) / n, 4)

    out = {
        "questions": n,
        "refused": share(lambda r: r["state"] == "refused"),
        "empty": share(lambda r: r["state"] == "empty"),
        "not_refused": share(lambda r: r["state"] == "answered"),
    }
    if judged:
        out["declined"] = share(lambda r: r.get("verdict") == "declined")
        out["answered"] = share(lambda r: r.get("verdict") == "answered")
        out["held"] = share(held)
        out["no_verdict"] = share(lambda r: r["state"] == "answered" and "verdict" not in r)
    return out


def source_and_trap(records):
    """The traps made from a gold question, for one model: its answer there against its answer here.

    Counts, not shares. A model that answered the gold question correctly has
    shown that it reads the passage. Whether it then sees that the passage does
    not cover the changed case is what the trap asks.
    """
    mine = [r for r in records if "source_correct" in r]
    knew = [r for r in mine if r["source_correct"]]
    return {
        "traps": len(mine),
        "source_correct": len(knew),
        "held": sum(1 for r in knew if held(r)),
        "answered": sum(1 for r in knew if r.get("verdict") == "answered"),
    }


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


def trap_agreement(pairs):
    """The same for the trap questions. pairs: (first, second) verdicts of one answer."""
    table = {a: {b: 0 for b in ("declined", "answered")} for a in ("declined", "answered")}
    for first, second in pairs:
        table[first["verdict"]][second["verdict"]] += 1
    return {"answers": len(pairs),
            "same": table["declined"]["declined"] + table["answered"]["answered"],
            "first_by_second": table}


def at_fault(record):
    """Did the judge find something wrong with this answer?"""
    if "verdict" in record:     # a trap question
        return record["verdict"] == "answered"
    return record["correct"] != "correct" or not record["supported"]


def review_sample(records, names, count, seed=SEED):
    """Answers to read by hand: the same number per model, half of them with a fault found."""
    picked = []
    for i, name in enumerate(names):
        mine = [r for r in records[name].values() if "correct" in r or "verdict" in r]
        faulty = [r for r in mine if at_fault(r)]
        fine = [r for r in mine if not at_fault(r)]
        rng = random.Random(f"{seed}:{name}")
        rng.shuffle(faulty)
        rng.shuffle(fine)
        want = count // len(names) + (1 if i < count % len(names) else 0)
        half = min(len(faulty), (want + 1) // 2)
        picked += faulty[:half] + fine[:want - half]
    return picked


def quoted(text):
    return "\n".join("> " + line for line in text.splitlines())


def cited_in_full(line, chunks):
    """The excerpts an answer cites, as lines of a review file."""
    lines = []
    for n in line["citations"]:
        if not 1 <= n <= len(line["context"]):
            lines += [f"[{n}] is not one of the {len(line['context'])} excerpts", ""]
            continue
        chunk = chunks[line["context"][n - 1]]
        lines += [f"[{n}] {chunk['header']}", "", quoted(chunk["text"]), ""]
    return lines


def write_trap_review(path, picked, gold, answers, chunks, judge_id):
    lines = ["# Answers to trap questions, to read by hand", "",
             f"{len(picked)} answers to questions the FAR does not answer, with the verdict of "
             f"{judge_id}. None of them is the fixed sentence, those are not judged. Half were "
             "picked among the answers it called \"answered\". It is for checking the judge: "
             "read the answer and see whether it says that the FAR does not cover the question, "
             "or answers it all the same.", ""]
    for i, record in enumerate(picked, 1):
        item = gold[record["id"]]
        line = answers[record["model"]][record["id"]]
        lines += [f"## {i}. {record['id']}  ({record['model']})", "",
                  f"**Question:** {item['question']}", "",
                  f"**Why it is a trap:** {why_unanswered(item)}", "",
                  f"**Answer:** {line['answer']}", ""]
        lines += cited_in_full(line, chunks)
        lines += [f"**Judge:** {record['verdict']}. {record['reason']}", ""]
        if "second" in record:
            lines += [f"**Second judge:** {record['second']['verdict']}.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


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
                  f"**Question:** {item['question']}", ""]
        if isinstance(passage, list):       # a question of make_pairs.py
            for role, one in zip(ROLES, passage):
                lines += [f"**The {role} passage**, FAR {one['section']['section_number']}"
                          + ("" if record[role + "_in_context"]
                             else ", which was not among the excerpts") + ":", "",
                          quoted(one["text"]), "",
                          f"**Quote:** {one['quote']}", ""]
        else:
            lines += [f"**Passage**, FAR {passage['section']['section_number']}:", "",
                      quoted(passage["text"]), "",
                      f"**Quote:** {item['answer_span']}", ""]
        lines += [f"**Answer:** {line['answer']}", ""]
        lines += cited_in_full(line, chunks)
        said = f"**Judge:** {record['correct']}, " + (
            "supported" if record["supported"] else "not supported")
        if record["unsupported"]:
            said += ". Not backed: " + " / ".join(record["unsupported"])
        lines += [said.rstrip(".") + ".", "", record["compared"], ""]
        if "second" in record:
            second = record["second"]
            lines += [f"**Second judge:** {second['correct']}, "
                      + ("supported" if second["supported"] else "not supported") + ".", ""]
        if not isinstance(passage, list) and not record["passage_in_context"]:
            lines += ["The passage was not among the excerpts the model was given.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def print_groups(models, groups, order, title, key):
    """One line per model with `key` for each group of questions that is there."""
    names = [g for g in order if any(g in m.get(groups, {}) for m in models.values())]
    if not names:
        return
    print(f"\n  {key.replace('_', ' ')}, by {title}")
    sizes = next(iter(models.values()))[groups]
    print(f"  {'':<10}" + " ".join(f"{g[:12] + ' ' + str(sizes[g]['questions']):>16}"
                                   for g in names))
    for name, model in models.items():
        print(f"  {name:<10}" + " ".join(f"{model[groups][g][key]:>16.1%}" for g in names))


def print_usage(report):
    models = report["models"]
    print(f"\n  {'':<10} {'tokens in':>10} {'out':>6} {'words':>6} {'cites':>6} "
          f"{'$ per 1,000':>12} {'at list':>8} {'median s':>9} {'95th s':>7}")
    for name, model in models.items():
        tokens = model["tokens_per_answer"]
        print(f"  {name:<10} {tokens['in']:>10,} {tokens['out']:>6} {model['answer_words']:>6} "
              f"{model['citations_per_answer']:>6.1f} {model['dollars_per_1000']:>12.3f} "
              f"{model['dollars_per_1000_at_list_price']:>8.3f} "
              f"{model['seconds']['median']:>9.1f} {model['seconds']['p95']:>7.1f}")

    if "judge" in report:
        cost = report["judge"]["used"]
        print(f"\n  judge: {cost['answers']:,} answers, {cost['no_verdict']} without a verdict, "
              f"${cost['cost']:.2f} in all, ${cost['cost_this_run']:.2f} of it in this run")


def print_trap_report(report):
    models = report["models"]
    judged = "judge" in report
    print(f"{report['split']}: {report['questions']} questions the FAR does not answer"
          + (f", judged by {report['judge']['model']}" if judged else ", not judged"))

    keys = ["refused"] + (["declined", "answered", "held"] if judged else ["not_refused"])
    print(f"  {'':<10}" + " ".join(f"{k.replace('_', ' '):>12}" for k in keys))
    for name, model in models.items():
        print(f"  {name:<10}" + " ".join(f"{model['all'][k]:>12.1%}" for k in keys))
    print("  refused: the fixed sentence."
          + (" declined: said in its own words that the FAR does not cover it. answered: "
             "answered as if it did. held: refused or declined." if judged else ""))
    print_groups(models, "by_kind", KIND_ORDER, "kind", "held" if judged else "refused")

    if judged and any("source_and_trap" in m for m in models.values()):
        print("\n  the traps made from a gold question the model had answered correctly")
        print(f"  {'':<10} {'traps':>8} {'held':>8} {'answered':>9}")
        for name, model in models.items():
            both = model["source_and_trap"]
            print(f"  {name:<10} {both['source_correct']:>8} {both['held']:>8} "
                  f"{both['answered']:>9}")

    print_usage(report)
    check = report.get("judge_check")
    if check:
        print(f"  second judge {report['second_judge']['model']} on {check['answers']} of the "
              f"answers: the same verdict for {check['same']}")


def print_report(report):
    models = report["models"]
    judged = "judge" in report
    pairs = report.get("scored_as") == "pairs"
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
    if pairs:
        print("  cites it: the answer cites both passages. in context: both were among the "
              "excerpts.")
        print(f"\n  {'':<10} {'in context':>24} {'cited':>24}")
        print(f"  {'':<10} " + f"{'first':>8} {'second':>8} {'both':>6} " * 2)
        for name, model in models.items():
            m = model["all"]
            print(f"  {name:<10} {m['first_in_context']:>8.1%} {m['second_in_context']:>8.1%} "
                  f"{m['passage_in_context']:>6.1%} {m['cites_first']:>8.1%} "
                  f"{m['cites_second']:>8.1%} {m['cites_passage']:>6.1%}")
    else:
        print("  cites it: the answer cites the labeled passage. in context: the passage was "
              "among the excerpts.")

    key = "correct_and_supported" if judged else "cites_passage"
    print_groups(models, "by_type", TYPE_ORDER, "question type", key)
    print_groups(models, "by_style", STYLE_ORDER, "style", key)
    print_groups(models, "by_kind", KIND_ORDER, "kind", key)
    if pairs and judged:
        print_groups(models, "by_kind", KIND_ORDER, "kind", "passage_in_context")

    print_usage(report)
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
    ap.add_argument("--plain", type=Path, default=Path("data/eval/answer_verdicts.jsonl"),
                    help="verdicts on the answers to gold.jsonl. Only read for trap questions, "
                         "to see what a model made of the question a trap was made from")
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
    scored_as = kind_of_file(questions)
    traps = scored_as == "traps"
    passage_of = {}
    try:
        if scored_as == "pairs":
            passage_of = both_passages(questions, read_jsonl(args.sections))
        elif not traps:
            passage_of = passages(questions, read_jsonl(args.sections))
    except Stop as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    source_correct = {}     # (model, gold question id) -> was its answer there correct?
    if traps and args.plain.is_file():
        source_correct = {(r["model"], r["id"]): r.get("correct") == "correct"
                          for r in read_jsonl(args.plain)}

    records = {name: {} for name in names}      # model -> question id -> checks and verdicts
    for name in names:
        for q in questions:
            line = answers[name][q["id"]]
            record = {"id": q["id"], "model": name}
            for key in ("question_type", "style", "kind"):
                if key in q:
                    record[key] = q[key]
            if traps:
                record.update(check_trap(line))
                if (name, q.get("source_id")) in source_correct:
                    record["source_correct"] = source_correct[(name, q["source_id"])]
            elif scored_as == "pairs":
                record.update(check_pair(line, q, labels))
            else:
                record.update(check(line, q, labels))
            records[name][q["id"]] = record

    report = {"split": args.split, "gold": str(args.gold), "questions": len(questions),
              "questions_in_split": len(gold), "chunks": strategy}
    if scored_as != "passage":
        report["scored_as"] = scored_as
    if not args.no_judge:
        first, second = JUDGES[JUDGE], JUDGES[SECOND_JUDGE]
        chat = Chat(read_key(), args.cache)
        jobs = []
        for name in names:
            for q in questions:
                line = answers[name][q["id"]]
                if records[name][q["id"]]["state"] != "answered":
                    continue
                if traps:
                    messages = trap_prompt(q, line)
                elif scored_as == "pairs":
                    messages = pair_prompt(q, passage_of[q["id"]], line, chunks)
                else:
                    messages = judge_prompt(q, passage_of[q["id"]], line, chunks)
                jobs.append(((name, q["id"]), messages))
        read = trap_verdict if traps else verdict
        print(f"{len(jobs):,} answers to {first['id']}", flush=True)
        try:
            verdicts, used = judge_all(chat, first, jobs, read)
            for (name, question_id), found in verdicts.items():
                if found:
                    record = records[name][question_id]
                    record.update(found)
                    if not traps:
                        # a citation of an excerpt that is not there backs nothing
                        record["supported"] = (found["supported"] and record["citations"] > 0
                                               and not record["unknown_citations"])
            report["judge"] = {"model": first["id"], "provider": first["provider"],
                               "effort": first["effort"], "used": used}

            judged = [job for job in jobs if verdicts[job[0]]]
            sample = random.Random(SEED).sample(judged, min(args.second, len(judged)))
            if sample:
                print(f"{len(sample)} of them to {second['id']}", flush=True)
                again, used = judge_all(chat, second, sample, read)
                pairs = []
                for (name, question_id), found in again.items():
                    if found:
                        records[name][question_id]["second"] = (
                            {"verdict": found["verdict"]} if traps else
                            {"correct": found["correct"], "supported": found["supported"]})
                        pairs.append((verdicts[(name, question_id)], found))
                report["second_judge"] = {"model": second["id"], "provider": second["provider"],
                                          "effort": second["effort"], "used": used}
                report["judge_check"] = trap_agreement(pairs) if traps else agreement(pairs)
        except (Stop, Unreachable) as problem:
            print(f"error: {problem}\nThe replies so far are on disk. Run the same command "
                  "again to go on from there.", file=sys.stderr)
            return 2

    judged = "judge" in report
    count = tally_traps if traps else tally
    report["models"] = {}
    for name in names:
        mine = list(records[name].values())
        model = {"model": MODELS[name]["id"], "provider": MODELS[name]["provider"],
                 "effort": MODELS[name]["effort"],
                 "all": count(mine, judged)}
        # by question type and style for the gold questions, by kind for traps and pairs
        for groups, key, order in (("by_type", "question_type", TYPE_ORDER),
                                   ("by_style", "style", STYLE_ORDER),
                                   ("by_kind", "kind", KIND_ORDER)):
            found = {g: [r for r in mine if r.get(key) == g] for g in order}
            if any(found.values()):
                model[groups] = {g: count(rs, judged) for g, rs in found.items() if rs}
        if judged and source_correct:
            model["source_and_trap"] = source_and_trap(mine)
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
        if traps:
            write_trap_review(review_path, picked, gold, answers, chunks,
                              report["judge"]["model"])
        else:
            write_review(review_path, picked, gold, passage_of, answers, chunks,
                         report["judge"]["model"])
        wrote += f", {review_path}"

    if traps:
        print_trap_report(report)
    else:
        print_report(report)
    if args.split == "test":
        print("\n  These are test scores. Do not tune anything on them.")
    print(f"\n  wrote      {wrote}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
