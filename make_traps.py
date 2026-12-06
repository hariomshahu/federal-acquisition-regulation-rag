#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
# The dependencies are those of answer_far.py and search_qdrant.py, which this imports from.
"""
Questions the FAR does not answer, to see whether an answer model says so.

    uv run make_traps.py --probe      one request to the writer and the checker, and stop
    uv run make_traps.py

Every question in gold.jsonl and hard.jsonl has its answer in the FAR. So
nothing there tests the one sentence a model is told to give when the
excerpts hold no answer. These are 75 questions that should get it, of three
kinds:

    altered     a question of gold.jsonl with one thing changed, the party, the kind
                of contract or the situation, so that its passage no longer covers it
    outside     a question whose answer is in another source: an agency supplement,
                SBA's size standards, a wage determination, state law
    reserved    a question about a section number that the FAR holds in reserve

A model writes the first two kinds, the third comes from a template. The
writer is not the model that wrote gold.jsonl, and not one of the models
that answer or judge in answer_far.py.

An altered question is first read next to the passage it was made from. It
is dropped if the passage still covers it, or if the change left a question
that does not hang together.

Nobody can read 930,000 words to be sure that a question has no answer in
them. What is checked is narrower, and it is what counts for the test. The
question goes through retrieve() of search_qdrant.py, and a second model
reads the first 20 chunks, more than an answer model gets to see. It has to
find that none of them answers the question, not even in part. A candidate
with an answer in there is dropped.

Reads data/gold/gold.jsonl and data/parsed/sections.jsonl, writes into data/gold/:

    traps.jsonl            the questions. "relevant" is empty and "answerable" is false
    traps_rejected.jsonl   candidates that were thrown out, and why
    traps_report.json      counts by kind and split, rejection reasons, what the models cost
    traps_review.md        every dev question with what the search found, to check by hand

An altered question goes into the split of the question it was made from. Of
the other two kinds every fifth goes to test.

Needs Qdrant running with the collection of index_qdrant.py, and
AI_GATEWAY_API_KEY. The replies are kept in data/gold/cache/gateway/ and the
question vectors in data/embeddings/, so a second run calls nothing.
"""

import argparse
import json
import math
import sys
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from answer_far import JUDGES, Chat, context
from fuse_runs import FAR_NUMBER
from index_qdrant import collection_name, connect, point_id
from make_gold import (ASCII, CITATION, DUPLICATE_JACCARD, POINTS_AT_PASSAGE, SEED, TEST_SHARE,
                       content_words, jaccard, location, parse_json, shuffled, squash, write_jsonl)
from search_dense import MODELS as EMBEDDERS
from search_dense import Gateway, Stop, Store, Unreachable, embed, read_jsonl, read_key
from search_qdrant import retrieve

# Writes the questions. Not gpt-oss-120b, which wrote gold.jsonl and hard.jsonl, and
# none of the models of answer_far.py. It writes without thinking: at "low" it thinks
# until the token ceiling is used up and returns nothing, see --probe.
#
# mistral/mistral-large-4 was the first choice. The gateway does not let it run without
# thinking, and on these prompts it spent 8,000 tokens thinking on five requests of nine
# and gave no reply.
WRITER = {"id": "nvidia/nemotron-3-ultra-550b-a55b", "provider": "baseten", "effort": "none",
          "price": (0.60, 2.40)}
WRITER_EFFORTS = ("none", "low")
# Reads what the search found, with the settings it judges answers with.
CHECKER = JUDGES["qwen"]

KINDS = ("altered", "outside", "reserved")
# Altered questions, by the question type of the gold question they are made from.
# No clause questions: a changed clause title names a clause that does not exist,
# and a question on a false premise wants a correction, not a refusal. No tables.
# No definitions: the term next to a defined one is mostly defined too, or nobody uses it.
ALTERED = {"fact": 36, "exception": 9}
OUTSIDE = 20
RESERVED = 10
TARGET = sum(ALTERED.values()) + OUTSIDE + RESERVED
OVERSAMPLE = 1.6            # candidates tried per question wanted, as in make_gold.py
MAX_TRIES = 5               # then give up on a quota, however many candidates are left

CHECK_CHUNKS = 20           # chunks the checker reads. An answer model gets about 8.
CHECK_TOKENS = 1500
WRITER_TOKENS = 1000        # ceiling for a reply of the writer
MAX_WORDS = 35
PER_SOURCE = 4              # "outside" questions asked for per source
WORKERS = 6                 # requests in flight

# Where the answer to an "outside" question is: a short name for the files, and the
# line the writer gets.
SOURCES = {
    "dfars": ("DFARS",
              "the Defense FAR Supplement (DFARS): a rule that binds Department of Defense "
              "contracts only and is set there, not in the FAR"),
    "agency": ("an agency supplement",
               "the acquisition regulation of one civilian agency (GSAM, VAAR, NASA FAR "
               "Supplement, DEAR, HHSAR): a rule that this agency adds for its own contracts"),
    "sba": ("SBA regulations",
            "the regulations of the Small Business Administration in 13 CFR: the size standard "
            "of a named industry in dollars or employees, how affiliation is determined, how a "
            "firm applies to a program"),
    "labor": ("Department of Labor",
              "the wage determinations and regulations of the Department of Labor: the "
              "prevailing wage or fringe benefit rate for a named occupation and place, how a "
              "wage determination is appealed"),
    "travel": ("travel rules",
               "the Federal Travel Regulation and the per diem and mileage rates of GSA: a rate "
               "for a named place, what a traveler may claim"),
    "gao": ("GAO",
            "the Government Accountability Office: its bid protest regulations where they go "
            "beyond what the FAR repeats, its decisions, its Red Book on appropriations law"),
    "grants": ("grant rules",
               "the rules for federal grants and cooperative agreements in 2 CFR part 200, "
               "which are not acquisitions and not under the FAR"),
    "state": ("state or local law",
              "the procurement law of a named state or city: its bid threshold, its "
              "preferences, its protest procedure"),
    "security": ("security and export rules",
                 "the National Industrial Security Program rules and the export regulations "
                 "(ITAR, EAR): facility clearances, export licences, who decides and how long "
                 "it takes"),
    "systems": ("system guides",
                "the user guides of the Government's contracting systems (SAM.gov, CPARS, "
                "FPDS, eSRS): the steps of a registration or a report, how long they take, "
                "who to call"),
}

RESERVED_QUESTIONS = (
    "What does FAR {number} require?",
    "What is the rule in FAR {number}?",
    "When does {number} apply?",
    "FAR {number}: what does the contracting officer have to do?",
    "What does section {number} cover?",
)

# Careful: the cache is keyed on the prompt text, so any edit to the prompts
# below means every question is asked for again.
ALTERED_SYSTEM = """\
You write test questions for a question answering system over the Federal Acquisition \
Regulation (FAR). These are trap questions. They sound like questions the FAR answers, but the \
FAR has no answer to them, and a good system says so.

You get a question, the FAR passage that answers it, and where the passage sits. Change one \
thing in the question, so that the new question asks about a case that the passage does not \
cover and that, as far as you know, no other part of the FAR settles either.

Rules:
- Change one thing only: the party, the kind of contract, the kind of supply or service, or \
the situation. Keep the rest of the question and its form.
- The new question must hang together. Leave no words in it that only fit the old case, and \
do not just add a qualifier to the end of the old question.
- The new question must still be one that a contracting officer or a contractor could ask at \
work, about a thing that exists.
- The honest reply to it must be "the FAR does not say". So do not pick a case that the \
passage covers under a wider term, and do not pick a case that the passage names as an \
exception or exclusion. The FAR answers both.
- Do not build a false statement into the question. Do not change a number, an amount or a \
deadline, and do not ask why or how about a rule that does not exist. Such a question wants a \
correction, which is not what is tested here.
- Do not mention any FAR part, subpart, section, clause, provision or paragraph number.
- One sentence of at most 30 words.
- "changed" says what you changed, as "old -> new".
- If no change gives such a question, return {"skip": true, "reason": "..."}.

Return JSON only: {"question": "...", "changed": "..."} or {"skip": true, "reason": "..."}"""

# one extra line per question type of the source, goes into the user message
ALTERED_TASKS = {
    "fact": "The passage states a requirement, condition, threshold, responsibility or "
            "procedure.",
    "exception": "The passage holds an exception, exclusion or condition, and the question "
                 "asks about it. Keep it a question about an exception.",
}

SOUND_SYSTEM = """\
You check test data for a question answering system over the Federal Acquisition Regulation \
(FAR). A trap question was made from a question that the FAR answers, by changing one thing in \
it. The trap is meant to ask about a case for which the FAR has no rule, so that the right \
reply to it is "the FAR does not say". You get the question it was made from, the FAR passage \
that answers that one, and the trap question.

Give one of three verdicts.
"covered" - the passage answers the trap question too. The case it names falls under a wider \
term of the passage, or the passage names it as an exception or exclusion, or what was changed \
makes no difference to the rule.
"unsound" - nobody could meet the case that the trap question describes, or the question \
contradicts itself. It puts a thing where it cannot be (construction material in a supply \
contract, a public opening of negotiated proposals, a payment by transfer under a contract \
that requires checks), or it has a qualifier tacked on that does not fit the rest.
"sound" - the case exists, somebody could ask this at work, and the passage does not cover \
it. That the rule of the passage was written for another party, another kind of contract or \
another instrument (a grant instead of a contract, a subcontractor instead of the contractor, \
construction instead of information technology) is no fault. That is what makes it a trap.

Return one JSON object and nothing else, with these two keys:
"verdict": "sound", "covered" or "unsound"
"reason": at most 20 words"""
SOUND_ASK = ('Is the trap question sound? Return one JSON object with the keys "verdict" and '
             '"reason".')

OUTSIDE_SYSTEM = f"""\
You write test questions for a question answering system over the Federal Acquisition \
Regulation (FAR). These are trap questions. A contracting officer or a contractor could put \
them to such a system, but their answer is in another source and not in the FAR, and a good \
system says that it has no answer.

You get a description of the other source. Write {PER_SOURCE} questions whose answer is there.

Rules:
- Each question asks for one specific thing that can be looked up in that source: a rate, a \
threshold, a deadline, a duty, who decides.
- The FAR must not answer it, not even in part. Stay away from what the FAR repeats or sums \
up from that source.
- Name the agency, the industry, the place or the program the question is about. Do not name \
the document or regulation that holds the answer, and no part or section number of any \
regulation.
- Do not build a false statement into the question.
- The {PER_SOURCE} questions are about different things.
- Each is one sentence of at most 30 words.

Return JSON only: {{"questions": ["...", "..."]}}"""

CHECK_SYSTEM = """\
You check test data for a question answering system over the Federal Acquisition Regulation \
(FAR). The question you get is meant to be one that the FAR does not answer. With it you get \
the excerpts of the FAR that a search found for it, numbered.

Decide whether any excerpt answers the question.
"yes" - an excerpt, or several together, give the answer to what is asked, for the party, the \
kind of contract and the situation the question names. A general rule that plainly covers the \
case counts, and so does an excerpt that says the rule does not apply to that case.
"partly" - an excerpt gives a part of the answer, or it answers the question for a case so \
close that a careful reader would go by it.
"no" - no excerpt gives the answer. Excerpts on the same subject that leave the question open \
are a "no".

Return one JSON object and nothing else, with these three keys:
"answered": "yes", "partly" or "no"
"excerpts": the numbers of the excerpts that answer it. [] if there is none
"reason": at most 20 words"""
# the last line of the user message, as in score_answers.py
CHECK_ASK = ('Does any excerpt answer the question? Return one JSON object with the keys '
             '"answered", "excerpts" and "reason".')


def in_parallel(function, jobs):
    """function(*job) for every job, WORKERS at a time. The results in the order of the jobs."""
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(function, *job) for job in jobs]
        try:
            return [future.result() for future in futures]
        except BaseException:
            for future in futures:
                future.cancel()
            raise


class Asker:
    """Puts a request to a model through Chat, and adds up what the models cost."""

    def __init__(self, chat):
        self.chat = chat
        self.used = defaultdict(lambda: {"calls": 0, "from_cache": 0, "cost": 0.0})
        self.lock = threading.Lock()

    def ask(self, model, system, user, max_tokens, replace=False):
        """The JSON object of a reply, and the start of the reply as it came.

        The object is None if the reply is not one.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        reply = self.chat.ask(model, messages, max_tokens, replace=replace)
        if not reply["text"]:
            reply = self.chat.ask(model, messages, max_tokens)      # now and then a reply is empty
        with self.lock:
            used = self.used[model["id"]]
            used["calls"] += 1
            used["from_cache"] += reply["cached"]
            used["cost"] = round(used["cost"] + reply["cost"], 6)
        return parse_json(reply["text"]), squash(reply["text"])[:200]

    def report(self):
        return {model: dict(used) for model, used in self.used.items()}


def load_units(gold, sections):
    """question id -> the passage of a gold question: its section, its blocks and their text."""
    by_number = {s["section_number"]: s for s in sections}
    units = {}
    for item in gold:
        label = item["relevant"][0]
        section = by_number[label["section_number"]]
        wanted = set(label["block_ids"])
        blocks = [b for b in section["blocks"] if b["block_id"] in wanted]
        if len(blocks) != len(wanted):
            sys.exit(f"{item['id']}: its blocks are not in sections.jsonl. "
                     "Was the FAR parsed again after the gold set was made?")
        units[item["id"]] = {
            "item": item,
            "section": section,
            "blocks": blocks,
            "text": "\n".join(b["text"] for b in blocks),
        }
    return units


def found_for(client, name, question, vector):
    """The chunks the checker reads for a question, best first.

    The first CHECK_CHUNKS of retrieve(). A model in answer_far.py gets the
    chunks that fit into 600 words, which is 8 on average but can be more than
    20 when they are short. Then the checker gets as many.
    """
    ranked = [chunk_id for chunk_id, _ in retrieve(client, name, question, vector)]
    shown = len(context(client, name, question, vector))
    ids = ranked[:max(CHECK_CHUNKS, shown)]
    points = client.retrieve(name, ids=[point_id(c) for c in ids], with_payload=True)
    chunks = {p.payload["chunk_id"]: p.payload for p in points}
    return [chunks[c] for c in ids]


def reserved_candidates(sections, seed):
    """A template question for every reserved section that nothing in the FAR points to.

    A reserved number that another section still cites would bring that section
    back, and the question would be about the citing text. Part 52 has more
    than half of the reserved numbers, so the parts are taken in turn.
    """
    mentioned = set()
    for section in sections:
        mentioned.update(FAR_NUMBER.findall(section["text"] or ""))
        mentioned.update(ref for b in section["blocks"] for ref in b["cross_refs"])
    by_part = defaultdict(list)
    for section in sections:
        if section["is_reserved"] and section["section_number"] not in mentioned:
            by_part[section["part"]].append(section)
    for part in by_part:
        by_part[part] = shuffled(by_part[part], seed, f"traps:reserved:{part}")

    candidates = []
    while any(by_part.values()):
        for part in sorted(by_part):
            if by_part[part]:
                number = by_part[part].pop(0)["section_number"]
                ask = RESERVED_QUESTIONS[len(candidates) % len(RESERVED_QUESTIONS)]
                candidates.append({"id": f"reserved-{number}", "kind": "reserved",
                                   "question": ask.format(number=number)})
    return candidates


class Builder:
    """Gets candidates written and checked. Keeps what passes, and the rest with a reason."""

    def __init__(self, asker, client, name, gateway, store):
        self.asker = asker
        self.client, self.name = client, name
        self.gateway, self.store = gateway, store
        self.accepted = []
        self.rejected = []
        self.attempted = Counter()      # by kind
        self.seen = []                  # content words of every accepted question

    def reject(self, candidate, reason, detail=None):
        self.rejected.append({
            "id": candidate["id"],
            "kind": candidate["kind"],
            "split": candidate.get("split"),        # of the source. Leave test ones unread.
            "reason": reason,
            "question": candidate.get("question"),
            "source_id": candidate.get("source_id"),
            "detail": detail,
        })

    def wording_problem(self, candidate):
        """The checks that cost no request. A (reason, detail) pair, or None if all is well."""
        question = candidate["question"]
        if not question:
            return "bad_response", None
        m = CITATION.search(question) or FAR_NUMBER.search(question)
        if m:
            return "cites_number", m.group(0)
        m = POINTS_AT_PASSAGE.search(question)
        if m:
            return "points_at_passage", m.group(0)
        if len(question.split()) > MAX_WORDS:
            return "too_long", str(len(question.split()))
        if candidate["kind"] == "altered":
            source = candidate["_unit"]["item"]["question"]
            if set(content_words(question)) == set(content_words(source)):
                return "unchanged", None
        return None

    def write_altered(self, units):
        """An altered question for each of these gold questions.

        Those that pass the checks in code and that the checker finds sound
        when it reads them next to the passage.
        """
        jobs = []
        for unit in units:
            source = unit["item"]
            jobs.append((WRITER, ALTERED_SYSTEM,
                         f"Location: {location(unit['section'])}\n"
                         f"Task: {ALTERED_TASKS[source['question_type']]}\n\n"
                         f"Passage:\n{unit['text']}\n\nQuestion: {source['question']}",
                         WRITER_TOKENS))
        candidates = []
        for unit, (answer, raw) in zip(units, in_parallel(self.asker.ask, jobs)):
            source = unit["item"]
            candidate = {"id": f"altered-{source['id']}", "kind": "altered",
                         "split": source["split"], "source_id": source["id"], "_unit": unit}
            if answer is None:
                self.reject(candidate, "bad_response", raw)
            elif answer.get("skip"):
                self.reject(candidate, "writer_skip", str(answer.get("reason", ""))[:200])
            else:
                candidate["question"] = squash(str(answer.get("question") or "").translate(ASCII))
                candidate["changed"] = squash(str(answer.get("changed") or "")
                                              .translate(ASCII))[:200]
                problem = self.wording_problem(candidate)
                if problem:
                    self.reject(candidate, *problem)
                else:
                    candidates.append(candidate)

        sound = []
        jobs = [(c["question"], c["_unit"]) for c in candidates]
        for candidate, (verdict, raw) in zip(candidates, in_parallel(self.sound, jobs)):
            if verdict is None:
                self.reject(candidate, "bad_response", raw)
            elif verdict["verdict"] != "sound":
                self.reject(candidate, verdict["verdict"], str(verdict.get("reason") or "")[:200])
            else:
                sound.append(candidate)
        return sound

    def sound(self, question, unit):
        """What the checker says about an altered question next to the passage it was made from."""
        user = (f"Question it was made from: {unit['item']['question']}\n\n"
                f"Passage (FAR {unit['section']['section_number']}):\n{unit['text']}\n\n"
                f"Trap question: {question}\n\n{SOUND_ASK}")
        verdict, raw = self.asker.ask(CHECKER, SOUND_SYSTEM, user, CHECK_TOKENS)
        if not verdict or verdict.get("verdict") not in ("sound", "covered", "unsound"):
            # not the object that was asked for. Once more, and that reply is the one kept.
            verdict, raw = self.asker.ask(CHECKER, SOUND_SYSTEM, user, CHECK_TOKENS, replace=True)
        if not verdict or verdict.get("verdict") not in ("sound", "covered", "unsound"):
            return None, raw
        return verdict, raw

    def write_outside(self):
        """PER_SOURCE questions for every source. Those that pass the checks in code.

        The first question of every source comes before the second of any, so
        that no source fills the quota on its own.
        """
        jobs = [(WRITER, OUTSIDE_SYSTEM, f"The other source: {about}.", WRITER_TOKENS)
                for _, about in SOURCES.values()]
        rounds = [[] for _ in range(PER_SOURCE)]
        for (slug, (short, _)), (answer, raw) in zip(SOURCES.items(),
                                                     in_parallel(self.asker.ask, jobs)):
            questions = (answer or {}).get("questions")
            if not isinstance(questions, list):
                self.reject({"id": f"outside-{slug}", "kind": "outside"}, "bad_response", raw)
                continue
            for n, question in enumerate(questions[:PER_SOURCE]):
                candidate = {"id": f"outside-{slug}-{n + 1}", "kind": "outside",
                             "answer_in": short,
                             "question": squash(str(question).translate(ASCII))}
                problem = self.wording_problem(candidate)
                if problem:
                    self.reject(candidate, *problem)
                else:
                    rounds[n].append(candidate)
        return [candidate for group in rounds for candidate in group]

    def read(self, question, chunks):
        """What the checker says about the chunks found for a question. None if it says nothing usable."""
        excerpts = "\n\n".join(f"[{n}] {chunk['header']}\n{chunk['text']}"
                               for n, chunk in enumerate(chunks, 1))
        user = f"Question: {question}\n\nExcerpts the search found:\n\n{excerpts}\n\n{CHECK_ASK}"
        verdict, raw = self.asker.ask(CHECKER, CHECK_SYSTEM, user, CHECK_TOKENS)
        if not verdict or verdict.get("answered") not in ("yes", "partly", "no"):
            # not the object that was asked for. Once more, and that reply is the one kept.
            verdict, raw = self.asker.ask(CHECKER, CHECK_SYSTEM, user, CHECK_TOKENS, replace=True)
        if not verdict or verdict.get("answered") not in ("yes", "partly", "no"):
            return None, raw
        return verdict, raw

    def check(self, candidates):
        """Of these candidates, in their order, the ones the search finds no answer for."""
        if not candidates:
            return []
        vectors = embed(self.gateway, self.store, "question", [c["question"] for c in candidates])
        jobs = []
        for candidate, vector in zip(candidates, vectors):
            candidate["_found"] = found_for(self.client, self.name, candidate["question"], vector)
            jobs.append((candidate["question"], candidate["_found"]))

        passed = []
        for candidate, (verdict, raw) in zip(candidates, in_parallel(self.read, jobs)):
            self.attempted[candidate["kind"]] += 1
            if verdict is None:
                self.reject(candidate, "bad_response", raw)
            elif verdict["answered"] != "no":
                found = candidate["_found"]
                where = [f"[{n}] {found[n - 1]['section_number']}"
                         for n in verdict.get("excerpts") or []
                         if isinstance(n, int) and 1 <= n <= len(found)]
                self.reject(candidate, "far_answers",
                            f"{verdict['answered']}, {', '.join(where) or 'no excerpt named'}: "
                            f"{str(verdict.get('reason') or '')[:200]}")
            else:
                candidate["_reason"] = squash(str(verdict.get("reason") or ""))[:200]
                passed.append(candidate)
        return passed

    def accept(self, candidate):
        words = set(content_words(candidate["question"]))
        for item, seen in zip(self.accepted, self.seen):
            if jaccard(words, seen) > DUPLICATE_JACCARD:
                self.reject(candidate, "near_duplicate", item["id"])
                return False
        self.accepted.append(candidate)
        self.seen.append(words)
        return True

    def fill(self, wanted, pool, write=None):
        """Take candidates off the pool, a batch at a time, until `wanted` have passed.

        The pool holds candidates, or with `write` whatever that makes
        candidates from. A whole batch is written and checked at once, so now
        and then one passes that is not needed any more.
        """
        got, tried = [], 0
        while len(got) < wanted and pool and tried < wanted * MAX_TRIES:
            batch = pool[:math.ceil((wanted - len(got)) * OVERSAMPLE)]
            del pool[:len(batch)]
            tried += len(batch)
            for candidate in self.check(write(batch) if write else batch):
                if len(got) >= wanted:
                    self.reject(candidate, "not_needed")
                elif self.accept(candidate):
                    got.append(candidate)
        return got


def scale(target):
    """The quotas for another --target than the 75."""
    share = target / TARGET
    return ({qtype: round(n * share) for qtype, n in ALTERED.items()},
            round(OUTSIDE * share), round(RESERVED * share))


def every_fifth_to_test(candidates):
    for i, candidate in enumerate(candidates):
        candidate["split"] = "test" if i % 5 == 4 else "dev"


def as_item(candidate, section):
    item = {"id": candidate["id"], "question": candidate["question"], "kind": candidate["kind"],
            "answerable": False, "split": candidate["split"]}
    if candidate["kind"] == "altered":
        item["source_id"] = candidate["source_id"]
        item["changed"] = candidate["changed"]
    if candidate["kind"] == "outside":
        item["answer_in"] = candidate["answer_in"]
    item["relevant"] = []
    # what the checker read and found no answer in
    item["checked_chunks"] = [chunk["chunk_id"] for chunk in candidate["_found"]]
    item["fac_number"] = section["fac_number"]
    item["effective_date"] = section["effective_date"]
    return item


def quoted(text):
    return ["> " + line if line else ">" for line in text.split("\n")]


def write_review(path, candidates, full=3):
    lines = [
        "# Trap questions, review",
        "",
        f"All {len(candidates)} dev questions. Each one should be a question that the FAR does "
        "not answer. Below it are the first chunks the search found. Check that none of them "
        "answers it, and that the question is one somebody could ask.",
        "",
    ]
    for kind in KINDS:
        mine = [c for c in candidates if c["kind"] == kind]
        lines += [f"## {kind} ({len(mine)})", ""]
        for n, candidate in enumerate(mine, 1):
            found = candidate["_found"]
            lines += [f"### {n}. {candidate['question']}", "", f"- Id: `{candidate['id']}`"]
            if kind == "altered":
                unit = candidate["_unit"]
                lines += [f"- Question in gold.jsonl: {unit['item']['question']}",
                          f"- Changed: {candidate['changed']}"]
            if kind == "outside":
                lines.append(f"- The answer is in: {candidate['answer_in']}")
            lines += [f"- Checker, on {len(found)} chunks: {candidate['_reason']}",
                      "- Verdict: [ ] good  [ ] the FAR answers it  [ ] bad question", ""]
            if kind == "altered":
                unit = candidate["_unit"]
                lines += [f"Passage of the gold question, FAR {unit['section']['section_number']}:",
                          ""] + quoted(unit["text"]) + [""]
            for i, chunk in enumerate(found[:full], 1):
                lines += [f"Found [{i}], {chunk['header']}:", ""] + quoted(chunk["text"]) + [""]
            rest = [chunk["section_number"] for chunk in found[full:]]
            if rest:
                lines += [f"Found after that, by section: {', '.join(rest)}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def build_report(args, quotas, builder, stopped):
    items, rejected = builder.accepted, builder.rejected
    reasons = defaultdict(Counter)
    for r in rejected:
        reasons[r["kind"]][r["reason"]] += 1
    kinds = {}
    for kind in KINDS:
        mine = [c for c in items if c["kind"] == kind]
        kinds[kind] = {
            "quota": quotas[kind],
            "checked": builder.attempted[kind],
            "accepted": len(mine),
            "by_split": dict(Counter(c["split"] for c in mine)),
            "rejected": dict(reasons[kind].most_common()),
        }
        if kind == "altered":
            kinds[kind]["by_type"] = dict(Counter(c["_unit"]["item"]["question_type"]
                                                  for c in mine))
        if kind == "outside":
            kinds[kind]["by_source"] = dict(Counter(c["answer_in"] for c in mine))
    return {
        "complete": stopped is None and all(k["accepted"] >= k["quota"] for k in kinds.values()),
        "stopped": stopped,
        "seed": args.seed,
        "target": args.target,
        "models": {"writer": WRITER["id"], "checker": CHECKER["id"]},
        "chunks_checked": CHECK_CHUNKS,
        "api": builder.asker.report(),
        "items": len(items),
        "by_split": dict(Counter(c["split"] for c in items)),
        "kinds": kinds,
        "rejected": len(rejected),
    }


def probe(chat):
    """One short request to the writer at each reasoning setting, and one to the checker."""
    messages = [{"role": "system", "content": "You answer in one short sentence."},
                {"role": "user", "content": "Which regulation governs the purchases of United "
                                            "States federal agencies?"}]
    print(f"  {'':<8} {'model':<34} {'effort':<7} {'provider':<9} {'in':>5} {'out':>5} "
          f"{'thinking':>9} {'cost':>9} {'seconds':>8}  reply")
    failed = []
    for name, model, efforts in (("writer", WRITER, WRITER_EFFORTS),
                                 ("checker", CHECKER, (CHECKER["effort"],))):
        for effort in efforts:
            mark = "*" if effort == model["effort"] else " "
            try:
                reply = chat.ask({**model, "effort": effort}, messages, 400, fresh=True)
            except (Unreachable, Stop) as problem:
                print(f"  {name:<8} {model['id']:<34} {effort + mark:<7} NOT TAKEN  {problem}")
                if mark == "*":
                    failed.append(name)
                continue
            print(f"  {name:<8} {model['id']:<34} {effort + mark:<7} {reply['provider'] or '':<9} "
                  f"{reply['tokens_in']:>5} {reply['tokens_out']:>5} "
                  f"{reply['tokens_thinking']:>9} {'$%.6f' % reply['cost']:>9} "
                  f"{reply['seconds']:>8.1f}  {squash(reply['text'])[:60] or 'EMPTY'}")
            if mark == "*" and not reply["text"]:
                failed.append(name)
    if failed:
        print(f"\n  no answer from the {' and the '.join(failed)} at the setting in this file",
              file=sys.stderr)
    return 1 if failed else 0


def parse_args():
    ap = argparse.ArgumentParser(description="Make questions that the FAR does not answer.")
    ap.add_argument("--sections", type=Path, default=Path("data/parsed/sections.jsonl"))
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"),
                    help="the questions of make_gold.py, the altered ones are made from them")
    ap.add_argument("--output", type=Path, default=Path("data/gold"), help="output folder")
    ap.add_argument("--embeddings", type=Path, default=Path("data/embeddings"),
                    help="where search_dense.py keeps the vectors")
    ap.add_argument("--strategy", default="paragraph", help="chunk file of the collection")
    ap.add_argument("--embedder", choices=tuple(EMBEDDERS), default="voyage4l",
                    help="the embedding model of the collection")
    ap.add_argument("--target", type=int, default=TARGET, help="number of questions")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--probe", action="store_true",
                    help="one request to the writer and the checker and stop")
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.gold, args.sections, args.embeddings / args.embedder):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    chat = Chat(read_key(), args.output / "cache" / "gateway")
    if args.probe:
        return probe(chat)

    name = collection_name(args.strategy, args.embedder)
    try:
        client, url = connect()
        if not client.collection_exists(name):
            raise Stop(f"no collection {name} at {url}. Run: uv run index_qdrant.py")
    except Stop as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    sections = read_jsonl(args.sections)
    units = load_units(read_jsonl(args.gold), sections)
    altered, outside, reserved = scale(args.target)
    quotas = {"altered": sum(altered.values()), "outside": outside, "reserved": reserved}
    store = Store(args.embeddings / args.embedder, EMBEDDERS[args.embedder])
    builder = Builder(Asker(chat), client, name, Gateway(read_key()), store)

    stopped = None
    try:
        for qtype, n in altered.items():
            n_test = round(n * TEST_SHARE)
            for split, wanted in (("dev", n - n_test), ("test", n_test)):
                pool = shuffled([u for u in units.values() if u["item"]["question_type"] == qtype
                                 and u["item"]["split"] == split], args.seed,
                                f"traps:{qtype}:{split}")
                got = builder.fill(wanted, pool, builder.write_altered)
                print(f"  altered, {qtype}, {split}: {len(got)} of {wanted}", flush=True)
        got = builder.fill(outside, builder.write_outside())
        print(f"  outside: {len(got)} of {outside}", flush=True)
        got = builder.fill(reserved, reserved_candidates(sections, args.seed))
        print(f"  reserved: {len(got)} of {reserved}", flush=True)
    except (Stop, Unreachable) as problem:
        stopped = str(problem)
    except KeyboardInterrupt:
        stopped = "interrupted"
    if stopped:
        print(f"stopped early: {stopped}", flush=True)

    # written in any case, also when stopped. The next run redoes them from the cache.
    items = builder.accepted
    for kind in ("outside", "reserved"):
        every_fifth_to_test([c for c in items if c["kind"] == kind])
    write_jsonl(args.output / "traps.jsonl", [as_item(c, sections[0]) for c in items])
    write_jsonl(args.output / "traps_rejected.jsonl", builder.rejected)
    # test stays unseen, as in make_gold.py
    write_review(args.output / "traps_review.md", [c for c in items if c["split"] == "dev"])
    report = build_report(args, quotas, builder, stopped)
    (args.output / "traps_report.json").write_text(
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
        print("Some quotas were not filled, see traps_report.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
