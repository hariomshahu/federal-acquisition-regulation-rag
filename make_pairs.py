#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
# The dependencies are those of make_traps.py, which this imports from.
"""
Questions that need two passages of the FAR, to see whether an answer model puts them together.

    uv run make_pairs.py --probe      one request to the writer and the checker, and stop
    uv run make_pairs.py

Every question in gold.jsonl and hard.jsonl is answered by one passage. The
FAR is not written that way. A clause sits in part 52 and the paragraph that
says when to use it somewhere else, a rule sends the reader on to another
section, a term is defined in one place and used in a hundred. These are 75
questions over two passages that are linked in one of these three ways:

    clause_pair   the opening of a clause, and the paragraph that prescribes it.
                  The question describes the clause by what it does and asks
                  when it has to be included
    reference     a paragraph that points to another section, and the paragraph
                  it points to
    definition    the definition of a term, and a rule in another section that
                  uses the term. The question describes a case without the term

A model writes the question from the two passages. Then a second model is
asked three times: does the second passage alone answer it, does the first
alone, do the two together. Only no, no, yes is kept. On the last of the
three it has to quote each passage, and both quotes have to be in there.

Most pairs fail that, nearly always because one passage is enough. So the
passages of the questions in gold.jsonl, which are tried first, do not fill
the quotas, and the rest comes from the other paragraphs, definitions and
clauses of the FAR that are linked in the same way. A pair on a gold passage
goes into the split of its gold question, of the others every fifth goes to
test. No pair holds a block that a question of the other split is labeled
with.

Reads data/gold/gold.jsonl, data/gold/hard.jsonl and data/parsed/sections.jsonl,
writes into data/gold/:

    pairs.jsonl            the questions. "relevant" has two labels, "first" and
                           "second", each with a quote, and both are needed
    pairs_rejected.jsonl   candidates that were thrown out, and why
    pairs_report.json      counts by kind and split, rejection reasons, what the models cost
    pairs_review.md        every dev question with its two passages, to check by hand

Needs AI_GATEWAY_API_KEY. The replies are kept in data/gold/cache/gateway/,
so a second run calls nothing.
"""

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from answer_far import Chat
from make_gold import (ASCII, CITATION, DUPLICATE_JACCARD, MIN_QUOTE_WORDS, POINTS_AT_PASSAGE,
                       SEED, TEST_SHARE, basic_blocks, clause_pairs, content_words, copies_passage,
                       dedupe, definition_units, find_quote, jaccard, location, paragraph_units,
                       shuffled, squash, usable, write_jsonl)
from make_traps import (CHECK_TOKENS, CHECKER, WRITER, WRITER_TOKENS, Asker, in_parallel, probe,
                        quoted)
from search_dense import Stop, Unreachable, read_jsonl, read_key

KINDS = ("clause_pair", "reference", "definition")
PER_KIND = 25
TARGET = PER_KIND * len(KINDS)

OVERSAMPLE = 3              # pairs tried per question wanted. About one in four passes.
MAX_TRIES = 10              # then give up on a quota, however many pairs are left
MAX_WORDS = 40
INTRO_WORDS = 15            # "As prescribed in 36.506, insert the following clause:" and little more
TITLE_OVERLAP = 0.5         # share of a clause title's words that a question may use
TARGET_WORDS = (25, 250)    # what a reference points to: a paragraph, or a whole section if it is short
RULES_PER_TERM = 2          # rule paragraphs tried for one definition

# 15.404-1(b)(2): a section number, and the paragraph if one is named
REFERENCE = re.compile(r"(?<![\d.$])(\d{1,2}\.\d{3,4}(?:-\d+)?)((?:\([a-z0-9]{1,4}\))*)")

# Careful: the cache is keyed on the prompt text, so any edit to the prompts
# below means every question is asked for again.
WRITER_SYSTEM = """\
You write evaluation questions for a question answering system over the Federal Acquisition \
Regulation (FAR). These questions need two passages: neither passage answers the question \
alone, the two together do.

You get two passages, where each sits in the FAR, and how they hang together. Write one \
question that a contracting officer or a contractor would ask at work.

Rules:
- A reader with only the first passage must not be able to answer it, and neither must a \
reader with only the second. With both, the answer must be complete.
- The question must stand on its own. Name the kind of contract, procedure, party or \
situation. Never write "this section", "the passage" or "the clause above".
- Do not mention any FAR part, subpart, section, clause, provision or paragraph number.
- Use your own words. Do not copy a sentence or a long phrase from a passage.
- One question in one sentence of at most 35 words. Not two questions joined by "and".
- If the two passages give no such question, return {"skip": true, "reason": "..."}.

Return JSON only: {"question": "..."} or {"skip": true, "reason": "..."}"""

# how the two passages hang together, goes into the user message
TASKS = {
    "clause_pair": 'The first passage is the start of the {kind} titled "{title}". The second '
                   "passage tells contracting officers when to use that {kind}. Describe the "
                   "{kind} by what it requires or provides, in words that are not in its title, "
                   "so that a reader needs the first passage to know which {kind} is meant. Ask "
                   "in which solicitations or contracts it has to be included. Do not give its "
                   "title.",
    "reference": "The first passage states a rule and sends the reader to {cited} for a part "
                 "of it. The second passage is what it points to. Ask about the case of the "
                 "first passage, and ask for the thing that only the second passage says. A "
                 "reader of the second passage alone must not be able to tell that it holds "
                 "for that case.",
    "definition": 'The first passage defines the term "{term}". The second passage is a rule '
                  "that uses the term. Describe a concrete case in words of your own, without "
                  "the term, so that a reader needs the definition to know that the rule is "
                  "about this case. Ask what the rule requires or allows in that case.",
}

TOGETHER_SYSTEM = """\
You check evaluation data for a question answering system over the Federal Acquisition \
Regulation (FAR). You get a question and two passages of the FAR, A and B. Decide whether the \
two passages together contain what is needed to answer the question correctly and completely. \
Say no if they answer it only in part, or if the answer depends on text that is in neither.

If the answer is yes, "quote_a" is one unbroken excerpt of 5 to 40 words of passage A that \
the answer needs, copied character for character, and "quote_b" is the same for passage B. \
Never shorten a quote with "...".

Return one JSON object and nothing else, with these four keys:
"answerable": true or false
"quote_a": the excerpt of passage A, "" if the answer is no
"quote_b": the excerpt of passage B, "" if the answer is no
"reason": at most 20 words"""
TOGETHER_ASK = ('Do the two passages together answer the question? Return one JSON object with '
                'the keys "answerable", "quote_a", "quote_b" and "reason".')

ALONE_SYSTEM = """\
You check evaluation data for a question answering system over the Federal Acquisition \
Regulation (FAR). The question you get is meant to need two passages of the FAR. You get one \
of the two. Decide whether a reader who has this passage and nothing else can answer the \
question correctly and completely.

Say no if
- the passage gives only a part of what the question asks for,
- the passage sends the reader to another section or clause for what is asked,
- the passage states a rule, but the reader cannot tell from it that the rule holds for the \
case the question names, or would have to look up a term to know whether the case falls \
under it,
- the passage is the text of a clause or the definition of a term, and the question asks for \
a rule about it that the passage does not state.
Say yes if the passage holds the whole answer, so that a second passage would add nothing \
the question asks for. A title or a term in the passage that plainly names what the question \
describes is enough to tell that the passage is about it.

Return one JSON object and nothing else, with these two keys:
"answerable": true or false
"reason": at most 20 words"""
ALONE_ASK = ('Does this passage alone answer the question? Return one JSON object with the '
             'keys "answerable" and "reason".')


def where(passage):
    """52.247-22, or 47.207-7 (d) if the passage is not the whole section."""
    paths = dedupe(b["path"] for b in passage["blocks"] if b["path"])
    return passage["section"]["section_number"] + (" " + ", ".join(paths) if paths else "")


def block_ids(passage):
    return tuple(b["block_id"] for b in passage["blocks"])


def labeled_blocks(paths):
    """split -> the blocks that a question of that split is labeled with, in any of these files."""
    blocks = defaultdict(set)
    for path in paths:
        for item in read_jsonl(path):
            for label in item["relevant"]:
                blocks[item["split"]].update(label["block_ids"])
    return blocks


def candidate(kind, first, second, link, **extra):
    return {"id": "pair-" + first["id"].replace("clause_selection", "clause"), "kind": kind,
            "first": first, "second": second, "link": link, **extra}


def clause_candidates(sections):
    """The opening of a clause and the paragraph that prescribes it, as make_gold.py pairs them.

    Not the clauses whose first line says when they are used ("As prescribed
    in 47.207-7(d), insert the following clause in solicitations and contracts
    for the transportation of freight ..."). Their opening answers the
    question alone.
    """
    found = []
    for opening, prescription in clause_pairs(sections):
        if opening["blocks"][0]["word_count"] > INTRO_WORDS:
            continue
        clause = opening["section"]
        found.append(candidate(
            "clause_pair", opening, prescription,
            f"the {clause['kind']} at {clause['section_number']}, {clause['clause_title']}",
            task=TASKS["clause_pair"].format(kind=clause["kind"], title=clause["clause_title"]),
            name=clause["clause_title"]))
    return found


def referred_to(unit, by_number):
    """What a passage points to: the reference as written, and the paragraph or section behind it.

    The first reference that leads somewhere usable. Not into the passage's
    own section, and not to a clause, which clause_pair is for. None if there
    is no such reference.
    """
    low, high = TARGET_WORDS
    for block in unit["blocks"]:
        for m in REFERENCE.finditer(block["text"]):
            number, path = m.groups()
            section = by_number.get(number)
            if (section is None or section is unit["section"] or section["kind"] != "section"
                    or not usable(section)):
                continue
            blocks = [b for b in basic_blocks(section)
                      if b["type"] not in ("heading", "clause_heading", "end_marker")]
            if path:
                # (b) and what is nested under it
                blocks = [b for b in blocks if b["path"]
                          and (b["path"] == path or b["path"].startswith(path + "("))]
            if not blocks or any(b["type"] != "paragraph" for b in blocks):
                continue
            if low <= sum(b["word_count"] for b in blocks) <= high:
                return number + path, {"section": section, "blocks": blocks,
                                       "text": "\n".join(b["text"] for b in blocks),
                                       "paths": dedupe(b["path"] for b in blocks if b["path"])}
    return None


def reference_candidates(sections):
    """A paragraph that points to another section, and what it points to."""
    by_number = {s["section_number"]: s for s in sections}
    found = []
    for unit in paragraph_units(sections):
        target = referred_to(unit, by_number)
        if target:
            cited, second = target
            found.append(candidate("reference", unit, second,
                                   f"the first passage points to {cited}",
                                   task=TASKS["reference"].format(cited=cited)))
    return found


def definition_candidates(sections, seed):
    """The definition of a term, and a rule paragraph in another section that uses the term.

    Up to RULES_PER_TERM paragraphs per term, the ones that use it most. The
    second is only tried if the first gives no question. No paragraph is used
    for two terms.
    """
    rules = shuffled(paragraph_units(sections), seed, "pairs:rules")
    lowered = {rule["id"]: rule["text"].lower() for rule in rules}
    taken = set()
    found = []
    for unit in definition_units(sections):
        # "Multiple Award Schedule (MAS)" is written without the brackets elsewhere
        term = squash(re.sub(r"\([^)]*\)", " ", unit["term"]))
        if not content_words(term):
            continue
        uses_term = re.compile(r"(?<!\w)" + re.escape(term) + r"(?:e?s)?(?!\w)", re.I)
        uses = []
        for rule in rules:
            if rule["section"] is unit["section"] or rule["id"] in taken:
                continue
            if term.lower() not in lowered[rule["id"]]:     # the regex on 4,000 paragraphs is slow
                continue
            times = len(uses_term.findall(rule["text"]))
            if times:
                uses.append((times, rule))
        uses.sort(key=lambda use: -use[0])          # stable, so ties stay in shuffled order
        for nth, (_, rule) in enumerate(uses[:RULES_PER_TERM]):
            taken.add(rule["id"])
            found.append(candidate("definition", unit, rule,
                                   f'the second passage uses the term "{unit["term"]}"',
                                   task=TASKS["definition"].format(term=unit["term"]),
                                   name=term, nth=nth))
    return found


def sort_out(candidates, gold, labeled, seed):
    """Give every pair its split, and put them in the order they are tried in.

    A pair whose first passage is the passage of a question in gold.jsonl
    goes where that question is, and is tried before the others. The rest of
    the FAR is only there to fill a quota that the gold passages do not fill.
    Of those pairs every fifth goes to test. No pair may hold a block that a
    question of the other split is labeled with. Returns (kind, split) -> pairs.
    """
    by_blocks = {tuple(item["relevant"][0]["block_ids"]): item for item in gold}
    pools = defaultdict(list)
    for kind in KINDS:
        rest = []
        for c in shuffled([c for c in candidates if c["kind"] == kind], seed, f"pairs:{kind}"):
            used = set(block_ids(c["first"]) + block_ids(c["second"]))
            source = by_blocks.get(block_ids(c["first"]))
            if kind == "clause_pair":
                # gold.jsonl has a question for each half. "When is it used?" is the nearer one.
                source = by_blocks.get(block_ids(c["second"])) or source
            c["source"] = source
            if source:
                other = "test" if source["split"] == "dev" else "dev"
                if not used & labeled[other]:
                    c["split"] = source["split"]
                    pools[kind, c["split"]].append(c)
            elif not used & (labeled["dev"] | labeled["test"]):
                rest.append(c)
        for i, c in enumerate(rest):
            c["split"] = "test" if i % 5 == 4 else "dev"
            pools[kind, c["split"]].append(c)
    for pool in pools.values():
        # stable: gold passages stay in front, and every term's first rule comes before a second
        pool.sort(key=lambda c: c.get("nth", 0))
    return pools


class Builder:
    """Gets a question written for a pair of passages and checked. Keeps what passes."""

    def __init__(self, asker):
        self.asker = asker
        self.accepted = []
        self.rejected = []
        self.attempted = Counter()      # by kind
        self.seen = []                  # content words of every accepted question
        self.done = set()               # ids of the accepted pairs
        self.used = set()               # blocks of their passages

    def reject(self, candidate, reason, detail=None):
        self.rejected.append({
            "id": candidate["id"],
            "kind": candidate["kind"],
            "split": candidate["split"],            # leave the test ones unread
            "reason": reason,
            "question": candidate.get("question"),
            "first": where(candidate["first"]),
            "second": where(candidate["second"]),
            "detail": detail,
        })

    def wording_problem(self, candidate):
        """The checks that cost no request. A (reason, detail) pair, or None if all is well."""
        question = candidate["question"]
        if not question:
            return "bad_response", None
        m = CITATION.search(question)
        if m:
            return "cites_number", m.group(0)
        m = POINTS_AT_PASSAGE.search(question)
        if m:
            return "points_at_passage", m.group(0)
        if len(question.split()) > MAX_WORDS:
            return "too_long", str(len(question.split()))
        for role in ("first", "second"):
            if copies_passage(question, candidate[role]["text"]):
                return "copied", role

        # the term or the clause title, which the question is to describe and not to give
        name = content_words(candidate.get("name", ""))
        said = content_words(question)
        if name and f" {' '.join(name)} " in f" {' '.join(said)} ":
            return "gives_name", candidate["name"]
        if candidate["kind"] == "clause_pair":
            # the prescription has the title in it. A question made of the title's words
            # is answered by the prescription alone.
            share = len(set(name) & set(said)) / len(set(name))
            if share > TITLE_OVERLAP:
                return "gives_name", f"{share:.0%} of the words of: {candidate['name']}"
        return None

    def write(self, candidates):
        """A question for each of these pairs. Those that pass the checks in code."""
        jobs = []
        for candidate in candidates:
            first, second = candidate["first"], candidate["second"]
            jobs.append((WRITER, WRITER_SYSTEM,
                         f"How they hang together: {candidate['task']}\n\n"
                         f"First passage, {location(first['section'])}:\n{first['text']}\n\n"
                         f"Second passage, {location(second['section'])}:\n{second['text']}",
                         WRITER_TOKENS))
        written = []
        for candidate, (answer, raw) in zip(candidates, in_parallel(self.asker.ask, jobs)):
            if answer is None:
                self.reject(candidate, "bad_response", raw)
            elif answer.get("skip"):
                self.reject(candidate, "writer_skip", str(answer.get("reason", ""))[:200])
            else:
                candidate["question"] = squash(str(answer.get("question") or "").translate(ASCII))
                problem = self.wording_problem(candidate)
                if problem:
                    self.reject(candidate, *problem)
                else:
                    written.append(candidate)
        return written

    def verdict(self, system, user):
        """The checker's reply to one of the three questions. None if it is not what was asked for."""
        reply, raw = self.asker.ask(CHECKER, system, user, CHECK_TOKENS)
        if not reply or not isinstance(reply.get("answerable"), bool):
            # not the object that was asked for. Once more, and that reply is the one kept.
            reply, raw = self.asker.ask(CHECKER, system, user, CHECK_TOKENS, replace=True)
        if not reply or not isinstance(reply.get("answerable"), bool):
            return None, raw
        return reply, raw

    def read(self, candidate):
        """Put the three questions to the checker. Why the pair fails as (reason, detail), or None.

        The second passage alone first: most pairs fail there, and the other
        two questions need not be asked of them.
        """
        question = candidate["question"]
        first, second = candidate["first"], candidate["second"]
        a = f"(FAR {first['section']['section_number']}):\n{first['text']}"
        b = f"(FAR {second['section']['section_number']}):\n{second['text']}"

        for role, text in (("second", b), ("first", a)):
            alone, raw = self.verdict(ALONE_SYSTEM,
                                      f"Question: {question}\n\nPassage {text}\n\n{ALONE_ASK}")
            if alone is None:
                return "bad_response", raw
            if alone["answerable"]:
                return f"{role}_is_enough", str(alone.get("reason") or "")[:200]

        both, raw = self.verdict(TOGETHER_SYSTEM, f"Question: {question}\n\nPassage A {a}\n\n"
                                                  f"Passage B {b}\n\n{TOGETHER_ASK}")
        if both is None:
            return "bad_response", raw
        if not both["answerable"]:
            return "not_answered", str(both.get("reason") or "")[:200]
        for role, passage, key in (("first", first, "quote_a"), ("second", second, "quote_b")):
            quote = find_quote(passage["text"], str(both.get(key) or ""))
            if quote is None or len(quote.split()) < MIN_QUOTE_WORDS:
                return "quote_not_found", f"{role}: {str(both.get(key) or '')[:150]}"
            candidate[f"quote_{role}"] = quote
        candidate["_reason"] = squash(str(both.get("reason") or ""))[:200]
        return None

    def accept(self, candidate):
        blocks = set(block_ids(candidate["first"]) + block_ids(candidate["second"]))
        if blocks & self.used:
            # two passages point to the same paragraph. One question about it is enough,
            # and with two the one in dev could give away the one in test.
            self.reject(candidate, "passage_used")
            return False
        words = set(content_words(candidate["question"]))
        for item, seen in zip(self.accepted, self.seen):
            if jaccard(words, seen) > DUPLICATE_JACCARD:
                self.reject(candidate, "near_duplicate", item["id"])
                return False
        self.accepted.append(candidate)
        self.seen.append(words)
        self.done.add(candidate["id"])
        self.used |= blocks
        return True

    def fill(self, wanted, pool):
        """Take pairs off the pool, a batch at a time, until `wanted` questions have passed.

        A whole batch is written and checked at once, so now and then one
        passes that is not needed any more.
        """
        got, tried = [], 0
        while len(got) < wanted and pool and tried < wanted * MAX_TRIES:
            batch = []
            while pool and len(batch) < math.ceil((wanted - len(got)) * OVERSAMPLE):
                candidate = pool.pop(0)
                # not the second rule of a definition that the first one already worked for
                if candidate["id"] not in self.done:
                    batch.append(candidate)
            tried += len(batch)
            written = self.write(batch)
            problems = in_parallel(self.read, [(candidate,) for candidate in written])
            for candidate, problem in zip(written, problems):
                self.attempted[candidate["kind"]] += 1
                if problem:
                    self.reject(candidate, *problem)
                elif len(got) >= wanted:
                    self.reject(candidate, "not_needed")
                elif self.accept(candidate):
                    got.append(candidate)
        return got


def label(passage, role, quote):
    """One of the two entries of "relevant"."""
    section = passage["section"]
    return {"section_number": section["section_number"], "section_id": section["section_id"],
            # for "which clause?" gold.jsonl has null here, a hit anywhere in the clause. Here
            # it has to be the opening, which is what the question was written from.
            "paths": passage["paths"] or [],
            "block_ids": list(block_ids(passage)),
            "role": role, "quote": quote}


def as_item(candidate):
    section = candidate["first"]["section"]
    source = candidate["source"]
    return {"id": candidate["id"], "question": candidate["question"], "kind": candidate["kind"],
            "split": candidate["split"],
            # the question of gold.jsonl with the same passage, if there is one
            "source_id": source["id"] if source else None,
            "link": candidate["link"],
            "relevant": [label(candidate["first"], "first", candidate["quote_first"]),
                         label(candidate["second"], "second", candidate["quote_second"])],
            "fac_number": section["fac_number"], "effective_date": section["effective_date"]}


def write_review(path, candidates):
    lines = [
        "# Two-section questions, review",
        "",
        f"All {len(candidates)} dev questions. Each one should need both passages. Check that "
        "the two together answer it, and that neither does alone.",
        "",
    ]
    for kind in KINDS:
        mine = [c for c in candidates if c["kind"] == kind]
        lines += [f"## {kind} ({len(mine)})", ""]
        for n, candidate in enumerate(mine, 1):
            lines += [f"### {n}. {candidate['question']}", "",
                      f"- Id: `{candidate['id']}`",
                      f"- Link: {candidate['link']}"]
            if candidate["source"]:
                lines.append(f"- Question in gold.jsonl: {candidate['source']['question']}")
            lines += [f"- Quote of the first: {candidate['quote_first']}",
                      f"- Quote of the second: {candidate['quote_second']}",
                      f"- Checker: {candidate['_reason']}",
                      "- Verdict: [ ] good  [ ] one passage is enough  [ ] bad question", ""]
            for name in ("first", "second"):
                passage = candidate[name]
                title = passage["section"]["section_title"].rstrip(".")
                lines += [f"{name.capitalize()} passage, FAR {where(passage)} ({title}):", ""]
                lines += quoted(passage["text"]) + [""]
    path.write_text("\n".join(lines), encoding="utf-8")


def build_report(args, quota, available, builder, stopped):
    items, rejected = builder.accepted, builder.rejected
    reasons = defaultdict(Counter)
    for r in rejected:
        reasons[r["kind"]][r["reason"]] += 1
    kinds = {}
    for kind in KINDS:
        mine = [c for c in items if c["kind"] == kind]
        kinds[kind] = {
            "quota": quota,
            "pairs_available": available[kind],
            "checked": builder.attempted[kind],
            "accepted": len(mine),
            "by_split": dict(Counter(c["split"] for c in mine)),
            "from_gold_passages": sum(1 for c in mine if c["source"]),
            "rejected": dict(reasons[kind].most_common()),
        }
    return {
        "complete": stopped is None and all(k["accepted"] >= k["quota"] for k in kinds.values()),
        "stopped": stopped,
        "seed": args.seed,
        "target": args.target,
        "models": {"writer": WRITER["id"], "checker": CHECKER["id"]},
        "api": builder.asker.report(),
        "items": len(items),
        "by_split": dict(Counter(c["split"] for c in items)),
        "kinds": kinds,
        "rejected": len(rejected),
    }


def parse_args():
    ap = argparse.ArgumentParser(description="Make questions that need two passages of the FAR.")
    ap.add_argument("--sections", type=Path, default=Path("data/parsed/sections.jsonl"))
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"),
                    help="the questions of make_gold.py, their passages are tried first")
    ap.add_argument("--hard", type=Path, default=Path("data/gold/hard.jsonl"),
                    help="the questions of make_hard.py, only for the blocks they are labeled with")
    ap.add_argument("--output", type=Path, default=Path("data/gold"), help="output folder")
    ap.add_argument("--target", type=int, default=TARGET, help="number of questions")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--probe", action="store_true",
                    help="one request to the writer and the checker and stop")
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.gold, args.hard, args.sections):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    chat = Chat(read_key(), args.output / "cache" / "gateway")
    if args.probe:
        return probe(chat)

    sections = read_jsonl(args.sections)
    candidates = (clause_candidates(sections) + reference_candidates(sections)
                  + definition_candidates(sections, args.seed))
    pools = sort_out(candidates, read_jsonl(args.gold), labeled_blocks([args.gold, args.hard]),
                     args.seed)
    available = {kind: {split: {"pairs": len({c["id"] for c in pools[kind, split]}),
                                "of_gold_passages": len({c["id"] for c in pools[kind, split]
                                                         if c["source"]})}
                        for split in ("dev", "test")} for kind in KINDS}

    quota = round(args.target / len(KINDS))
    n_test = round(quota * TEST_SHARE)
    builder = Builder(Asker(chat))
    stopped = None
    try:
        for kind in KINDS:
            for split, wanted in (("dev", quota - n_test), ("test", n_test)):
                got = builder.fill(wanted, pools[kind, split])
                print(f"  {kind}, {split}: {len(got)} of {wanted}", flush=True)
    except (Stop, Unreachable) as problem:
        stopped = str(problem)
    except KeyboardInterrupt:
        stopped = "interrupted"
    if stopped:
        print(f"stopped early: {stopped}", flush=True)

    # written in any case, also when stopped. The next run redoes them from the cache.
    items = builder.accepted
    write_jsonl(args.output / "pairs.jsonl", [as_item(c) for c in items])
    write_jsonl(args.output / "pairs_rejected.jsonl", builder.rejected)
    # test stays unseen, as in make_gold.py
    write_review(args.output / "pairs_review.md", [c for c in items if c["split"] == "dev"])
    report = build_report(args, quota, available, builder, stopped)
    (args.output / "pairs_report.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")

    splits = report["by_split"]
    print(f"{len(items)} questions ({splits.get('dev', 0)} dev, {splits.get('test', 0)} test), "
          f"{len(builder.rejected)} rejected -> {args.output}")
    for model, used in report["api"].items():
        print(f"  {model}: {used['calls']} requests, {used['from_cache']} from the cache, "
              f"${used['cost']:.2f}")
    if stopped:
        print("The set is incomplete. Run the same command again to go on from where it stopped.")
        return 2
    if not report["complete"]:
        print("Some quotas were not filled, see pairs_report.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
