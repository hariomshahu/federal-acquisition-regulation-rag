#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
Cut the parsed FAR into chunks for retrieval, in three different ways.

    uv run chunk_far.py                      all three strategies
    uv run chunk_far.py --strategy merged    just one of them

Reads data/parsed/sections.jsonl and writes into data/chunks/:

    paragraph.jsonl    one chunk per top-level paragraph with what is nested under it
    merged.jsonl       the same, with short neighbours joined up to about 200 words
    section.jsonl      a short section as one chunk, a long one as in paragraph
    chunk_report.json  sizes, integrity checks, and where the gold passages end up

Nothing is embedded or indexed here. The three files are there to be compared
with the gold question set in the next step, and one of them gets picked then.

A chunk never crosses a section and never goes over 300 words. A top-level
paragraph that is longer is cut between its sub-paragraphs, and the pieces
get the lead-in ("(a) The contracting officer shall-") on top again, because
"(3) Notify the offeror" means little without it. Text that is repeated like
this is listed under context_block_ids and not under block_ids, so it does
not count as a hit when a retriever is scored against the gold set.

The section title is not put into the text. It goes in a separate "header"
field, and whoever indexes the chunks decides whether to prepend it.
"""

import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

STRATEGIES = ("paragraph", "merged", "section")

MAX_WORDS = 300        # no chunk is longer than this
MERGE_WORDS = 200      # "merged" joins neighbours up to this
LEAD_IN_WORDS = 80     # lead-ins are repeated over the pieces below them up to this
SMALL = 20             # chunks under this get counted in the report

# These never start a chunk, they stay with the text before them.
ATTACHED = ("table", "figure", "clause_heading", "end_marker")

# A sentence ends at ". ", "; " or ": " before a capital or a bracket. The
# lower-case letter in front keeps "U.S. Government" in one piece.
SENTENCE_END = re.compile(r"(?<=[a-z0-9)\]\"”][.;:])\s+(?=[A-Z(\"“])")


def words(text):
    return len(text.split())


def squash(text):
    return re.sub(r"\s+", "", text)


def level(block):
    # text that is not in a list has no depth, it sits above (a), (b), ...
    return block["depth"] or 0


def whole(block):
    return {"block": block, "text": block["text"], "own": block["text"],
            "words": block["word_count"], "part": None}


def draft(context, pieces):
    """A chunk in the making: its own pieces, and the lead-ins repeated above them."""
    return {"context": list(context), "pieces": list(pieces), "split": False}


def draft_words(d):
    return sum(b["word_count"] for b in d["context"]) + sum(p["words"] for p in d["pieces"])


def top_level_groups(blocks):
    """The blocks of a section, grouped into its top-level paragraphs.

    A group starts at a depth 1 paragraph or at text that is not in a list, and
    holds everything nested under it. A new one also starts where an alternate
    begins. Tables, figures, the clause title line and "(End of clause)" stay
    with what came before. A heading on a line of its own ("Recitals") goes
    with the paragraph after it.
    """
    groups, after_heading = [], False
    for b in blocks:
        new_alternate = bool(groups) and b["alternate"] != groups[-1][-1]["alternate"]
        starts = b["type"] not in ATTACHED and level(b) <= 1
        if not groups or new_alternate or (starts and not after_heading):
            groups.append([])
        groups[-1].append(b)
        after_heading = b["type"] == "heading"
    return groups


def lead_ins(group):
    """For each block of a group, the paragraphs above it that a piece starting there repeats.

    Nearest first, for as long as they add up to LEAD_IN_WORDS or less. So
    (a)(2)(iii) gets "(a) ..." and "(2) ..." on top when both are short, only
    "(2) ..." when together they are not, and nothing when "(2) ..." itself is
    long. Tables get nothing: the paragraph in front of a table is often not
    about it (the one before Table 15-2 is the end of a list of clauses).
    """
    lead, above = {}, []        # above = the paragraphs that are still open
    for b in group:
        if b["type"] in ATTACHED:
            lead[b["block_id"]] = []
            continue
        while above and level(above[-1]) >= level(b):
            above.pop()
        chain, total = [], 0
        for parent in reversed(above):
            total += parent["word_count"]
            if total > LEAD_IN_WORDS:
                break
            chain.insert(0, parent)
        lead[b["block_id"]] = chain
        above.append(b)
    return lead


def even_runs(sizes, room):
    """Cut a row of sizes into consecutive runs of at most `room`, about equal in total.

    Returns (start, end) index pairs. A size over `room` gets a run to itself.
    Filling every run to the brim would leave a scrap at the end (290 + 25
    words), so a run is closed once it is nearer to the average than it would
    be with the next size added. It is not closed when all that is left still
    fits into it.
    """
    left = sum(sizes)
    target = left / max(1, math.ceil(left / room))
    runs, start, total = [], 0, 0
    for i, size in enumerate(sizes):
        full = total + size > room or total + size / 2 > target
        if i > start and full and total + left > room:
            runs.append((start, i))
            start, total = i, 0
        total += size
        left -= size
    runs.append((start, len(sizes)))
    return runs


def sub_units(blocks):
    """The blocks under a paragraph, cut at the shallowest level among them."""
    top = min((level(b) for b in blocks if b["type"] not in ATTACHED), default=0)
    units = []
    for b in blocks:
        starts = b["type"] not in ATTACHED and level(b) == top
        if starts or not units:
            units.append([])
        units[-1].append(b)
    return units


def sentences(text, room):
    """`text` as it is when it fits in `room` words, otherwise its sentences.

    Used for the five paragraphs over MAX_WORDS and for one row of Table 15-2,
    whose cell holds 381 words. A sentence that is still too long would be cut
    between words; in this FAR no sentence is (the longest is 195 words).
    """
    if words(text) <= room:
        return [text]
    out = []
    for sentence in SENTENCE_END.split(text):
        w = sentence.split()
        if len(w) <= room:
            out.append(sentence)
        else:
            out += [" ".join(w[i:i + room]) for i in range(0, len(w), room)]
    return out


def pieces_of(block, room):
    """One block that is too long by itself, cut into pieces of at most `room` words.

    A table is cut between rows, and every piece gets the caption and the
    header rows again. Any other block is cut at sentence ends.

    "text" is what goes into the chunk. "own" leaves out the repeated table
    head, so that all the "own" of a section add up to the section again.
    """
    head, lines, joiner = [], [block["text"]], " "
    if block["type"] == "table":
        lines = block["text"].split("\n")
        n = 2 if block["caption"] else 0                # caption and an empty line
        if block["header_rows"]:
            n += block["header_rows"] + 1               # header rows and the | --- | line
        head, lines, joiner = lines[:n], lines[n:], "\n"
        room -= sum(words(line) for line in head)

    parts = [part for line in lines for part in sentences(line, room)]
    runs = even_runs([words(p) for p in parts], room)
    pieces = []
    for i, (start, end) in enumerate(runs):
        body = joiner.join(parts[start:end])
        text = "\n".join(head + [body])
        pieces.append({"block": block, "text": text, "own": text if i == 0 else body,
                       "words": words(text), "part": (i + 1, len(runs))})
    return pieces


def split_blocks(blocks, lead):
    """Drafts for a paragraph and the blocks under it, none over MAX_WORDS.

    When it does not fit in one chunk it is cut between its sub-paragraphs, and
    a sub-paragraph that is still too long is cut the same way one level down.
    """
    context = lead[blocks[0]["block_id"]]
    room = MAX_WORDS - sum(b["word_count"] for b in context)
    if sum(b["word_count"] for b in blocks) <= room:
        return [draft(context, [whole(b) for b in blocks])]
    if len(blocks) == 1:
        return [draft(context, [piece]) for piece in pieces_of(blocks[0], room)]

    units = [blocks[:1]] + sub_units(blocks[1:])
    # the pieces under the first paragraph carry one more lead-in than it does
    room = MAX_WORDS - max(sum(b["word_count"] for b in lead[u[0]["block_id"]]) for u in units)
    sizes = [sum(b["word_count"] for b in u) for u in units]
    drafts = []
    for start, end in even_runs(sizes, room):
        run = [b for u in units[start:end] for b in u]
        drafts += split_blocks(run, lead)
    return drafts


def fold_lone_lead_ins(drafts):
    """Move a lead-in that ended up alone into the piece after it.

    This happens when "(a) The contractor shall-" is followed by an (1) that
    needs a chunk to itself. The (1) carries a copy of the lead-in anyway, so
    the lead-in as a chunk of five words would only be noise.
    """
    out = []
    for d in drafts:
        if out:
            last = out[-1]
            alone = [p["block"]["block_id"] for p in last["pieces"] if p["part"] is None]
            n = len(last["pieces"])
            if len(alone) == n and [b["block_id"] for b in d["context"][-n:]] == alone:
                out.pop()
                d = draft(d["context"][:-n], last["pieces"] + d["pieces"])
        out.append(d)
    return out


def by_paragraph(section):
    """One chunk per top-level paragraph, with everything nested under it."""
    drafts = []
    for group in top_level_groups(section["blocks"]):
        made = fold_lone_lead_ins(split_blocks(group, lead_ins(group)))
        for d in made:
            d["split"] = len(made) > 1
        drafts += made
    return drafts


def by_merging(section):
    """As by_paragraph, with neighbours joined for as long as they stay within MERGE_WORDS.

    A join does not cross into an alternate, and the pieces of a block that was
    cut stay as they are.
    """
    out = []
    for d in by_paragraph(section):
        last = out[-1] if out else None
        if (last and not d["context"]
                and not any(p["part"] for p in last["pieces"] + d["pieces"])
                and alternate_of(d) == alternate_of(last)
                and draft_words(last) + draft_words(d) <= MERGE_WORDS):
            last["pieces"] += d["pieces"]
            last["split"] = last["split"] or d["split"]
        else:
            out.append(d)
    return out


def by_section(section):
    """The whole section as one chunk when it fits in MAX_WORDS, else as by_paragraph."""
    if section["word_count"] <= MAX_WORDS:
        return [draft([], [whole(b) for b in section["blocks"]])]
    return by_paragraph(section)


CHUNKERS = {"paragraph": by_paragraph, "merged": by_merging, "section": by_section}


def alternate_of(d):
    """The alternate a draft belongs to. None for the basic text, and for a mix of both."""
    names = {p["block"]["alternate"] for p in d["pieces"]}
    return names.pop() if len(names) == 1 else None


def header_for(section, alternate):
    """Where the chunk sits: part, subpart and section, each with its title."""
    parts = [f"Part {section['part']} {section['part_title']}"]
    if section["subpart"]:
        parts.append(f"Subpart {section['subpart']} {section['subpart_title']}")
    parts.append(f"{section['section_number']} {section['section_title']}".rstrip("."))
    if alternate:
        parts.append(alternate)
    return " > ".join(parts)


def make_chunk(strategy, section, number, d):
    blocks = [p["block"] for p in d["pieces"]]
    alternate = alternate_of(d)
    text = "\n\n".join([b["text"] for b in d["context"]] + [p["text"] for p in d["pieces"]])
    paths = []
    for b in blocks:
        if b["path"] and b["path"] not in paths:
            paths.append(b["path"])
    return {
        "chunk_id": f"{strategy}:{section['section_number']}:{number}",
        "strategy": strategy,
        "section_number": section["section_number"],
        "section_id": section["section_id"],
        "part": section["part"],
        "kind": section["kind"],
        "alternate": alternate,
        "url": section["url"],
        "header": header_for(section, alternate),
        "text": text,
        "word_count": words(text),
        "paths": paths,
        "block_ids": [b["block_id"] for b in blocks],
        "context_block_ids": [b["block_id"] for b in d["context"]],
        "partial": any(p["part"] for p in d["pieces"]),
        # for the checks only, taken out again before writing
        "_pieces": d["pieces"],
        "_split": d["split"],
    }


def check_section(section, chunks, checks):
    """The three things that must hold for the chunks of a section."""
    number = section["section_number"]

    # every block in exactly one chunk, or cut into pieces 1..n with none missing
    held = defaultdict(list)
    for c in chunks:
        for p in c["_pieces"]:
            held[p["block"]["block_id"]].append(p["part"])
        if set(c["context_block_ids"]) & set(c["block_ids"]):
            checks["blocks_not_owned_once"].append(c["chunk_id"])
    for b in section["blocks"]:
        parts = held.pop(b["block_id"], [])
        if parts != [None] and (not parts or parts != [(i + 1, len(parts))
                                                       for i in range(len(parts))]):
            checks["blocks_not_owned_once"].append(b["block_id"])
    checks["blocks_not_owned_once"] += list(held)       # not a block of this section

    # leaving the repeats out, the chunks add up to the section again
    own = "".join(p["own"] for c in chunks for p in c["_pieces"])
    if squash(own) != squash(section["text"]):
        checks["text_conservation_failures"].append(number)

    for c in chunks:
        if c["word_count"] > MAX_WORDS:
            checks["over_max_words"].append({"chunk_id": c["chunk_id"],
                                             "word_count": c["word_count"]})


def distribution(values):
    ordered = sorted(values)
    n = len(ordered)

    def pct(p):
        return ordered[min(n - 1, int(n * p))]

    return {
        "count": n,
        "total": sum(ordered),
        "mean": round(statistics.fmean(ordered), 1),
        "median": pct(0.50),
        "p90": pct(0.90),
        "p99": pct(0.99),
        "max": ordered[-1],
    }


def gold_coverage(chunks, gold):
    """Where the labeled passage of each gold question ends up.

    "in_one_chunk": one chunk holds all of the passage, so one retrieved chunk
    can be a full hit. "exactly_one_chunk": that chunk holds nothing else.
    """
    holders = defaultdict(set)
    for i, c in enumerate(chunks):
        for block_id in c["block_ids"]:
            holders[block_id].add(i)

    missing, sizes = [], []
    by_type = defaultdict(Counter)
    for item in gold:
        counts = by_type[item["question_type"]]
        counts["passages"] += 1
        ids = item["relevant"][0]["block_ids"]
        if any(b not in holders for b in ids):
            missing.append(item["id"])
            continue
        found = set().union(*(holders[b] for b in ids))
        sizes += [chunks[i]["word_count"] for i in found]
        if len(found) == 1:
            counts["in_one_chunk"] += 1
            c = chunks[found.pop()]
            if set(c["block_ids"]) == set(ids) and not c["partial"]:
                counts["exactly_one_chunk"] += 1

    keys = ("passages", "in_one_chunk", "exactly_one_chunk")
    return {
        **{k: sum(c[k] for c in by_type.values()) for k in keys},
        "block_ids_not_found": missing,
        # the bigger the chunks that hold the answers, the easier a hit is to get
        "median_words_of_holding_chunk": statistics.median(sizes) if sizes else None,
        "by_type": {t: {k: c[k] for k in keys} for t, c in by_type.items()},
    }


def summarize(chunks, source_words, checks, gold):
    sizes = [c["word_count"] for c in chunks]
    cut = {}                    # blocks that were cut inside, by id
    for c in chunks:
        for p in c["_pieces"]:
            if p["part"]:
                cut[p["block"]["block_id"]] = p["block"]["type"]
    summary = {
        "chunks": len(chunks),
        "words": distribution(sizes),
        # lead-ins and table heads that appear more than once
        "repeated_words": sum(sizes) - source_words,
        "under_20_words": sum(1 for n in sizes if n < SMALL),
        "one_chunk_sections": sum(1 for n in Counter(
            c["section_number"] for c in chunks).values() if n == 1),
        "splits": {
            "chunks_from_split_paragraphs": sum(1 for c in chunks if c["_split"]),
            "chunks_with_lead_in": sum(1 for c in chunks if c["context_block_ids"]),
            "blocks_cut_inside": dict(Counter(cut.values())),
        },
        "checks": checks,
    }
    if gold:
        summary["gold"] = gold_coverage(chunks, gold)
    return summary


def print_summary(name, s):
    d, splits = s["words"], s["splits"]
    print(f"  {name:<10} {s['chunks']:>6} chunks  median={d['median']:<4} p90={d['p90']:<4} "
          f"p99={d['p99']:<4} max={d['max']:<4} under {SMALL} words={s['under_20_words']}")
    print(f"  {'':<10} {splits['chunks_from_split_paragraphs']} pieces of split paragraphs, "
          f"{splits['chunks_with_lead_in']} with a repeated lead-in, "
          f"{sum(splits['blocks_cut_inside'].values())} blocks cut inside")
    if "gold" in s:
        g = s["gold"]
        print(f"  {'':<10} gold: {g['in_one_chunk']} of {g['passages']} passages in one chunk, "
              f"{g['exactly_one_chunk']} are exactly one chunk, "
              f"{len(g['block_ids_not_found'])} not found")
    checks = s["checks"]
    print(f"  {'':<10} checks: blocks not owned once={len(checks['blocks_not_owned_once'])}, "
          f"conservation failures={len(checks['text_conservation_failures'])}, "
          f"over {MAX_WORDS} words={len(checks['over_max_words'])}")


def read_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def parse_args():
    ap = argparse.ArgumentParser(description="Cut the parsed FAR into chunks.")
    ap.add_argument("--input", type=Path, default=Path("data/parsed/sections.jsonl"),
                    help="sections.jsonl from parse_far.py")
    ap.add_argument("--output", type=Path, default=Path("data/chunks"), help="output folder")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"),
                    help="gold questions, only used to count where their passages end up")
    ap.add_argument("--strategy", choices=STRATEGIES, help="run one strategy (default: all)")
    return ap.parse_args()


def main():
    args = parse_args()
    if not args.input.is_file():
        print(f"error: input file not found: {args.input}", file=sys.stderr)
        return 2

    everything = read_jsonl(args.input)
    sections = [s for s in everything if s["blocks"]]       # the rest have no text
    gold = read_jsonl(args.gold) if args.gold.is_file() else []
    source_words = sum(s["word_count"] for s in sections)
    groups = [sum(b["word_count"] for b in g)
              for s in sections for g in top_level_groups(s["blocks"])]

    args.output.mkdir(parents=True, exist_ok=True)
    print(f"FAR {sections[0]['fac_number']}: {len(sections)} sections with text, "
          f"{sum(len(s['blocks']) for s in sections)} blocks, {source_words} words")

    results, failed = {}, False
    for name in [args.strategy] if args.strategy else STRATEGIES:
        chunks = []
        checks = {"blocks_not_owned_once": [], "text_conservation_failures": [],
                  "over_max_words": []}
        for section in sections:
            made = [make_chunk(name, section, i + 1, d)
                    for i, d in enumerate(CHUNKERS[name](section))]
            check_section(section, made, checks)
            chunks += made

        with (args.output / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for c in chunks:
                record = {k: v for k, v in c.items() if not k.startswith("_")}
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

        results[name] = summarize(chunks, source_words, checks, gold)
        print_summary(name, results[name])
        failed = failed or any(checks.values())

    # a run of one strategy keeps what the report says about the other two
    report_path = args.output / "chunk_report.json"
    if args.strategy and report_path.is_file():
        old = json.loads(report_path.read_text(encoding="utf-8")).get("strategies", {})
        results = {n: results.get(n) or old[n] for n in STRATEGIES if n in results or n in old}

    report = {
        "fac_number": sections[0]["fac_number"],
        "effective_date": sections[0]["effective_date"],
        "settings": {"max_words": MAX_WORDS, "merge_words": MERGE_WORDS,
                     "lead_in_words": LEAD_IN_WORDS},
        "source": {
            "sections_with_text": len(sections),
            "sections_without_text": len(everything) - len(sections),
            "blocks": sum(len(s["blocks"]) for s in sections),
            "words": source_words,
            "top_level_paragraphs": len(groups),
            "top_level_paragraphs_over_max_words": sum(1 for n in groups if n > MAX_WORDS),
            "sections_within_max_words": sum(1 for s in sections
                                             if s["word_count"] <= MAX_WORDS),
        },
        "gold_questions": len(gold),
        "strategies": results,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  wrote      {args.output}/{{{','.join(results)}}}.jsonl, chunk_report.json")

    if failed:
        print("  FAILED integrity checks; see chunk_report.json", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
