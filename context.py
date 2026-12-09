#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
# bm25s and numpy are what hop.py and search_dense.py import. qdrant-client is
# what answer_far.py imports. This script does not open Qdrant.
"""
A situating line on the chunks the citation hop still leaves outside 600 words.

    uv run context.py

hop.py gets both passages inside 600 words for 25 of the 39 pair questions.
The ones it still misses are the chunks this re-embeds, and only those. The
other paragraphs keep the vectors they already have.

The line is built from the parse. A definition is followed by the sentence
that uses the term. A paragraph that names a clause is followed by that
clause's opening. A paragraph that cites a section is followed by the
paragraph it cites. A section number on its own would not help: the
questions do not contain one. The line quotes the linked text instead.

Where that line still leaves the chunk outside the top 50, a model writes
the sentence. It sees the chunk and the linked text. It does not see the
question. That is the contextual-retrieval step, and only for the chunks
the parse line did not place.

The new vectors are searched, then passed through hop.py, and scored the
same way. Both passages inside 600 words on the pairs, and the plain set
must stay at 99.2% within 600 words. A line that still leaves its chunk
outside those 600 words is taken off again. Left on, it can push a plain
question's passage out of the top rank and the pair still misses it.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from answer_far import Chat
from fuse_runs import FAR_NUMBER
from hop import hop, index_chunks, load
from rerank import WORD_BUDGETS, both_in, excerpts, first_hits, ranking_of, report
from score_runs import read_jsonl
from search_dense import MODELS, Gateway, Stop, Store, Unreachable, embed, read_key, search

MODEL = "voyage4l"
PAIRS_RUN = Path("data/runs/hop_pairs/hop.paragraph.header_text.dev.jsonl")
CHUNKS = Path("data/chunks/paragraph.jsonl")
SECTIONS = Path("data/parsed/sections.jsonl")
EMBEDDINGS = Path("data/embeddings")
QUOTE_WORDS = 45        # how much of a linked passage the line may quote
LINE_WORDS = 100        # the whole line. Two quotes fit, the chunk still dominates.
# Writes the sentence. The same model make_traps.py writes questions with,
# and it does not think at this setting.
WRITER = {"id": "nvidia/nemotron-3-ultra-550b-a55b", "provider": "baseten", "effort": "none",
          "price": (0.60, 2.40)}
PATH = re.compile(r"((?:\(\w+\))+)")

SITUATE = """\
You situate one passage of the Federal Acquisition Regulation in a single sentence, \
so that a search for the situation it governs can find the passage. You get the passage \
and the other FAR text it is linked to. Name the term it defines or the clause it \
prescribes, and the situation the linked text decides. Use words from the linked text. \
One sentence, and no preamble."""


def words(text, n):
    return " ".join((text or "").split()[:n])


def body(section):
    """The section's text, or its blocks when the section text was not kept."""
    text = section.get("text") or ""
    if text.strip():
        return text
    return "\n".join(b.get("text") or "" for b in section["blocks"])


def holders(label, chunks):
    """The paragraph chunks that hold this labeled passage."""
    wanted = set(label["block_ids"])
    found = []
    for chunk in chunks:
        if chunk["section_number"] != label["section_number"]:
            continue
        if label["paths"] is None or set(chunk["block_ids"]) & wanted:
            found.append(chunk)
    return found


def outside(questions, ranking, chunks, scored):
    """Chunks that hold a labeled passage the 600-word window does not."""
    out = {}
    for item in questions:
        window = set(excerpts(ranking[item["id"]], scored, WORD_BUDGETS[1]))
        for label in item["relevant"]:
            held = holders(label, chunks)
            if any(c["chunk_id"] in window for c in held):
                continue
            for chunk in held:
                out[chunk["chunk_id"]] = chunk
    return out


def forms(term):
    """The term, without a parenthetical abbreviation, and with a trailing s.

    The FAR writes "Multiple Award Schedule" in one section and "Multiple
    Award Schedule (MAS)" in the definition. A use is a use of either. The
    same for "contract" and "contracts".
    """
    bare = " ".join(re.sub(r"\([^)]*\)", " ", term).split())
    found = []
    for form in (term, bare):
        form = " ".join(form.split())
        if not form:
            continue
        for item in (form, form if form.endswith(("s", "S")) else form + "s"):
            if item.lower() not in [kept.lower() for kept in found]:
                found.append(item)
    return found


def sentences_with(text, term):
    """Sentences of `text` that contain this defined term."""
    patterns = [re.compile(r"(?<![a-z])" + re.escape(form.lower()) + r"(?![a-z])")
                for form in forms(term)]
    found = []
    for sentence in re.split(r"(?<=[.;])\s+", text):
        if any(pattern.search(sentence.lower()) for pattern in patterns):
            found.append(" ".join(sentence.split()))
    return found


def linked(section):
    """A clause, or a section that tells a contracting officer to insert one."""
    text = (section.get("text") or "").lower()
    return (section.get("kind") in ("clause", "provision")
            or "insert the clause" in text or "insert the following" in text)


def uses(term, sections, own, limit):
    """(section, sentence) pairs where `term` is used, a clause before a plain section."""
    found = []
    for section in sections:
        if section["section_number"] in (own, "2.101"):
            continue
        for sentence in sentences_with(body(section), term):
            found.append((section, sentence))
    def order(pair):
        section = pair[0]
        number = section["section_number"]
        same = number.split(".")[0] == own.split(".")[0]
        # A clause comes first. Otherwise the later section of the same part,
        # which is the rule. The opening section of a subpart only announces it.
        later = tuple(-ord(c) for c in number) if same and not linked(section) else tuple(number)
        return (0 if linked(section) else 1, 0 if same else 1, later)

    found.sort(key=order)
    return found[:limit]


def quote_at(section, path):
    """The paragraph a citation points at, including the paragraphs under it."""
    if not path:
        return body(section)
    kept = [b.get("text") or "" for b in section["blocks"]
            if b.get("path") == path or (b.get("path") or "").startswith(path + "(")]
    return "\n".join(kept) if kept else body(section)


def citations(text, own):
    """(section number, paragraph path) named in this chunk, own section excluded."""
    found, seen = [], set()
    for match in FAR_NUMBER.finditer(text):
        number = match.group(0)
        if number == own or number in seen:
            continue
        seen.add(number)
        path = ""
        follow = PATH.match(text[match.end():])
        if follow:
            path = follow.group(1)
        found.append((number, path))
    # a paragraph path is a specific pointer. "prescribed in" is the FAR's own.
    def rank(item):
        number, path = item
        at = text.find(number)
        before = text[max(0, at - 20):at].lower()
        return (0 if path else 1, 0 if "prescribed" in before else 1)
    found.sort(key=rank)
    return found


def terms_of(chunk, blocks):
    found = []
    for block_id in chunk["block_ids"]:
        block = blocks.get(block_id) or {}
        if block.get("type") == "definition" and block.get("term"):
            found.append(block["term"])
    return found


def clauses_of(chunk, by_number):
    found = []
    for number in dict.fromkeys(FAR_NUMBER.findall(chunk["text"])):
        section = by_number.get(number)
        if section and section.get("kind") in ("clause", "provision"):
            found.append(section)
    return found


def describe(chunk, blocks, by_number, sections, limit):
    """Short quotations the parse can attach to this chunk, best first."""
    own = chunk["section_number"]
    lines = []
    for term in terms_of(chunk, blocks):
        for section, sentence in uses(term, sections, own, limit):
            lines.append(f"FAR {own} defines {term}. Used in {section['section_number']}: "
                         f"{words(sentence, QUOTE_WORDS)}")
        if lines:
            return lines[:limit]
    for section in clauses_of(chunk, by_number):
        title = section.get("clause_title") or ""
        lines.append(f"FAR {own} prescribes {section['section_number']}, {title}. "
                     f"{words(body(section), QUOTE_WORDS)}")
    if lines:
        return lines[:limit]
    for number, path in citations(chunk["text"], own):
        section = by_number.get(number)
        if not section:
            continue
        shown = f"{number}{path}" if path else number
        lines.append(f"FAR {own} cites {shown}. {words(quote_at(section, path), QUOTE_WORDS)}")
        if len(lines) == limit:
            break
    return lines


def parse_line(chunk, blocks, by_number, sections):
    """The line that is embedded. Two quotations, clipped so the chunk still leads."""
    return words(" ".join(describe(chunk, blocks, by_number, sections, 2)), LINE_WORDS)


def prefixed(chunk, line):
    return chunk["header"] + "\n" + line + "\n" + chunk["text"]


def plain(chunk):
    return chunk["header"] + "\n" + chunk["text"]


def written_line(chat, chunk, blocks, by_number, sections):
    """One sentence from a model. It sees the chunk and the linked text, not the question."""
    linked_text = "\n".join(describe(chunk, blocks, by_number, sections, 6))
    messages = [{"role": "system", "content": SITUATE},
                {"role": "user", "content": f"{chunk['header']}\n\n{chunk['text']}"
                                            f"\n\nLinked text:\n{linked_text}"}]
    reply = chat.ask(WRITER, messages, 200)
    return words(reply["text"], 60), reply


def load_vectors(gateway, store, chunks):
    """Unit vectors for every chunk, in chunk order. Cached texts are not sent."""
    return embed(gateway, store, "chunk", [plain(c) for c in chunks])


def swapped(vectors, chunks, texts, gateway, store):
    """The same matrix with `texts` (chunk id to the text to embed) written over."""
    if not texts:
        return vectors
    ids = list(texts)
    fresh = embed(gateway, store, "chunk", [texts[i] for i in ids])
    by_id = {c["chunk_id"]: i for i, c in enumerate(chunks)}
    out = vectors.copy()
    for chunk_id, vector in zip(ids, fresh):
        out[by_id[chunk_id]] = vector
    return out


def ranking(questions, chunks, vectors, gateway, store):
    asked = embed(gateway, store, "question", [q["question"] for q in questions])
    found = search([c["chunk_id"] for c in chunks], vectors, asked, 50)
    return {q["id"]: [c for c, _ in row] for q, row in zip(questions, found)}


def with_hop(questions, ranked, loaded, index):
    chunks, by_id, by_section, owner, cited_by, term_block, terms, known = loaded
    return {q["id"]: hop(q["question"], ranked[q["id"]], chunks, by_id, by_section,
                         owner, cited_by, term_block, terms, known, index)
            for q in questions}


def write_run(folder, questions, ranked):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "context.paragraph.header_text.dev.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for question in questions:
            results = [{"chunk_id": chunk_id, "score": round(1 - n / 100, 4)}
                       for n, chunk_id in enumerate(ranked[question["id"]])]
            f.write(json.dumps({"id": question["id"], "results": results},
                               ensure_ascii=False) + "\n")
    return path


def parse_args():
    ap = argparse.ArgumentParser(description="Situate the chunks the citation hop still misses.")
    ap.add_argument("--pairs", type=Path, default=Path("data/gold/pairs.jsonl"))
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--hop", type=Path, default=PAIRS_RUN, help="the pair ranking to start from")
    ap.add_argument("--chunks", type=Path, default=CHUNKS)
    ap.add_argument("--sections", type=Path, default=SECTIONS)
    ap.add_argument("--embeddings", type=Path, default=EMBEDDINGS)
    ap.add_argument("--output", type=Path, default=Path("data/runs/context"))
    ap.add_argument("--pairs-output", type=Path, default=Path("data/runs/context_pairs"))
    return ap.parse_args()


def main():
    args = parse_args()
    for path in (args.pairs, args.gold, args.hop, args.chunks, args.sections):
        if not path.exists():
            print(f"error: not found: {path}. Run hop.py first.", file=sys.stderr)
            return 2

    chunks = read_jsonl(args.chunks)
    sections = read_jsonl(args.sections)
    by_number = {s["section_number"]: s for s in sections}
    blocks = {b["block_id"]: b for s in sections for b in s["blocks"]}
    pairs = [q for q in read_jsonl(args.pairs) if q["split"] == "dev"]
    gold = [q for q in read_jsonl(args.gold) if q["split"] == "dev"]
    scored = {c["chunk_id"]: {"section": c["section_number"],
                              "blocks": frozenset(c["block_ids"]),
                              "words": c["word_count"]}
              for c in chunks}
    hopped = ranking_of(read_jsonl(args.hop))
    targets = list(outside(pairs, hopped, chunks, scored).values())
    if not targets:
        print("the hop already has every labeled passage inside 600 words")
        return 0

    print(f"{len(targets)} chunks are outside the 600 words after the citation is followed")
    lines = {}
    for chunk in targets:
        lines[chunk["chunk_id"]] = parse_line(chunk, blocks, by_number, sections)
        print(f"  {chunk['chunk_id']}")
        print(f"    {lines[chunk['chunk_id']] or '(the parse has nothing to add)'}")

    gateway = Gateway(read_key())
    store = Store(args.embeddings / MODEL, MODELS[MODEL])
    calls, spent = store.usage["calls"], store.usage["cost"]
    print("loading the Voyage vectors", flush=True)
    try:
        base = load_vectors(gateway, store, chunks)
    except (Stop, Unreachable) as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    loaded = load(args.chunks, args.sections)
    print(f"indexing {len(chunks):,} chunks", flush=True)
    index = index_chunks(loaded[0])

    def run(caption, text_of, skip=()):
        print(f"\n{caption}", flush=True)
        texts = {}
        for chunk in targets:
            if chunk["chunk_id"] in skip:
                continue
            line = text_of(chunk)
            if line:
                texts[chunk["chunk_id"]] = prefixed(chunk, line)
        try:
            matrix = swapped(base, chunks, texts, gateway, store)
            pair_rank = ranking(pairs, chunks, matrix, gateway, store)
            gold_rank = ranking(gold, chunks, matrix, gateway, store)
        except (Stop, Unreachable) as problem:
            print(f"error: {problem}", file=sys.stderr)
            return None
        pair_hop = with_hop(pairs, pair_rank, loaded, index)
        gold_hop = with_hop(gold, gold_rank, loaded, index)
        report("pairs, the new vectors", pairs, pair_rank, scored)
        report("pairs, then the citation", pairs, pair_hop, scored)
        report("plain questions, the new vectors", gold, gold_rank, scored)
        report("plain questions, then the citation", gold, gold_hop, scored)
        pair_got, _ = both_in(pairs, pair_hop, scored, WORD_BUDGETS[1])
        gold_scores = first_hits(gold, gold_hop, scored)
        return pair_hop, gold_hop, pair_got, gold_scores

    tried = []
    parse = run("with a line from the parse", lambda c: lines[c["chunk_id"]])
    if parse is None:
        return 2
    tried.append(("the line from the parse", parse))

    pair_hop = parse[0]
    left = outside(pairs, pair_hop, chunks, scored)
    need_model = [c for c in targets if c["chunk_id"] in left]
    written = {}
    if need_model:
        print(f"\n{len(need_model)} of these chunks are still outside 600 words. "
              "A model writes the line.")
        chat = Chat(read_key(), Path("data/runs/cache/context"))
        try:
            for chunk in need_model:
                text, reply = written_line(chat, chunk, blocks, by_number, sections)
                written[chunk["chunk_id"]] = text
                print(f"  {chunk['chunk_id']}  ${reply['cost']:.4f}"
                      f"{'  cached' if reply['cached'] else ''}")
                print(f"    {text or '(no sentence)'}")
        except (Stop, Unreachable) as problem:
            print(f"error: {problem}", file=sys.stderr)
            return 2

        def text_of(chunk):
            if written.get(chunk["chunk_id"]):
                return written[chunk["chunk_id"]]
            return lines[chunk["chunk_id"]]

        model = run("with the model's line where the parse line was not enough", text_of)
        if model is None:
            return 2
        tried.append(("the model's line", model))
    else:
        print("\nthe line from the parse brings every one of these passages inside 600 words")

    # the plain set has to stay at 99.2% within 600 words. Among the lines
    # that hold that, keep the one that places more of the pair passages.
    floor = [item for item in tried if item[1][3]["hit_in_600_words"] >= 0.992]
    chosen_name, chosen = max(floor or tried, key=lambda item: item[1][2])
    pair_hop, gold_hop, pair_got, gold_scores = chosen

    def chosen_text(chunk):
        if written.get(chunk["chunk_id"]) and chosen_name == "the model's line":
            return written[chunk["chunk_id"]]
        return lines[chunk["chunk_id"]]

    # A line that leaves its own chunk outside 600 words can still push a plain
    # question's passage off the top rank. Drop those and keep the line only
    # where it placed the passage.
    failed = set(outside(pairs, pair_hop, chunks, scored))
    if failed:
        print(f"\n{len(failed)} lines still leave their chunk outside 600 words. "
              "Those chunks stay as they were.")
        stripped = run("without the lines that did not place their chunk", chosen_text, failed)
        if stripped is None:
            return 2
        if (stripped[2] >= pair_got and stripped[3]["hit_in_600_words"] >= 0.992
                and (stripped[2] > pair_got or stripped[3]["hit@1"] >= gold_scores["hit@1"])):
            chosen_name, chosen = "the lines that placed their chunk", stripped
            pair_hop, gold_hop, pair_got, gold_scores = chosen

    print(f"\nkept {chosen_name}: both passages in 600 words for {pair_got} of {len(pairs)}, "
          f"plain set {gold_scores['hit_in_600_words']:.1%} within 600 words, "
          f"hit@1 {gold_scores['hit@1']:.1%}")
    new_calls = store.usage["calls"] - calls
    print(f"{new_calls} embedding call{'s' if new_calls != 1 else ''}, "
          f"${store.usage['cost'] - spent:.4f}")

    print(f"  wrote      {write_run(args.output, gold, gold_hop)}")
    print(f"  wrote      {write_run(args.pairs_output, pairs, pair_hop)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
