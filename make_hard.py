#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
A second, harder question set, worded the way make_gold.py does not word them.

    uv run make_hard.py

The questions in gold.jsonl are full sentences, written by a model that was
looking at the passage, and none of them names a section. Retrieval on them
is close to solved. This adds three styles that people use and that set
lacks:

    cited      names the section or clause: "What does FAR 52.212-4 say about termination?"
    keyword    what gets typed into a search box: "micro-purchase threshold construction"
    summary    a question written from a plain-language note about the passage,
               by a model that never saw the passage, so it shares fewer words with it

Every hard question is written for the passage of a question that is already
in gold.jsonl. So the label is the one that was checked there, and the
question goes into the split of its source. A test passage never gets a dev
question.

Reads data/gold/gold.jsonl and data/parsed/sections.jsonl, writes into data/gold/:

    hard.jsonl            the questions, in the format of gold.jsonl plus "style" and "source_id"
    hard_rejected.jsonl   candidates that were thrown out, and why
    hard_report.json      counts by style, type and split, and how many words questions share
                          with their passage
    hard_review.md        every dev question next to its passage, to check by hand

The API client, the cache and the checks are those of make_gold.py. Needs
GROQ_API_KEY. When a model runs out of tokens for the day the script saves
what it has and exits with status 2, and the next run carries on from cache/.
"""

import argparse
import json
import math
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from make_gold import (
    ASCII, CITATION, DUPLICATE_JACCARD, GENERATOR_MODEL, JUDGE_MODEL, MIN_QUOTE_WORDS,
    POINTS_AT_PASSAGE, SEED, TEST_SHARE, BadRequest, DailyLimit, Groq, Stop, content_words,
    copies_passage, find_quote, jaccard, location, parse_json, read_key, shuffled, squash,
    write_jsonl,
)

STYLES = ("cited", "keyword", "summary")

# How many questions of each style, and which question types of gold.jsonl
# their passages come from. Tables are left out: a keyword query or a summary
# cannot point at one cell. Definitions are left out of "summary", the term
# has to be in the question either way.
PLAN = {
    "cited": {"fact": 14, "exception": 4, "clause_selection": 7, "prescription": 7},
    "keyword": {"fact": 16, "definition": 6, "exception": 4, "clause_selection": 3,
                "prescription": 3},
    "summary": {"fact": 20, "exception": 6, "prescription": 6},
}
TARGET = sum(n for quotas in PLAN.values() for n in quotas.values())
OVERSAMPLE = 1.6            # passages set aside per question wanted, as in make_gold.py
MAX_TRIES = 5               # then give up on a question, however many passages are left

CITED_MAX_WORDS = 25
KEYWORD_WORDS = (2, 6)
SUMMARY_MAX_WORDS = 35
# A summary question may share at most this part of its content words with the
# passage. In gold.jsonl the median is 0.69. Low overlap is the point of the style.
SUMMARY_MAX_OVERLAP = 0.5

QUESTION_WORDS = frozenset("what when where which who whom whose why how is are do does did "
                           "can could may must should will would".split())
PARAGRAPH_LABEL = re.compile(r"\((?:[a-z]|\d{1,2}|[ivx]{2,4})\)")       # (b), (12), (iv)

SKIP = ('If the passage has nothing to ask about (only a cross-reference, a list of headings, '
        'a blank form to fill in), return {"skip": true, "reason": "..."}.')

# Careful: the cache is keyed on the prompt text, so any edit to the prompts
# below means every question is asked for again.
CITED_SYSTEM = f"""\
You write evaluation questions for a search system over the Federal Acquisition Regulation (FAR).
You get one passage, where it sits in the FAR, and a FAR number. Write the question of a \
contracting officer or a contractor who already knows that number and wants to know what it \
says about one thing.

Rules:
- The question must contain the number exactly as given, for example "FAR 15.404-4", \
"52.212-4" or "clause 52.212-4". Do not add a paragraph label such as (b), and do not mention \
any other FAR number.
- Besides the number, name the topic in a few words of your own. Do not copy a phrase from \
the passage.
- The passage alone must answer the question completely.
- Keep it short, the way people type: one sentence of at most 20 words.
- {SKIP}

Return JSON only: {{"question": "..."}} or {{"skip": true, "reason": "..."}}"""

KEYWORD_SYSTEM = f"""\
You write evaluation queries for a search system over the Federal Acquisition Regulation (FAR).
You get one passage and where it sits in the FAR. Write the keyword query that a contracting \
officer or a contractor would type into a search box to find this passage.

Rules:
- 2 to 6 words. Keywords only: not a question, not a sentence, no question mark, and no \
"what", "when", "how" or "which".
- Specific enough that this passage is what the searcher wants, and not one of many FAR \
passages on the same general topic. Put in what sets this passage apart: the party, the kind \
of contract, the situation or the amount.
- Use the words people in contracting would type, which need not be the words of the passage.
- Lower case, except for acronyms and names.
- Do not mention any FAR part, subpart, section, clause, provision or paragraph number.
- {SKIP}

Return JSON only: {{"query": "..."}} or {{"skip": true, "reason": "..."}}"""

SUMMARY_SYSTEM = f"""\
You explain the Federal Acquisition Regulation (FAR) in plain language.
You get one passage and where it sits in the FAR. Say what the passage establishes in one or \
two plain sentences, the way you would tell a colleague who is new to contracting.

Rules:
- Use everyday words in place of the wording of the passage wherever an everyday word exists.
- Keep the names of things that have no other name, such as "task order" or "small business".
- Keep what makes this rule different from others: who it applies to, when, and any amount \
or deadline.
- Do not mention any FAR part, subpart, section, clause, provision or paragraph number.
- {SKIP}

Return JSON only: {{"summary": "..."}} or {{"skip": true, "reason": "..."}}"""

# this one never sees the passage
FROM_SUMMARY_SYSTEM = """\
You write evaluation questions for a search system over the Federal Acquisition Regulation (FAR).
You get a plain-language note about one rule in the FAR and where the rule sits. You do not \
get the text of the rule. Write one question that a contracting officer or a contractor who \
does not know the rule would ask at work and that the rule answers.

Rules:
- The question must stand on its own: name the kind of contract, procedure, party or \
situation.
- Ask about what is specific to this rule, not something many FAR passages would answer.
- Do not put the answer into the question. Ask for the condition, the amount, the deadline or \
the duty, do not state it.
- Ask one thing, not two questions joined by "and".
- Do not mention any FAR part, subpart, section, clause, provision or paragraph number.
- Keep it short, the way people ask: one sentence of at most 30 words.

Return JSON only: {"question": "..."}"""

# one extra line per style and question type, goes into the user message
TASKS = {
    "cited": {
        "fact": "The number is {number}, the section the passage is in. Ask what it says "
                "about the one thing this passage covers.",
        "exception": "The number is {number}, the section the passage is in. The passage "
                     "contains an exception, exclusion or condition. Ask about that exception.",
        "clause_selection": 'The number is {number}, the {kind} titled "{title}". The passage '
                            "is its opening. Ask what {number} is for or what it requires. Do "
                            "not repeat the title.",
        "prescription": 'The number is {number}, the {kind} titled "{title}". The passage tells '
                        "contracting officers when to use it. Ask when, or in which "
                        "solicitations or contracts, {number} must or may be included. Refer "
                        "to it by its number only, not by its title.",
    },
    "keyword": {
        "fact": "The query is from someone looking for this rule.",
        "definition": 'The passage defines the term "{term}". The query is from someone '
                      "looking up what the term means.",
        "exception": "The passage contains an exception, exclusion or condition. The query is "
                     "from someone looking for that exception.",
        "clause_selection": 'The passage is the start of the {kind} titled "{title}". The query '
                            "is from someone looking for the {kind} that covers this, who does "
                            "not know its title.",
        "prescription": 'The passage tells contracting officers when to use the {kind} titled '
                        '"{title}". The query is from someone checking when that {kind} is '
                        "required.",
    },
    "summary": {
        "fact": "Ask about the requirement, condition, threshold, responsibility or procedure "
                "in the note.",
        "exception": "The note describes an exception, exclusion or condition. Ask about that "
                     "exception.",
        "prescription": "The note says when a contract clause or solicitation provision is "
                        "used. Ask in which solicitations or contracts it must or may be "
                        "included, and refer to it by what it does.",
    },
}

QUOTE = ('If the answer is yes, "quote" is one unbroken excerpt of 5 to 40 words that contains '
         'the answer, copied from the passage character for character.')

JUDGE_SYSTEM = f"""\
You check evaluation data for a search system over the Federal Acquisition Regulation (FAR).
You get a question and one passage. Decide whether the passage alone contains what is needed to \
answer the question correctly and completely. Say no if the passage answers it only in part or \
if the answer depends on text that is not in the passage. When the question asks what a clause \
or provision is for, the passage answers it if the passage is the opening of that clause or \
provision.
{QUOTE}

Return JSON only: {{"answerable": true or false, "quote": "...", "reason": "at most 12 words"}}"""

KEYWORD_JUDGE_SYSTEM = f"""\
You check evaluation data for a search system over the Federal Acquisition Regulation (FAR).
You get a keyword query and one passage. Decide whether this passage is what a person typing \
that query is looking for. The passage must be about exactly what the keywords name, and it \
must hold the rule, definition or clause itself, not only mention it. Say no if the query is so \
general that many other FAR passages fit it as well as this one.
{QUOTE}

Return JSON only: {{"answerable": true or false, "quote": "...", "reason": "at most 12 words"}}"""


def read_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def overlap(question, passage):
    """The part of a question's content words that also occur in the passage."""
    words = set(content_words(question))
    return len(words & set(content_words(passage))) / len(words) if words else 0.0


def load_units(gold, sections):
    """The passage of every gold question again, with what the prompts need to know about it."""
    by_number = {s["section_number"]: s for s in sections}
    units = []
    for item in gold:
        label = item["relevant"][0]
        section = by_number[label["section_number"]]
        wanted = set(label["block_ids"])
        blocks = [b for b in section["blocks"] if b["block_id"] in wanted]
        if len(blocks) != len(wanted):
            sys.exit(f"{item['id']}: its blocks are not in sections.jsonl. "
                     "Was the FAR parsed again after the gold set was made?")

        # what a "cited" question names: the section, or for the two clause
        # questions the clause, which for a prescription sits in another section
        number, clause = section["section_number"], None
        if item["question_type"] == "clause_selection":
            clause = section
        elif item["question_type"] == "prescription":
            number = item["id"].split("-", 1)[1]        # prescription-52.247-22
            clause = by_number[number]
        units.append({
            "source": item,
            "type": item["question_type"],
            "section": section,
            "text": "\n".join(b["text"] for b in blocks),
            "number": number,
            "kind": clause["kind"] if clause else "",
            "title": clause["clause_title"] if clause else "",
            "term": blocks[0]["term"] or "",
        })
    return units


def scale_plan(target):
    if target == TARGET:
        return PLAN
    return {style: {t: round(n * target / TARGET) for t, n in quotas.items()}
            for style, quotas in PLAN.items()}


def deal(units, plan, seed, oversample):
    """Hand the passages out to the styles. No passage goes to two of them.

    For every style, question type and split: how many questions are wanted,
    the passages set aside for them, and the passages nobody got, which are
    there for whoever comes up short. A fifth of each type comes from test
    passages, as in gold.jsonl.

    Setting passages aside first means that a style keeps its passages when
    the prompt of another style changes, and with them its cached answers.
    """
    pools = defaultdict(list)
    for unit in units:
        pools[unit["type"], unit["source"]["split"]].append(unit)
    for key in pools:
        pools[key] = shuffled(pools[key], seed, f"hard:{key[0]}:{key[1]}")

    work = {style: [] for style in plan}
    for style, quotas in plan.items():
        for qtype, n in quotas.items():
            n_test = round(n * TEST_SHARE)
            for split, wanted in (("dev", n - n_test), ("test", n_test)):
                tries = math.ceil(wanted * oversample)
                pool = pools[qtype, split]
                work[style].append((wanted, pool[:tries], pool))
                del pool[:tries]
    return work


class Builder:
    """Turns passages into hard questions and keeps the ones that pass, and the rest with a reason."""

    def __init__(self, groq, generator, judge):
        self.groq = groq
        self.generator, self.judge = generator, judge
        self.accepted = []
        self.rejected = []
        self.attempted = Counter()      # by style
        self.seen = []                  # content words of every accepted question

    def reject(self, style, unit, reason, question=None, detail=None):
        self.rejected.append({
            "id": f"{style}-{unit['source']['id']}",
            "style": style,
            "question_type": unit["type"],
            "reason": reason,
            "section_number": unit["section"]["section_number"],
            "question": question,
            "detail": detail,
        })

    def ask(self, model, system, user, max_tokens):
        """The JSON object of a reply. None if the API or the model made a mess of it."""
        try:
            reply = self.groq.ask(model, [{"role": "system", "content": system},
                                          {"role": "user", "content": user}], max_tokens)
        except BadRequest as e:
            return None, str(e)
        return parse_json(reply), squash(reply)[:200]

    def write(self, style, unit):
        """Have the question written. Returns it, and for "summary" the note it was written from."""
        task = TASKS[style][unit["type"]].format(**{k: unit[k] for k in
                                                   ("number", "kind", "title", "term")})
        where = f"Location: {location(unit['section'])}"
        passage = f"Passage:\n{unit['text']}"
        note = None
        if style == "summary":
            answer, raw = self.ask(self.generator, SUMMARY_SYSTEM, f"{where}\n\n{passage}", 700)
            if answer and answer.get("skip"):
                return self.reject(style, unit, "generator_skip",
                                   detail=str(answer.get("reason", ""))[:200])
            note = squash(str((answer or {}).get("summary") or ""))
            if not note:
                return self.reject(style, unit, "bad_response", detail=raw)
            answer, raw = self.ask(self.generator, FROM_SUMMARY_SYSTEM,
                                   f"{where}\nTask: {task}\n\nNote:\n{note}", 700)
        else:
            system = CITED_SYSTEM if style == "cited" else KEYWORD_SYSTEM
            answer, raw = self.ask(self.generator, system, f"{where}\nTask: {task}\n\n{passage}",
                                   700)

        if answer is None:
            return self.reject(style, unit, "bad_response", detail=raw)
        if answer.get("skip"):
            return self.reject(style, unit, "generator_skip",
                               detail=str(answer.get("reason", ""))[:200])
        key = "query" if style == "keyword" else "question"
        question = squash(str(answer.get(key) or "").translate(ASCII))
        if not question:
            return self.reject(style, unit, "bad_response", detail=raw)
        return question, note

    def wording_problem(self, style, unit, question):
        """The checks that cost no request. A (reason, detail) pair, or None if all is well."""
        words = len(question.split())
        if style == "cited":
            number = re.compile(r"(?<![\d.])" + re.escape(unit["number"]) + r"(?![\d-])")
            if not number.search(question):
                return "number_missing", unit["number"]
            m = CITATION.search(number.sub(" ", question)) or PARAGRAPH_LABEL.search(question)
            if m:
                return "cites_other", m.group(0)
            if words > CITED_MAX_WORDS:
                return "too_long", str(words)
        else:
            m = CITATION.search(question)
            if m:
                return "cites_number", m.group(0)
        if style == "keyword":
            low, high = KEYWORD_WORDS
            first = question.split()[0].lower()
            if not low <= words <= high or "?" in question or first in QUESTION_WORDS:
                return "not_keywords", None
        if style == "summary":
            if words > SUMMARY_MAX_WORDS:
                return "too_long", str(words)
            shared = overlap(question, unit["text"])
            if shared > SUMMARY_MAX_OVERLAP:
                return "too_close_to_unit", f"{shared:.2f}"

        m = POINTS_AT_PASSAGE.search(question)
        if m:
            return "points_at_passage", m.group(0)
        if copies_passage(question, unit["text"]):
            return "copies_unit", None
        mine = set(content_words(question))
        if jaccard(mine, set(content_words(unit["source"]["question"]))) > DUPLICATE_JACCARD:
            return "same_as_source", None
        for item, seen in zip(self.accepted, self.seen):
            if jaccard(mine, seen) > DUPLICATE_JACCARD:
                return "near_duplicate", item["id"]
        return None

    def make_item(self, style, unit):
        """A hard question for the passage, checked. None if it did not make it."""
        self.attempted[style] += 1
        written = self.write(style, unit)
        if written is None:
            return None
        question, note = written
        problem = self.wording_problem(style, unit, question)
        if problem:
            return self.reject(style, unit, problem[0], question, problem[1])

        section, source = unit["section"], unit["source"]
        heading = f"FAR {section['section_number']} {section['section_title']}"
        if style == "keyword":
            system, asked = KEYWORD_JUDGE_SYSTEM, f"Query: {question}"
        else:
            system, asked = JUDGE_SYSTEM, f"Question: {question}"
        verdict, raw = self.ask(self.judge, system,
                                f"{asked}\n\nPassage ({heading}):\n{unit['text']}", 500)
        verdict = verdict or {}
        if verdict.get("answerable") not in (True, "true", "yes"):
            return self.reject(style, unit, "judge_no", question,
                               str(verdict.get("reason") or raw)[:200])
        span = find_quote(unit["text"], squash(str(verdict.get("quote") or "")))
        if span is None or len(span.split()) < MIN_QUOTE_WORDS:
            return self.reject(style, unit, "quote_not_in_unit", question,
                               str(verdict.get("quote"))[:200])

        return {
            "id": f"{style}-{source['id']}",
            "question": question,
            "question_type": source["question_type"],
            "style": style,
            "split": source["split"],
            "source_id": source["id"],
            "relevant": source["relevant"],
            "answer_span": span,
            "cited": source["cited"],
            "fac_number": source["fac_number"],
            "effective_date": source["effective_date"],
            "_unit": unit,          # not written out
            "_note": note,
        }

    def fill(self, style, pools):
        """Per pool, try its passages until its share is full, then the spare ones."""
        quota = sum(wanted for wanted, _, _ in pools)
        got = tried = 0
        for wanted, candidates, spare in pools:
            pool_got = pool_tried = 0
            while pool_got < wanted and pool_tried < wanted * MAX_TRIES:
                if pool_tried < len(candidates):
                    unit = candidates[pool_tried]
                elif spare:
                    unit = spare.pop(0)
                else:
                    break
                pool_tried += 1
                item = self.make_item(style, unit)
                tried += 1
                if item:
                    self.accepted.append(item)
                    self.seen.append(set(content_words(item["question"])))
                    pool_got += 1
                    got += 1
                if tried % 10 == 0:
                    print(f"  {style}: {got}/{quota} accepted, {tried} tried", flush=True)
        print(f"{style}: {got}/{quota} accepted, {tried} tried", flush=True)


def write_review(path, items):
    lines = [
        "# Hard question set, review",
        "",
        f"All {len(items)} dev questions. For each one, check that the passage answers it. "
        "For a keyword query, check that this passage is what the query is after.",
        "",
    ]
    for style in STYLES:
        mine = [item for item in items if item["style"] == style]
        lines += [f"## {style} ({len(mine)})", ""]
        for n, item in enumerate(mine, 1):
            unit = item["_unit"]
            section = unit["section"]
            label = item["relevant"][0]
            where = section["section_number"]
            if label["paths"]:
                where += " " + ", ".join(label["paths"])
            lines += [
                f"### {n}. {item['question']}",
                "",
                f"- Type: {item['question_type']}",
                f"- Id: `{item['id']}`",
                f"- Relevant: {where} ({section['section_title'].rstrip('.')})",
                f"- Question in gold.jsonl: {unit['source']['question']}",
            ]
            if item["_note"]:
                lines.append(f"- Written from this note: {item['_note']}")
            lines += [
                f"- Answer span: {item['answer_span']}",
                "- Verdict: [ ] good  [ ] wrong passage  [ ] bad question",
                "",
            ]
            lines += ["> " + line if line else ">" for line in unit["text"].split("\n")]
            lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def build_report(args, plan, builder, groq, stopped):
    items, rejected = builder.accepted, builder.rejected
    by_style = defaultdict(list)
    for item in items:
        by_style[item["style"]].append(item)
    reasons = defaultdict(Counter)
    for r in rejected:
        reasons[r["style"]][r["reason"]] += 1

    def shared(group, question):
        values = [overlap(question(i), i["_unit"]["text"]) for i in group]
        return round(statistics.median(values), 3) if values else None

    styles = {}
    for style in plan:
        group = by_style[style]
        styles[style] = {
            "quota": sum(plan[style].values()),
            "attempted": builder.attempted[style],
            "accepted": len(group),
            "by_split": dict(Counter(i["split"] for i in group)),
            "by_type": {t: sum(1 for i in group if i["question_type"] == t)
                        for t in plan[style]},
            "median_words": statistics.median(len(i["question"].split()) for i in group)
                            if group else None,
            # how much of the question is in the passage, and the same for the
            # gold.jsonl questions on the same passages
            "median_overlap": shared(group, lambda i: i["question"]),
            "median_overlap_of_sources": shared(group, lambda i: i["_unit"]["source"]["question"]),
            "rejected": dict(reasons[style].most_common()),
        }
    return {
        "complete": stopped is None and all(s["accepted"] >= s["quota"] for s in styles.values()),
        "stopped": stopped,
        "seed": args.seed,
        "target": args.target,
        "oversample": args.oversample,
        "models": {"generator": builder.generator, "judge": builder.judge},
        "api": {"calls": groq.calls, "cache_hits": groq.cache_hits, "tokens": groq.tokens},
        "items": len(items),
        "by_split": dict(Counter(i["split"] for i in items)),
        "styles": styles,
        "rejected": len(rejected),
    }


def parse_args():
    ap = argparse.ArgumentParser(description="Add harder questions to the gold set.")
    ap.add_argument("--sections", type=Path, default=Path("data/parsed/sections.jsonl"))
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"),
                    help="the questions of make_gold.py, their passages are used again")
    ap.add_argument("--output", type=Path, default=Path("data/gold"), help="output folder")
    ap.add_argument("--target", type=int, default=TARGET, help="number of questions")
    ap.add_argument("--oversample", type=float, default=OVERSAMPLE,
                    help="passages to set aside per question wanted")
    ap.add_argument("--seed", type=int, default=SEED)
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.gold, args.sections):
        if not path.is_file():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 2

    units = load_units(read_jsonl(args.gold), read_jsonl(args.sections))
    plan = scale_plan(args.target)
    work = deal(units, plan, args.seed, args.oversample)

    groq = Groq(read_key(), args.output / "cache")
    builder = Builder(groq, os.environ.get("GROQ_MODEL", GENERATOR_MODEL),
                      os.environ.get("GROQ_JUDGE_MODEL", JUDGE_MODEL))
    stopped = None
    advice = "Run the same command again to continue from where it stopped."
    try:
        for style in plan:
            builder.fill(style, work[style])
    except DailyLimit as e:
        stopped = f"daily limit reached, {e}"
        advice = ("Put the key of another Groq account in .env (GROQ_API_KEY), or wait a day, "
                  "and run the same command again. It continues from where it stopped.")
    except Stop as e:
        stopped = str(e)
    except KeyboardInterrupt:
        stopped = "interrupted"
    if stopped:
        print(f"stopped early: {stopped}", flush=True)

    # written in any case, also when stopped. The next run redoes them from the cache.
    items = builder.accepted
    write_jsonl(args.output / "hard.jsonl",
                [{k: v for k, v in item.items() if not k.startswith("_")} for item in items])
    write_jsonl(args.output / "hard_rejected.jsonl", builder.rejected)
    # test stays unseen, as in make_gold.py
    write_review(args.output / "hard_review.md", [i for i in items if i["split"] == "dev"])
    report = build_report(args, plan, builder, groq, stopped)
    (args.output / "hard_report.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")

    splits = report["by_split"]
    print(f"{len(items)} questions ({splits.get('dev', 0)} dev, {splits.get('test', 0)} test), "
          f"{len(builder.rejected)} rejected, {groq.calls} API calls, "
          f"{groq.cache_hits} from cache -> {args.output}")
    for style, s in report["styles"].items():
        print(f"  {style:<8} {s['accepted']:>3} of {s['quota']}, median {s['median_words']} words, "
              f"{s['median_overlap']} of them in the passage "
              f"(gold.jsonl on the same passages: {s['median_overlap_of_sources']})")
    if stopped:
        print("The set is incomplete. " + advice)
        return 2
    if not report["complete"]:
        print("Some quotas were not filled, see hard_report.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
