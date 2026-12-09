#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3"]
# ///
# bm25s is what search_bm25.py indexes with. numpy comes with it.
"""
Follow the citation in the chunks a question already retrieved.

    uv run hop.py
    uv run hop.py --gold data/gold/pairs.jsonl --runs data/runs/pairs \\
                  --output data/runs/hop_pairs

The reranker reorders the top 50 and cannot bring in a passage that was
never retrieved. A paragraph of the FAR says which section it rests on, and
a definition says the term it is defining. This reads both off the parse and
fetches that chunk.

From the first two chunks of the ranking it takes the section numbers they
cite, and the longest defined term they use. Short words like "contract"
match half the FAR, so a term has to be at least a few words. The chunk
fetched for a cited section is the one BM25 ranks first for the question,
or, failing that, the paragraph of that
section that names the section the citation was read in. A term brings the
chunk that defines it.

Those chunks go in after the first 250 words of the ranking. The passage
the retriever already put at the top stays inside the 600 words, and the
fetched chunk uses the room that is left.

Writes hop.paragraph.header_text.<split>.jsonl in the format score_runs.py
reads. Nothing is sent to an API.
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import bm25s

from rerank import RUN_NAME, TOP, report, ranking_of
from score_runs import read_jsonl
from search_bm25 import tokens

HEAD_WORDS = 250        # the ranking is kept intact up to here, then the fetched chunks
FROM_CHUNKS = 2         # how many of the best chunks are read for citations and terms
REFS_KEPT = 2           # cited sections followed per question
DEFINITIONS = 1         # defined terms followed per question
MIN_TERM = 12           # characters. Shorter terms are in too many chunks to be a lead.
SECTION_NUMBER = re.compile(r"\d+\.\d+")


def load(chunks_path, sections_path):
    """The paragraph chunks, and the two maps the hop reads off the parse."""
    chunks = read_jsonl(chunks_path)
    by_id = {c["chunk_id"]: c for c in chunks}
    by_section = defaultdict(list)
    owner = defaultdict(list)       # block id -> chunk ids that contain it
    for chunk in chunks:
        by_section[chunk["section_number"]].append(chunk["chunk_id"])
        for block_id in chunk["block_ids"]:
            owner[block_id].append(chunk["chunk_id"])

    cited_by = {}                   # block id -> section numbers that block points at
    term_block = defaultdict(list)  # defined term, lower case -> block ids, in FAR order
    known = set()
    for section in read_jsonl(sections_path):
        known.add(section["section_number"])
        for block in section["blocks"]:
            cited_by[block["block_id"]] = [
                ref.split()[0] for ref in block.get("cross_refs") or []
                if SECTION_NUMBER.match(ref)]
            if block["type"] == "definition" and block.get("term"):
                term_block[block["term"].lower()].append(block["block_id"])
    # the longest term first, so "contracting officer" wins over "officer"
    # the longest term first, so "contracting officer" is seen before "officer"
    terms = sorted((t for t in term_block if len(t) >= MIN_TERM), key=len, reverse=True)
    return chunks, by_id, by_section, owner, cited_by, term_block, terms, known


def index_chunks(chunks):
    """BM25 over the header and the text, the same tokenizer as search_bm25.py."""
    index = bm25s.BM25(method="lucene")
    index.index([tokens(c["header"] + "\n" + c["text"]) for c in chunks], show_progress=False)
    return index


def best_of(index, chunks, question, section_ids, mentioned):
    """One chunk of this section.

    The one BM25 ranks highest for the question, when the question shares
    words with it. Otherwise the paragraph that names the section the
    citation came from, which is how a prescription points back at its clause.
    """
    if not section_ids:
        return None
    wanted = set(section_ids)
    query = tokens(question)
    if query:
        found, scores = index.retrieve([query], k=min(100, len(chunks)), show_progress=False)
        for i, score in zip(found[0].tolist(), scores[0].tolist()):
            if score <= 0:
                break
            if chunks[i]["chunk_id"] in wanted:
                return chunks[i]["chunk_id"]
    for chunk in chunks:
        if chunk["chunk_id"] in wanted and mentioned and mentioned in chunk["text"]:
            return chunk["chunk_id"]
    return None


def leads(chunk_ids, by_id, cited_by, known):
    """(section number, the section the citation was read in), own section excluded."""
    found = []
    seen = set()
    for chunk_id in chunk_ids:
        chunk = by_id[chunk_id]
        for block_id in chunk["block_ids"]:
            for number in cited_by.get(block_id, []):
                if number != chunk["section_number"] and number in known and number not in seen:
                    seen.add(number)
                    found.append((number, chunk["section_number"]))
    return found


def defined_in(text, terms):
    """The longest defined term that appears in this text, or none."""
    lowered = text.lower()
    for term in terms:
        if re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", lowered):
            return term
    return None


_READY = None


def prepare(chunks_path=Path("data/chunks/paragraph.jsonl"),
            sections_path=Path("data/parsed/sections.jsonl")):
    """The parse maps and the BM25 index, built once per process."""
    global _READY
    if _READY is None:
        loaded = load(chunks_path, sections_path)
        _READY = (loaded, index_chunks(loaded[0]))
    return _READY


def apply(question, chunk_ids):
    """The ranking with the cited section and the defined term fetched in.

    This is what retrieve() in search_qdrant.py calls. The same function as
    hop(), with the parse and the index kept from the first call.
    """
    loaded, index = prepare()
    chunks, by_id, by_section, owner, cited_by, term_block, terms, known = loaded
    return hop(question, chunk_ids, chunks, by_id, by_section, owner, cited_by,
               term_block, terms, known, index)


def hop(question, chunk_ids, chunks, by_id, by_section, owner, cited_by, term_block,
        terms, known, index):
    """The ranking with the fetched chunks placed after the first 250 words."""
    head = chunk_ids[:FROM_CHUNKS]
    extra = []
    for number, came_from in leads(head, by_id, cited_by, known)[:REFS_KEPT]:
        picked = best_of(index, chunks, question, by_section[number], came_from)
        if picked:
            extra.append(picked)
    text = " ".join(by_id[c]["text"] for c in head)
    term = defined_in(text, terms)
    if term:
        block_id = term_block[term][0]
        extra += owner[block_id][:1]

    kept, used = [], 0
    for chunk_id in chunk_ids:
        if used >= HEAD_WORDS and kept:
            break
        kept.append(chunk_id)
        used += by_id[chunk_id]["word_count"]

    seen, merged = set(), []
    for chunk_id in kept + extra + chunk_ids:
        if chunk_id not in seen:
            seen.add(chunk_id)
            merged.append(chunk_id)
    return merged[:TOP]


def parse_args():
    ap = argparse.ArgumentParser(description="Fetch the section a retrieved chunk cites.")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--runs", type=Path, default=Path("data/runs"))
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks/paragraph.jsonl"))
    ap.add_argument("--sections", type=Path, default=Path("data/parsed/sections.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/runs/hop"))
    ap.add_argument("--split", choices=("dev", "test"), default="dev")
    return ap.parse_args()


def main():
    args = parse_args()
    source = args.runs / f"{RUN_NAME}.{args.split}.jsonl"
    for path in (args.gold, source, args.chunks, args.sections):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    if args.split == "test":
        print("warning: these are the test questions. Use them for final numbers only, "
              "all tuning belongs on dev.", file=sys.stderr)

    questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
    lines = read_jsonl(source)
    before = ranking_of(lines)
    missing = [q["id"] for q in questions if q["id"] not in before]
    if missing:
        print(f"error: {source.name} has no ranking for {missing[0]} and "
              f"{len(missing) - 1} more", file=sys.stderr)
        return 2

    chunks, by_id, by_section, owner, cited_by, term_block, terms, known = load(
        args.chunks, args.sections)
    print(f"indexing {len(chunks):,} chunks", flush=True)
    index = index_chunks(chunks)
    # the scorer wants "section", "blocks" and "words". The chunk file names them differently.
    scored = {c["chunk_id"]: {"section": c["section_number"],
                              "blocks": frozenset(c["block_ids"]),
                              "words": c["word_count"]}
              for c in chunks}

    print(f"{len(questions)} {args.split} questions, {source.name}")
    report("before", questions, before, scored)
    after = {q["id"]: hop(q["question"], before[q["id"]], chunks, by_id, by_section,
                          owner, cited_by, term_block, terms, known, index)
             for q in questions}
    report("with the citation followed", questions, after, scored)

    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / f"hop.paragraph.header_text.{args.split}.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for question in questions:
            results = [{"chunk_id": chunk_id, "score": round(1 - n / 100, 4)}
                       for n, chunk_id in enumerate(after[question["id"]])]
            f.write(json.dumps({"id": question["id"], "results": results},
                               ensure_ascii=False) + "\n")
    print(f"  wrote      {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
