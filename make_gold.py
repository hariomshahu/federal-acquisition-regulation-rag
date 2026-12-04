#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
Make the gold question set for retrieval evaluation out of the parsed FAR.

    uv run make_gold.py

Reads data/parsed/sections.jsonl and writes into data/gold/:

    gold.jsonl         the questions, each with the section and paragraphs that answer it
    rejected.jsonl     candidates that were thrown out, and why
    gold_report.json   counts by type, part, split and rejection reason
    review_sample.md   40 dev questions next to their passage, to check by hand
    cache/             every API reply, one file per request

The passage is picked first and the question is written for it afterwards. So
what counts as relevant never comes from a model or a retriever: one model only
words the question, a second one checks that the passage really answers it.
A label is a section number plus block ids and paragraph paths out of
sections.jsonl, so it has nothing to do with how the text gets chunked later.

Needs GROQ_API_KEY, in the environment or in .env.

Groq's free tier gives each model 200k tokens a day, which is not enough for
500 questions. When a model runs out, the script saves what it has and exits
with status 2. Put in the key of another account (or wait a day) and run it
again: all the earlier replies come out of cache/, so it carries on where it
stopped. To start over, delete cache/.
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

API_URL = "https://api.groq.com/openai/v1/chat/completions"
GENERATOR_MODEL = "openai/gpt-oss-120b"    # writes the questions
JUDGE_MODEL = "qwen/qwen3.8-27b"           # checks them, a different model on purpose

SEED = 202601
TARGET = 500
OVERSAMPLE = 1.6       # passages tried per question wanted, the checks throw some out
TEST_SHARE = 0.2
REVIEW_ITEMS = 40

# How the 500 are spread over the question types. Scaled for any other --target.
QUOTAS = {
    "fact": 250,
    "definition": 80,
    "clause_selection": 50,
    "prescription": 50,
    "exception": 40,
    "table": 30,
}
TYPE_ORDER = ["table", "definition", "clause_selection", "prescription", "exception", "fact"]

# passage sizes in words
FACT_WORDS = (40, 250)
DEFINITION_WORDS = (12, 250)
TABLE_WORDS = (40, 750)          # the three bigger tables do not fit the per-minute token limit
PRESCRIPTION_WORDS = (25, 300)
CLAUSE_EXCERPT_WORDS = 120       # only the opening of a clause goes to the model
FACTS_PER_PART = 2               # every part gets this many before the rest goes by size

SCOPE_TITLE = re.compile(r"^scope of (?:part|subpart|section|subsection)\.?$", re.I)
EXCEPTION = re.compile(r"does not apply|\bexcept\b|\bunless\b|not applicable", re.I)

# A question must not say where its answer is.
CITATION = re.compile(
    r"\b\d{1,2}\.\d{3,4}(?:-\d+)?\b"                       # 1.102, 52.219-9
    r"|\b(?:sub)?parts?\s+\d"                              # part 15, subpart 1.1
    r"|\b(?:far|sections?|clauses?|provisions?)\s+\(?\d"   # FAR 15, clause 52
    r"|\bparagraphs?\s+\([a-z0-9]{1,4}\)"                  # paragraph (a)
    r"|\([a-z]\)\(\d+\)",                                  # (a)(1)
    re.I,
)
# "under this clause" means nothing to someone who has not seen the passage
POINTS_AT_PASSAGE = re.compile(
    r"\b(?:this|the above|the following)\s+(?:clause|provision|section|subsection|part|subpart|"
    r"paragraph|passage|table|solicitation|contract)\b|\bthe passage\b",
    re.I,
)
COPIED_RUN = 8             # this many content words in a row from the passage = copied
DUPLICATE_JACCARD = 0.8
MIN_QUOTE_WORDS = 3
DAILY_LIMIT = re.compile(r"per day|\b[RT]PD\b", re.I)
MAX_WAIT = 60              # seconds; told to wait longer than this, it is not the per-minute limit

STOPWORDS = frozenset("""
a about after all also an and any are as at be been before being but by can could did do does
for from had has have how if in into is it its may might must no not of on or other shall
should so such than that the their them then there these they this those to under upon was
were what when where whether which who whom whose will with within without would
""".split())

# The FAR has curly quotes and long dashes, the models type plain ones back.
# One character for one, so a position in the translated text is still right.
ASCII = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2010": "-", "\u2011": "-", "\u2013": "-", "\u2014": "-", "\u00a0": " ",
})

# Careful: the cache is keyed on the prompt text, so any edit to the prompts
# below means every question is asked for again.
GENERATOR_SYSTEM = """\
You write evaluation questions for a search system over the Federal Acquisition Regulation (FAR).
You get one passage and where it sits in the FAR. Write one question that a contracting officer \
or a contractor would ask at work and that this passage answers.

Rules:
- The passage alone must answer the question completely.
- The question must stand on its own. Someone who has not seen the passage must understand \
what is being asked, so name the kind of contract, procedure, party or situation. Never write \
"this section", "the passage" or "the clause above".
- Ask about something specific to this passage, not something many FAR passages would answer.
- Do not mention any FAR part, subpart, section, clause, provision or paragraph number.
- Use your own words. Do not copy a sentence or a long phrase from the passage.
- Keep it short, the way people ask: one sentence of at most 30 words.
- "quote" is one unbroken excerpt of 5 to 40 words that contains the answer, copied from the \
passage character for character. Never shorten it with "...". If the answer is spread over \
several sentences or list items, quote the most important one.
- If the passage has nothing to ask about (only a cross-reference, a list of headings, a blank \
form to fill in), return {"skip": true, "reason": "..."}.

Return JSON only: {"question": "...", "quote": "..."} or {"skip": true, "reason": "..."}"""

# one extra line per question type, goes into the user message
TASKS = {
    "fact": "Ask about a requirement, condition, threshold, responsibility or procedure "
            "stated in the passage.",
    "definition": 'The passage defines the term "{term}". Ask what the term means or what it '
                  "covers, the way someone who met the term in a solicitation would.",
    "exception": "The passage contains an exception, exclusion or condition (\"except\", "
                 "\"unless\", \"does not apply\"). Ask about that exception: when the rule does "
                 "not apply, or what is left out.",
    "table": "The passage is a table. Ask a question that is answered by reading one specific "
             "row or cell. Quote that cell or row; a short quote is fine.",
    "clause_selection": 'The passage is the start of the {kind} titled "{title}". Describe the '
                        "situation or need that this {kind} addresses and ask which contract "
                        "clause or solicitation provision covers it. Do not repeat the title "
                        "word for word.",
    "prescription": 'The passage tells contracting officers when to use the {kind} titled '
                    '"{title}". Ask in which solicitations or contracts that {kind} must or may '
                    "be included. Refer to it by what it does or by its title, never by its "
                    "number.",
}

JUDGE_SYSTEM = """\
You check evaluation data for a search system over the Federal Acquisition Regulation (FAR).
You get a question and one passage. Decide whether the passage alone contains what is needed to \
answer the question correctly and completely. Say no if the passage answers it only in part or \
if the answer depends on text that is not in the passage. When the question asks which clause \
or provision applies, the passage answers it if the passage is that clause or provision.

Return JSON only: {"answerable": true or false, "reason": "at most 12 words"}"""


class Stop(Exception):
    """Cannot go on. main() still writes what there is."""


class DailyLimit(Stop):
    """A model has used up its day on this key."""


class BadRequest(Exception):
    """The API did not like this one request. Drop the candidate and move on."""


def squash(text):
    return " ".join(text.split())


def content_words(text):
    words = re.findall(r"[a-z0-9]+", text.translate(ASCII).lower())
    return [w for w in words if w not in STOPWORDS]


def dedupe(items):
    return list(dict.fromkeys(items))


def find_quote(passage, quote):
    """The quote as it is written in the passage, or None if it is not in there.

    Spaces, case and curly vs plain quotes and dashes do not count. Spaces are
    left out altogether because a quote may run over a line break, or the model
    may put "means-(1)" where the passage has "means- (1)".
    """
    quote = squash(quote).strip("\"'\u201c\u201d\u2018\u2019 .,;:\u2026")
    wanted = quote.translate(ASCII).replace(" ", "").lower()
    if not wanted:
        return None
    flat = squash(passage)
    chars = [(i, c) for i, c in enumerate(flat.translate(ASCII)) if c != " "]
    text = "".join(c for _, c in chars)
    if len(text.lower()) == len(text):      # lower() makes a few characters longer
        text = text.lower()
    at = text.find(wanted)
    if at < 0:
        return None
    start, end = chars[at][0], chars[at + len(wanted) - 1][0]
    return flat[start:end + 1]


def copies_passage(question, passage):
    """Does the question lift COPIED_RUN content words in a row from the passage?"""
    q, p = content_words(question), content_words(passage)
    runs = {tuple(p[i:i + COPIED_RUN]) for i in range(len(p) - COPIED_RUN + 1)}
    return any(tuple(q[i:i + COPIED_RUN]) in runs for i in range(len(q) - COPIED_RUN + 1))


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def parse_json(text):
    """The JSON object in a model reply. Now and then there is some text around it."""
    inside = re.search(r"\{.*\}", text or "", re.S)
    for candidate in (text, inside.group(0) if inside else None):
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def seconds(text):
    # Groq writes durations as "1m26.4s" or "480ms"
    units = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", text or "")
    return sum(float(n) * units[u] for n, u in parts) if parts else None


def shuffled(items, seed, name):
    # a generator of its own per name, so adding a question type does not reshuffle the others
    items = list(items)
    random.Random(f"{seed}:{name}").shuffle(items)
    return items


# Answer units. A unit is a piece of one section that a question gets written
# for: the blocks, their text, and what goes into the label later.

def make_unit(qtype, section, blocks, unit_id=None, whole_section=False, **extra):
    if unit_id is None:
        ids = "|".join(b["block_id"] for b in blocks)
        digest = hashlib.sha1(ids.encode()).hexdigest()[:8]
        unit_id = f"{qtype}-{section['section_number']}-{digest}"
    return {
        "id": unit_id,
        "type": qtype,
        "section": section,
        "blocks": blocks,
        "text": "\n".join(b["text"] for b in blocks),
        "words": sum(b["word_count"] for b in blocks),
        # None = a hit anywhere in the section counts
        "paths": None if whole_section else dedupe(b["path"] for b in blocks if b["path"]),
        "group": unit_id,       # units with the same group end up in the same split
        **extra,
    }


def usable(section):
    return section["has_text"] and not section["is_reserved"]


def basic_blocks(section):
    # alternates only replace a paragraph or two of the basic clause, leave them out
    return [b for b in section["blocks"] if b["alternate"] is None]


def paragraph_groups(blocks):
    """Split a section into its top-level paragraphs, each with what is nested under it.

    A group starts at a depth 1 paragraph or at text outside any list. Tables
    and figures stay with what came before. Clause headings and "(End of
    clause)" lines are in no group.
    """
    groups, current = [], None
    for b in blocks:
        if b["type"] in ("clause_heading", "end_marker", "heading"):
            current = None
            continue
        starts = b["type"] not in ("table", "figure") and (b["depth"] is None or b["depth"] <= 1)
        if starts or current is None:
            current = []
            groups.append(current)
        current.append(b)
    return groups


def paragraph_units(sections):
    """Paragraph groups of a sensible size. The fact and exception questions come from these."""
    low, high = FACT_WORDS
    units = []
    for section in sections:
        # "This subpart prescribes the policies and procedures for ..." - nothing to ask
        if not usable(section) or SCOPE_TITLE.match(section["section_title"].strip()):
            continue
        for group in paragraph_groups(basic_blocks(section)):
            # definitions, tables and "As prescribed in ..." have question types of their own
            if any(b["type"] in ("definition", "table") or b["term"] or "prescribed_in" in b
                   for b in group):
                continue
            if low <= sum(b["word_count"] for b in group) <= high:
                units.append(make_unit("fact", section, group))
    return units


def definition_units(sections):
    """Definitions, but only of terms the FAR defines in a single place.

    "Subcontract" is defined in 19 sections, "United States" in 26. A question
    about such a term has several right answers and we label one.
    """
    low, high = DEFINITION_WORDS
    found = []
    for section in sections:
        if not usable(section):
            continue
        blocks = basic_blocks(section)
        for i, b in enumerate(blocks):
            if b["type"] != "definition" or not b["term"]:
                continue
            # the (1), (2) under a definition carry its term
            end = i + 1
            while (end < len(blocks) and blocks[end]["type"] != "definition"
                   and blocks[end]["term"] == b["term"]):
                end += 1
            term = squash(re.sub(r"\W+", " ", b["term"].lower()))
            found.append((term, section, blocks[i:end]))

    times = Counter(term for term, _, _ in found)
    units = []
    for term, section, blocks in found:
        if times[term] > 1 or not low <= sum(b["word_count"] for b in blocks) <= high:
            continue
        unit = make_unit("definition", section, blocks, term=blocks[0]["term"])
        # (1), (2) start again under every term, so a path does not tell
        # definitions apart. The block ids do.
        unit["paths"] = []
        units.append(unit)
    return units


def table_units(sections):
    low, high = TABLE_WORDS
    units = []
    for section in sections:
        if not usable(section):
            continue
        for b in basic_blocks(section):
            if b["type"] == "table" and low <= b["word_count"] <= high:
                units.append(make_unit("table", section, [b]))
    return units


def with_parents(blocks, index):
    """A paragraph, the lead-in paragraphs above it and everything nested under it.

    For (c)(5)(i) that is (c), (c)(5) and (c)(5)(i). Without the lead-in a
    prescription often does not say what kind of contract it is about.
    """
    depth = blocks[index]["depth"]
    if depth is None:
        return [blocks[index]]

    above, need, i = [], depth - 1, index - 1
    while need >= 1 and i >= 0:
        d = blocks[i]["depth"]
        if d is None:
            break
        if d <= need:
            above.append(i)
            need = d - 1
        i -= 1

    end = index + 1
    while end < len(blocks) and blocks[end]["depth"] is not None and blocks[end]["depth"] > depth:
        end += 1
    return [blocks[i] for i in sorted(above)] + blocks[index:end]


def clause_pairs(sections):
    """Two units per clause: the clause itself, and the paragraph that prescribes it.

    "Which clause covers X?" is answered by the clause, "when do I use that
    clause?" by its prescription. Only clauses that are prescribed in one
    section and named in one paragraph there, otherwise the second question
    has more than one right answer.
    """
    by_number = {s["section_number"]: s for s in sections}
    low, high = PRESCRIPTION_WORDS
    pairs = []
    for clause in sections:
        if clause["kind"] not in ("clause", "provision") or not usable(clause):
            continue
        if len(clause["prescribed_in"]) != 1 or not clause["clause_title"]:
            continue
        home = by_number.get(clause["prescribed_in"][0])
        if home is None or not usable(home):
            continue        # prescribed in "Part 47", not in a section

        number = clause["section_number"]
        mention = re.compile(r"(?<![\d.])" + re.escape(number) + r"(?![\d-])")
        home_blocks = basic_blocks(home)
        hits = [i for i, b in enumerate(home_blocks)
                if number in b["cross_refs"] or mention.search(b["text"])]
        if len(hits) != 1 or home_blocks[hits[0]]["type"] != "paragraph":
            continue
        prescription = with_parents(home_blocks, hits[0])
        if not low <= sum(b["word_count"] for b in prescription) <= high:
            continue

        # "As prescribed in ..., insert the following clause:", the title line,
        # and then the first paragraphs. 52.212-3 is over 7,000 words long.
        blocks = basic_blocks(clause)
        intro = next((i for i, b in enumerate(blocks) if "prescribed_in" in b), None)
        heading = next((i for i, b in enumerate(blocks) if b["type"] == "clause_heading"), None)
        if intro is None or heading is None:
            continue
        opening, words = [blocks[intro], blocks[heading]], 0
        for b in blocks[heading + 1:]:
            if b["type"] != "paragraph" or words >= CLAUSE_EXCERPT_WORDS:
                break
            opening.append(b)
            words += b["word_count"]

        about = {"kind": clause["kind"], "title": clause["clause_title"],
                 "group": f"clause-{number}"}
        pairs.append([
            make_unit("clause_selection", clause, opening, f"clause_selection-{number}",
                      whole_section=True, **about),
            make_unit("prescription", home, prescription, f"prescription-{number}", **about),
        ])
    return pairs


class Groq:
    """Chat completions, with every reply kept on disk so nothing is asked twice."""

    def __init__(self, key, cache_dir):
        self.key = key
        self.cache_dir = cache_dir
        self.calls = self.cache_hits = self.tokens = 0
        self.tokens_left = {}       # model -> (tokens left this minute, when that resets)
        cache_dir.mkdir(parents=True, exist_ok=True)

    def ask(self, model, messages, max_tokens):
        """Reply text for these messages, out of the cache if they were sent before."""
        key = json.dumps([model, messages], ensure_ascii=False, sort_keys=True)
        path = self.cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")
        if path.exists():
            self.cache_hits += 1
            return json.loads(path.read_text(encoding="utf-8"))["content"]

        response = self._call(model, messages, max_tokens)
        content = response["choices"][0]["message"].get("content") or ""
        path.write_text(json.dumps({"model": model, "content": content, "response": response},
                                   ensure_ascii=False), encoding="utf-8")
        self.calls += 1
        self.tokens += (response.get("usage") or {}).get("total_tokens", 0)
        return content

    def _call(self, model, messages, max_tokens):
        body = {"model": model, "messages": messages, "temperature": 0,
                "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
        if "gpt-oss" in model:
            body["reasoning_effort"] = "low"    # it thinks before it answers, and that costs tokens
        size = sum(len(m["content"]) for m in messages) / 3.5 + 250     # tokens, roughly
        failures = waits = 0

        while True:
            self._wait_for_tokens(model, size)
            try:
                status, headers, payload = self._post(body)
            except (urllib.error.URLError, socket.timeout, ConnectionError) as e:
                failures += 1
                if failures > 5:
                    raise Stop(f"cannot reach the API: {e}")
                time.sleep(2 ** failures)
                continue

            left = headers.get("x-ratelimit-remaining-tokens")
            reset = seconds(headers.get("x-ratelimit-reset-tokens"))
            if left is not None and reset is not None:
                self.tokens_left[model] = (float(left), time.time() + reset)
            if status == 200:
                return payload

            error = payload.get("error") or {}
            message = error.get("message", "")
            if status == 429:
                # 8000 tokens a minute, 200k a day. The first one we sit out.
                wait = headers.get("retry-after")
                wait = float(wait) if wait else seconds(message) or MAX_WAIT + 1
                waits += 1
                if DAILY_LIMIT.search(message) or wait > MAX_WAIT or waits > 20:
                    # no need to have the organization id in the report
                    message = re.sub(r" in organization `[^`]*`", "", squash(message))
                    raise DailyLimit(f"{model}: {message[:240]}")
                time.sleep(wait + 0.5)
            elif status == 400 and error.get("code") == "json_validate_failed" \
                    and "response_format" in body:
                # the model wrote broken JSON. Ask again without JSON mode,
                # parse_json() copes with a bit of text around the object.
                del body["response_format"]
            elif status in (401, 403, 404):
                sys.exit(f"Groq refused the request ({status}): {message}")
            elif status >= 500:
                failures += 1
                if failures > 5:
                    raise Stop(f"API error {status}: {message}")
                time.sleep(2 ** failures)
            else:
                raise BadRequest(f"{status}: {squash(message)[:160]}")

    def _post(self, body):
        request = urllib.request.Request(
            API_URL, data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
                     "User-Agent": "far-gold/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=120) as r:
                return r.status, r.headers, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"error": {"message": raw[:300]}}
            return e.code, e.headers, payload if isinstance(payload, dict) else {}

    def _wait_for_tokens(self, model, size):
        # cheaper than running into a 429 on every other request
        left, reset_at = self.tokens_left.get(model, (math.inf, 0))
        if left < size and reset_at > time.time():
            time.sleep(reset_at - time.time() + 0.2)


def location(section):
    # titles only, the question is not supposed to have a section number in it
    titles = [section["part_title"], section["subpart_title"], section["section_title"]]
    return " > ".join(t.strip().rstrip(".") for t in titles if t)


class Builder:
    """Turns units into gold items and keeps the ones that pass, and the rest with a reason."""

    def __init__(self, groq, generator, judge, oversample):
        self.groq = groq
        self.generator, self.judge = generator, judge
        self.oversample = oversample
        self.accepted = []
        self.rejected = []
        self.attempted = Counter()      # by question type
        self.seen_questions = []        # content words of every accepted question

    def reject(self, unit, reason, question=None, quote=None, detail=None):
        self.rejected.append({
            "id": unit["id"],
            "question_type": unit["type"],
            "reason": reason,
            "section_number": unit["section"]["section_number"],
            "paths": unit["paths"],
            "block_ids": [b["block_id"] for b in unit["blocks"]],
            "question": question,
            "quote": quote,
            "detail": detail,
        })

    def make_item(self, unit):
        """Get a question for the unit and run the checks. None if it did not make it."""
        self.attempted[unit["type"]] += 1
        section = unit["section"]
        passage = unit["text"]

        task = TASKS[unit["type"]].format(**{k: unit.get(k, "") for k in ("term", "kind", "title")})
        prompt = f"Location: {location(section)}\nTask: {task}\n\nPassage:\n{passage}"
        try:
            reply = self.groq.ask(self.generator, [
                {"role": "system", "content": GENERATOR_SYSTEM},
                {"role": "user", "content": prompt}], 700)
        except BadRequest as e:
            return self.reject(unit, "bad_response", detail=str(e))

        answer = parse_json(reply)
        if answer is None:
            return self.reject(unit, "bad_response", detail=squash(reply)[:200])
        if answer.get("skip"):
            return self.reject(unit, "generator_skip", detail=str(answer.get("reason", ""))[:200])
        # nobody types curly quotes into a search box
        question = squash(str(answer.get("question") or "").translate(ASCII))
        quote = squash(str(answer.get("quote") or ""))
        if not question:
            return self.reject(unit, "bad_response", detail=squash(reply)[:200])

        # the cheap checks first, the judge costs a request
        m = CITATION.search(question)
        if m:
            return self.reject(unit, "cites_number", question, quote, m.group(0))
        m = POINTS_AT_PASSAGE.search(question)
        if m:
            return self.reject(unit, "points_at_passage", question, quote, m.group(0))
        span = find_quote(passage, quote)
        # in a table the answer can be a single cell, "Not required"
        min_words = 1 if unit["type"] == "table" else MIN_QUOTE_WORDS
        if span is None or len(span.split()) < min_words:
            return self.reject(unit, "quote_not_in_unit", question, quote)
        if copies_passage(question, passage):
            return self.reject(unit, "copies_unit", question, quote)
        words = set(content_words(question))
        for item, seen in zip(self.accepted, self.seen_questions):
            if jaccard(words, seen) > DUPLICATE_JACCARD:
                return self.reject(unit, "near_duplicate", question, quote, item["id"])

        heading = f"FAR {section['section_number']} {section['section_title']}"
        try:
            reply = self.groq.ask(self.judge, [
                {"role": "system", "content": JUDGE_SYSTEM},
                {"role": "user", "content": f"Question: {question}\n\nPassage ({heading}):\n"
                                            f"{passage}"}], 300)
        except BadRequest as e:
            return self.reject(unit, "bad_response", question, quote, str(e))
        verdict = parse_json(reply) or {}
        if verdict.get("answerable") not in (True, "true", "yes"):
            return self.reject(unit, "judge_no", question, quote,
                               str(verdict.get("reason") or squash(reply))[:200])

        return {
            "id": unit["id"],
            "question": question,
            "question_type": unit["type"],
            "split": None,          # set at the end, once we know what got in
            "relevant": [{
                "section_number": section["section_number"],
                "section_id": section["section_id"],
                "paths": unit["paths"],
                "block_ids": [b["block_id"] for b in unit["blocks"]],
                "role": "primary",
            }],
            "answer_span": span,
            # sections the passage points to. Not needed for a hit.
            "cited": dedupe(ref for b in unit["blocks"] for ref in b["cross_refs"]),
            "fac_number": section["fac_number"],
            "effective_date": section["effective_date"],
            "_unit": unit,          # not written out
        }

    def try_candidate(self, candidate):
        """A candidate is a list of units: one, or the two of a clause pair. All or nothing."""
        items = []
        for unit in candidate:
            item = self.make_item(unit)
            if item is None:
                # the clause question was fine but the prescription one was not
                for done in items:
                    self.reject(done["_unit"], "pair_incomplete", done["question"],
                                done["answer_span"], unit["id"])
                return False
            items.append(item)
        for item in items:
            self.accepted.append(item)
            self.seen_questions.append(set(content_words(item["question"])))
        return True

    def fill(self, name, pools, quota, rng, allowed=None):
        """Try candidates until the quota is full or the tries are used up.

        pools is a list of (share, candidates). Each pool fills its own share
        first. What is missing after that comes from the candidates the pools
        did not get to, in random order.
        """
        max_tries = math.ceil(quota * self.oversample)
        got = tried = 0
        unused = []
        for share, candidates in pools:
            pool_tries = math.ceil(share * self.oversample)
            pool_got = pool_tried = 0
            for i, candidate in enumerate(candidates):
                if pool_got >= share or pool_tried >= pool_tries or tried >= max_tries:
                    unused += candidates[i:]
                    break
                if allowed and not allowed(candidate):
                    continue
                ok = self.try_candidate(candidate)
                pool_tried += 1
                tried += 1
                pool_got += ok
                got += ok
                if tried % 10 == 0:
                    print(f"  {name}: {got}/{quota} accepted, {tried} tried", flush=True)

        rng.shuffle(unused)
        for candidate in unused:
            if got >= quota or tried >= max_tries:
                break
            if allowed and not allowed(candidate):
                continue
            tried += 1
            got += self.try_candidate(candidate)
        print(f"{name}: {got}/{quota} accepted, {tried} tried", flush=True)


def scale_quotas(target):
    quotas = {t: round(n * target / TARGET) for t, n in QUOTAS.items()}
    quotas["fact"] += target - sum(quotas.values())     # rounding
    return quotas


def shares_by_part(available, quota):
    """How many fact questions each part gets: a couple for everyone, the rest by size.

    By size alone part 52 takes a third of them and parts 10 and 38 get none.
    """
    parts = sorted(available)
    floor = FACTS_PER_PART if quota >= FACTS_PER_PART * len(parts) else 0
    shares = {p: floor if available[p] >= floor else 0 for p in parts}
    rest = quota - sum(shares.values())
    total = sum(available.values())
    exact = {p: rest * available[p] / total for p in parts}
    for p in parts:
        shares[p] += int(exact[p])
    # hand out what the rounding down left over, biggest remainder first
    by_remainder = sorted(parts, key=lambda p: (int(exact[p]) - exact[p], p))
    for p in by_remainder[:quota - sum(shares.values())]:
        shares[p] += 1
    return {p: min(n, available[p]) for p, n in shares.items()}


def assign_splits(items, seed):
    """dev or test for every item, with a fifth of each question type in test.

    Each type is gone through part by part and every fifth question is taken,
    so test is spread over the parts as well. Taking every fifth over all types
    at once left test with 4 of the 30 tables and 14 of the 39 exceptions. The
    two questions of a clause go the same way, or dev would give test away.
    """
    groups = defaultdict(list)
    for item in items:
        groups[item["_unit"]["group"]].append(item)

    # a clause pair counts once, under its first question (clause_selection)
    by_type = defaultdict(list)
    for key, group in groups.items():
        by_type[group[0]["question_type"]].append(key)

    def order(key):
        # the hash is only there to mix the groups within a part
        mix = hashlib.sha1(f"{seed}:{key}".encode()).hexdigest()
        return (groups[key][0]["_unit"]["section"]["part"], mix)

    for keys in by_type.values():
        keys.sort(key=order)
        n, n_test = len(keys), round(len(keys) * TEST_SHARE)
        for i, key in enumerate(keys):
            test = (i + 1) * n_test // n > i * n_test // n      # n_test of them, evenly spaced
            for item in groups[key]:
                item["split"] = "test" if test else "dev"


def review_sample(items, seed):
    """Dev items to look at by hand, some of every type. Never test, that one stays unseen."""
    by_type = defaultdict(list)
    for item in items:
        if item["split"] == "dev":
            by_type[item["question_type"]].append(item)
    total = sum(len(v) for v in by_type.values())
    wanted = min(REVIEW_ITEMS, total)
    picked, left = [], []
    for qtype in TYPE_ORDER:
        pool = shuffled(by_type.get(qtype, []), seed, f"review:{qtype}")
        n = max(2, round(wanted * len(pool) / total)) if pool else 0
        picked += pool[:n]
        left += pool[n:]
    # the rounding per type can come out one or two short
    picked += shuffled(left, seed, "review:rest")[:max(0, wanted - len(picked))]
    return picked[:wanted]


def write_jsonl(path, records):
    with path.open("w", encoding="utf-8") as out:
        for record in records:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_review(path, items):
    lines = [
        "# Gold set review sample",
        "",
        f"{len(items)} items from the dev split. For each one, check that the passage answers "
        "the question and that the question does not give its location away.",
        "",
    ]
    for n, item in enumerate(items, 1):
        unit = item["_unit"]
        section = unit["section"]
        where = section["section_number"]
        if unit["paths"]:
            where += " " + ", ".join(unit["paths"])
        lines += [
            f"## {n}. {item['question']}",
            "",
            f"- Type: {item['question_type']}",
            f"- Id: `{item['id']}`",
            f"- Relevant: {where} ({section['section_title'].rstrip('.')})",
            f"- Answer span: {item['answer_span']}",
            "- Verdict: [ ] good  [ ] wrong passage  [ ] bad question",
            "",
        ]
        lines += ["> " + line if line else ">" for line in unit["text"].split("\n")]
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def build_report(args, builder, groq, available, quotas, stopped):
    items, rejected = builder.accepted, builder.rejected
    accepted = Counter(i["question_type"] for i in items)
    parts = Counter(i["_unit"]["section"]["part"] for i in items)
    split_type = defaultdict(Counter)
    for i in items:
        split_type[i["split"]][i["question_type"]] += 1
    reasons = defaultdict(Counter)
    for r in rejected:
        reasons[r["question_type"]][r["reason"]] += 1
    first = items[0] if items else {}
    return {
        # false as well when a type came up short of its quota
        "complete": stopped is None and all(accepted[t] >= quotas[t] for t in quotas),
        "stopped": stopped,
        "fac_number": first.get("fac_number"),
        "effective_date": first.get("effective_date"),
        "seed": args.seed,
        "target": args.target,
        "oversample": args.oversample,
        "models": {"generator": builder.generator, "judge": builder.judge},
        "api": {"calls": groq.calls, "cache_hits": groq.cache_hits, "tokens": groq.tokens},
        "items": len(items),
        "by_type": {t: {"available": available[t], "quota": quotas[t],
                        "attempted": builder.attempted[t], "accepted": accepted[t]}
                    for t in QUOTAS},
        "by_split": {s: sum(c.values()) for s, c in sorted(split_type.items())},
        "by_split_and_type": {s: dict(c) for s, c in sorted(split_type.items())},
        "by_part": {str(p): parts[p] for p in sorted(parts)},
        "rejected": len(rejected),
        "rejected_by_reason": dict(Counter(r["reason"] for r in rejected).most_common()),
        "rejected_by_type": {t: dict(c.most_common()) for t, c in sorted(reasons.items())},
    }


def read_key():
    key = os.environ.get("GROQ_API_KEY")
    env = Path(".env")
    if not key and env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "GROQ_API_KEY":
                key = value.strip().strip("\"'")
    if not key:
        sys.exit("GROQ_API_KEY is not set. Put it in the environment or in .env.")
    return key


def parse_args():
    ap = argparse.ArgumentParser(description="Make the retrieval gold set from the parsed FAR.")
    ap.add_argument("--sections", type=Path, default=Path("data/parsed/sections.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/gold"), help="output folder")
    ap.add_argument("--target", type=int, default=TARGET, help="number of questions")
    ap.add_argument("--oversample", type=float, default=OVERSAMPLE,
                    help="passages to try per question wanted")
    ap.add_argument("--seed", type=int, default=SEED)
    return ap.parse_args()


def main():
    args = parse_args()
    seed = args.seed
    with args.sections.open(encoding="utf-8") as f:
        sections = [json.loads(line) for line in f]
    quotas = scale_quotas(args.target)

    tables = shuffled(table_units(sections), seed, "table")
    definitions = shuffled(definition_units(sections), seed, "definition")
    pairs = shuffled(clause_pairs(sections), seed, "clause")
    paragraphs = paragraph_units(sections)

    # Exception and fact questions come out of the same paragraphs. The
    # exceptions take theirs first and the facts get what is left, so no
    # paragraph has two questions.
    with_exception = shuffled([u for u in paragraphs if EXCEPTION.search(u["text"])],
                              seed, "exception")
    taken = with_exception[:math.ceil(quotas["exception"] * args.oversample)]
    exceptions = [dict(u, type="exception", id=u["id"].replace("fact-", "exception-", 1),
                       group=u["group"].replace("fact-", "exception-", 1))
                  for u in taken]
    taken_ids = {u["id"] for u in taken}
    by_part = defaultdict(list)
    for u in paragraphs:
        if u["id"] not in taken_ids:
            by_part[u["section"]["part"]].append(u)
    shares = shares_by_part({p: len(units) for p, units in by_part.items()}, quotas["fact"])
    facts = [(shares[p], [[u] for u in shuffled(by_part[p], seed, f"fact:{p}")])
             for p in sorted(by_part)]

    available = {
        "fact": sum(len(units) for units in by_part.values()),
        "definition": len(definitions),
        "clause_selection": len(pairs),
        "prescription": len(pairs),
        "exception": len(with_exception),
        "table": len(tables),
    }
    print("candidates: " + ", ".join(f"{t} {available[t]}" for t in QUOTAS), flush=True)

    groq = Groq(read_key(), args.output / "cache")
    builder = Builder(groq, os.environ.get("GROQ_MODEL", GENERATOR_MODEL),
                      os.environ.get("GROQ_JUDGE_MODEL", JUDGE_MODEL), args.oversample)

    # 2.101 alone has a third of all definitions, do not let it have more than half
    max_2_101 = quotas["definition"] // 2

    def room_for_2_101(candidate):
        if candidate[0]["section"]["section_number"] != "2.101":
            return True
        have = sum(1 for i in builder.accepted if i["question_type"] == "definition"
                   and i["relevant"][0]["section_number"] == "2.101")
        return have < max_2_101

    # facts last. They are half the set, so if the tokens run out the other types are done.
    work = [
        ("table", [(quotas["table"], [[u] for u in tables])], quotas["table"], None),
        ("definition", [(quotas["definition"], [[u] for u in definitions])],
         quotas["definition"], room_for_2_101),
        ("clause pairs", [(quotas["clause_selection"], pairs)], quotas["clause_selection"], None),
        ("exception", [(quotas["exception"], [[u] for u in exceptions])],
         quotas["exception"], None),
        ("fact", facts, quotas["fact"], None),
    ]
    stopped = None
    advice = "Run the same command again to continue from where it stopped."
    try:
        for name, pools, quota, allowed in work:
            builder.fill(name, pools, quota, random.Random(f"{seed}:{name}:fill"), allowed)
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
    assign_splits(items, seed)
    args.output.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.output / "gold.jsonl",
                [{k: v for k, v in item.items() if k != "_unit"} for item in items])
    write_jsonl(args.output / "rejected.jsonl", builder.rejected)
    write_review(args.output / "review_sample.md", review_sample(items, seed))
    report = build_report(args, builder, groq, available, quotas, stopped)
    (args.output / "gold_report.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")

    splits = report["by_split"]
    print(f"{len(items)} questions ({splits.get('dev', 0)} dev, {splits.get('test', 0)} test), "
          f"{len(builder.rejected)} rejected, {groq.calls} API calls, "
          f"{groq.cache_hits} from cache -> {args.output}")
    if stopped:
        print("The set is incomplete. " + advice)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
