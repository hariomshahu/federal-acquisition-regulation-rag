# FAR RAG System
A retrieval pipeline over the Federal Acquisition Regulation

## Parsing the FAR

Source: [acquisition.gov/browse/index/far](https://www.acquisition.gov/browse/index/far), FAC 2026-01, effective 03/13/2026.

### Steps

1. Download "Full FAR" as HTML (`FARHTML.zip`) and as Word (`FAR.docx`).
2. Unzip the HTML, which creates `dita_html/`:
   ```bash
   unzip -q FARHTML.zip
   ```
3. The HTML zip ships an empty `Graphics/` folder, so copy the nine figures from the Word file:
   ```bash
   unzip -j -o -q FAR.docx 'word/media/Graphics/*' -d dita_html/Graphics
   ```
4. Parse:
   ```bash
   uv run parse_far.py --input dita_html --output data/parsed
   ```

### Output

| File | Contents |
| --- | --- |
| `data/parsed/sections.jsonl` | One record per FAR section: metadata, full text, and ordered blocks |
| `data/parsed/hierarchy.json` | Subchapter > part > subpart > section tree |
| `data/parsed/parse_report.json` | Counts, integrity checks, warnings, size statistics |

The parser does not chunk. Each section keeps its paragraphs, definitions, tables and figures as separate blocks with their depth and paragraph path (for example `(a)(1)(ii)`), so any chunking strategy can be applied later without re-parsing.

### Results

| Measure | Value |
| --- | --- |
| HTML files read | 3,893 |
| Sections | 3,496 (3,114 with text, 382 empty or reserved) |
| Hierarchy | 8 subchapters, 53 parts, 319 subparts |
| Clauses / provisions (part 52) | 468 / 142 |
| Clause alternates | 204 |
| Blocks | 31,420 |
| Definitions | 1,485 in 269 sections |
| Tables / figures | 88 / 9 |
| Cross-references | 6,351, all resolved |
| Total words | 930,528 |

Words per unit (sections with text):

| Unit | Count | Median | 90th pct | 99th pct | Max |
| --- | --- | --- | --- | --- | --- |
| Section | 3,114 | 152 | 646 | 2,326 | 15,120 |
| Top-level paragraph with its sub-paragraphs | 14,059 | 38 | 141 | 482 | 3,916 |
| Single block | 31,420 | 21 | 65 | 139 | 3,606 |

The largest section is `2.101` (Definitions). The four blocks over 500 words are all tables; the largest is Table 15-2 in `15.408`.

### Integrity checks
- No text lost or duplicated: every character of every section body lands in exactly one block.
- Every section links to a parent, and every cross-reference points to a known section, subpart or part.
- All nine figures have an image file and a transcription.

## Notes on the source data
- **Figures.** The nine images (five formulas, four numbering illustrations) are transcribed by hand in `figure_text.json`. Figure blocks are flagged `transcribed: true` so they can be told apart from verbatim regulation text.
- **Misnamed file.** `42.200.html` in the download contains section 40.200. The parser takes section numbers from the page heading, not the filename.
- **Clause or provision.** The HTML class is unreliable, so the parser decides from the text: the "insert the following ..." sentence first, then the "(End of ...)" line. In 15 entries those two disagree in the FAR itself; they are listed in the report under `clause_kind_conflicts`.
- **List-level warnings.** 18 paragraphs in three entries (`52.230-7`, `52.232-38`, `52.247-64`) have list levels that do not chain in the source HTML. The text is intact; they are listed under `warnings` in the report.
- **Whitespace.** Text is verbatim apart from whitespace: runs are collapsed, and stray spaces around punctuation in the HTML (`3.202 , insert`) are removed.

## Gold question set

495 questions for evaluating retrieval. Each one is labeled with the FAR section and paragraphs that answer it.

The set is built from `data/parsed/sections.jsonl` only. No index or embedding model is involved, so it is not biased towards whichever retriever gets tested first.

### Steps

1. Put a [Groq](https://console.groq.com) API key in `.env`:
   ```
   GROQ_API_KEY=...
   ```
2. Build:
   ```bash
   uv run make_gold.py
   ```

One run will not finish on Groq's free tier. A full build takes about 460,000 tokens of `gpt-oss-120b`, and the free tier allows 200,000 per model per day. When the limit hits, the script saves what it has and exits with status 2. Swap in a key from another account (or wait a day) and run the same command again. Every reply is cached in `data/gold/cache/`, so it picks up where it stopped.

To start from zero, delete `data/gold/cache/`.

### How a question is made

The passage is chosen first and the question is written for it afterwards, so the label never comes from a model.

1. The script picks a passage: a paragraph, a definition, a table, a clause, or the paragraph that prescribes a clause.
2. `openai/gpt-oss-120b` writes one question for it and quotes the words in the passage that answer it. It is shown the part, subpart and section titles, but no numbers.
3. The question is thrown out if any of these is true:
   - it mentions a FAR number
   - it refers to its own passage ("under this clause")
   - it copies eight content words in a row from the passage
   - it nearly repeats a question that was already accepted
   - the quote is not in the passage
4. `qwen/qwen3.8-27b` gets the question and the passage, and has to agree that the passage alone answers it. The judge is a different model on purpose, so no model grades its own question.

### Output

| File | Contents |
| --- | --- |
| `data/gold/gold.jsonl` | The questions |
| `data/gold/rejected.jsonl` | Every dropped candidate, with the reason |
| `data/gold/gold_report.json` | Counts by type, part, split and rejection reason |
| `data/gold/review_sample.md` | 40 dev questions next to their passage, for checking by hand |
| `data/gold/cache/` | Raw API replies (not in git) |

### Results

| Type | Passage | Candidates | Tried | Accepted | Dev | Test |
| --- | --- | --- | --- | --- | --- | --- |
| `fact` | Top-level paragraph with its sub-paragraphs, 40 to 250 words | 5,139 | 313 | 250 | 200 | 50 |
| `definition` | A term the FAR defines in one section only | 579 | 85 | 80 | 64 | 16 |
| `clause_selection` | Opening of a part 52 clause or provision | 421 | 80 | 48 | 38 | 10 |
| `prescription` | The paragraph that says when to use that clause | 421 | 61 | 48 | 38 | 10 |
| `exception` | A `fact` paragraph with "except", "unless" or "does not apply" | 1,061 | 64 | 39 | 31 | 8 |
| `table` | A table of 40 to 750 words | 46 | 39 | 30 | 24 | 6 |
| Total | | | 642 | 495 | 395 | 100 |

"Candidates" are all the passages that qualify for a type. "Tried" are the ones that were sent to the model.

All 51 parts with text have at least one question. Part 52 has the most (117), and 25 of the 80 definitions come from section 2.101.

147 candidates were dropped:

| Reason | Count |
| --- | --- |
| Quote not found in the passage | 53 |
| Question copies the passage | 23 |
| Judge said the passage does not answer it | 19 |
| FAR number in the question | 17 |
| Other half of a clause pair was dropped | 13 |
| Model found nothing to ask | 12 |
| Question points at its passage | 10 |

### Item format

```json
{
  "id": "fact-22.503-5e7ae23b",
  "question": "When must an agency require a project labor agreement for an IDIQ contract order?",
  "question_type": "fact",
  "split": "dev",
  "relevant": [{
    "section_number": "22.503",
    "section_id": "FAR_22_503",
    "paths": ["(d)"],
    "block_ids": ["FAR_22_503__d1368e84"],
    "role": "primary"
  }],
  "answer_span": "For an order at or above $35 million an agency shall require the use of a project labor agreement unless an exception applies",
  "cited": ["22.504", "22.505"],
  "fac_number": "2026-01",
  "effective_date": "2026-03-13"
}
```

- `relevant` points into `sections.jsonl`. `block_ids` are the blocks of the passage and `paths` are their paragraph paths. Both stay valid however the text is chunked later.
- `answer_span` is the model's quote, as it appears in the passage.
- `cited` is the sections the passage cross-references. It is there for information and is not part of the label.

### Scoring a retriever

Count a retrieved chunk as a hit if it comes from the gold `section_number` and contains at least one of the gold `block_ids`.

Three cases need care:

- **`clause_selection`** has `paths: null`. Any chunk of that section is a hit, because the question is "which clause?" and finding the clause answers it.
- **Definitions** have `paths: []`, because `(1)`, `(2)` restart under every term and do not say which definition they belong to. Match them on `block_ids`. Do not give credit for the section alone: 2.101 holds 254 definitions.
- **Unlabeled passages** are unjudged, not wrong. Each question has exactly one labeled passage, and other FAR text may answer it too, so do not treat the rest as known negatives.

### Splits

395 `dev`, 100 `test`. Do all tuning on `dev` (prompts, chunk sizes, mined negatives) and leave `test` alone until the end.

The split is stratified by question type. Within a type, the questions are sorted by part and every fifth one goes to `test`. Each type therefore has about 20% of its questions in `test` (see the table above), and scores can be broken down by type on either split.

The two questions about a clause (`clause_selection` and `prescription`) always go to the same split, because one gives the other away.

The split is deterministic. It depends only on the seed and on which questions were accepted, so a rebuild from the cache gives the same split.

It is not balanced by part. 12 of the 51 parts have no question in `test`. Most of them have five questions or fewer, and the largest is part 36 with nine. Do not read per-part scores off `test` alone.

### Known limits

- The questions were written by a model and nobody has reviewed them yet. `review_sample.md` is there for a spot check.
- Every question is answered by a single passage. Nothing in this set needs two sections to answer.
- Clause pairs came out at 48 of 50 and exceptions at 39 of 40. The script tries at most 1.6 passages per question wanted, and those two types ran out of tries.

## Chunking

`chunk_far.py` cuts the parsed sections into chunks in three ways. Which one gets used is decided in the next step, by scoring all three against the gold set.

### Steps

```bash
uv run chunk_far.py                      # all three
uv run chunk_far.py --strategy merged    # one of them
```

Exit status is 1 if an integrity check fails.

### Output

| File | Contents |
| --- | --- |
| `data/chunks/paragraph.jsonl` | One chunk per top-level paragraph |
| `data/chunks/merged.jsonl` | Short neighbouring paragraphs joined |
| `data/chunks/section.jsonl` | Short sections whole, long ones by paragraph |
| `data/chunks/chunk_report.json` | Sizes, integrity checks, gold-set coverage |

Only the report is in git. The `.jsonl` files are 10 to 14 MB each and rebuild in seconds.

### Strategies

| Strategy | A chunk is | Chunks | Median words | 90th pct | 99th pct | Under 20 words |
| --- | --- | --- | --- | --- | --- | --- |
| `paragraph` | A top-level paragraph, `(a)`, with everything nested under it | 13,580 | 46 | 175 | 278 | 2,713 |
| `merged` | Neighbouring `paragraph` chunks of a section, joined while they stay within 200 words | 6,954 | 141 | 222 | 286 | 156 |
| `section` | The whole section if it has 300 words or fewer, otherwise as in `paragraph` | 9,721 | 72 | 222 | 289 | 1,167 |

`paragraph` is the unit the FAR itself uses. `(a)` with its sub-paragraphs is one rule, and it is what a citation points at. The trouble is the small ones: a fifth of the chunks are under 20 words (`(a) Definitions.`, `(b) [Reserved]`, signature lines), and there is not much in those to embed.

`merged` joins neighbours up to 200 words, which gets rid of nearly all the tiny chunks. In exchange, a chunk can now hold two or three rules that have nothing to do with each other.

`section` works because FAR sections are short. 2,263 of the 3,114 sections with text have 300 words or fewer. A section is about one thing and has a title, so when it fits it goes in whole. The longer ones are chunked as in `paragraph`.

A fixed-size sliding window was left out. The parser already gives the paragraph boundaries, so there is no reason to cut in the middle of one.

### Limits

Three constants at the top of the script. None is tuned. That can wait until one strategy has won, and then on `dev` only.

| Setting | Value | Where it comes from |
| --- | --- | --- |
| `MAX_WORDS` | 300 | About 400 tokens at 1.3 tokens per word, so a chunk plus its header should fit a 512-token embedding model. The 1.3 is a guess. Check with the real tokenizer once a model is picked. |
| `MERGE_WORDS` | 200 | About four `paragraph` chunks of median size. |
| `LEAD_IN_WORDS` | 80 | A lead-in is repeated in every piece below it, so it has to stay small. 80 is about a quarter of a full chunk. |

### Rules

The same for all three strategies:

- A chunk stays inside one section.
- `paragraph` and `merged` keep an alternate apart from the basic clause. An alternate replaces paragraphs of the clause, so a mixed chunk would hold two versions of `(b)`. `section` does put them together when the clause and its alternate fit in 300 words (14 sections).
- The clause title line, `(End of clause)`, tables and figures go with the chunk before them. A heading on its own line (`Recitals`) goes with the paragraph after it.
- The 382 sections without text give no chunks. Everything else is chunked, alternates included.
- The section title is not in `text`. It sits in `header`, and the indexing step decides whether to prepend it.

Counted this way there are 12,831 top-level paragraphs. The parsing section says 14,059 because there every clause title line, end line and heading counts as one of its own.

### Long paragraphs

381 top-level paragraphs are over 300 words. Each is cut between its sub-paragraphs into pieces of about the same size. If a sub-paragraph is still too long, the same is done one level down.

The pieces after the first get the lead-in on top again. `(12) When using the Governmentwide commercial purchase card ...` says little without `(a) General.` above it. Up to 80 words of lead-in are repeated, nearest level first.

Two kinds of block have no sub-paragraphs to cut between:

- 7 tables. These are cut between rows, with the caption and header rows repeated in every piece. The paragraph before the table is not repeated, because it is often about something else.
- 5 plain paragraphs. These are cut at sentence ends.

All of this gives 1,130 pieces, 664 with a lead-in. The repeated text comes to 13,653 words, 1.5% of the total.

### Chunk format

```json
{
  "chunk_id": "paragraph:16.505:6",
  "strategy": "paragraph",
  "section_number": "16.505",
  "section_id": "FAR_16_505",
  "part": 16,
  "kind": "section",
  "alternate": null,
  "url": "https://www.acquisition.gov/far/16.505",
  "header": "Part 16 Types of Contracts > Subpart 16.5 Indefinite-Delivery Contracts > 16.505 Ordering",
  "text": "(a) General.\n\n(12) When using the Governmentwide commercial purchase card as a method of payment, orders at or below the micro-purchase threshold are exempt from verification in the System for Award Management as to whether the contractor has a delinquent debt subject to collection under the Treasury Offset Program (TOP).",
  "word_count": 50,
  "paths": ["(a)(12)"],
  "block_ids": ["FAR_16_505__d1045e318"],
  "context_block_ids": ["FAR_16_505__d1045e10"],
  "partial": false
}
```

- `block_ids`: the blocks this chunk owns. The gold hit rule matches on these.
- `context_block_ids`: the repeated lead-ins, here `(a) General.`. They are in `text`, but do not count them as hits. That block is owned by another chunk.
- `partial`: true for the 45 chunks that hold only a piece of a block (a table cut between rows, a paragraph cut at a sentence end).
- `alternate`: `null` for the basic text, and also for a `section` chunk that holds both.
- `word_count`: words in `text`. `header` is not counted.

### Integrity checks

Checked on every run. All three strategies pass.

- Every block is owned by exactly one chunk. A block that was cut is owned by its pieces 1 to n, none missing.
- Per section, the chunks without the repeated text add up to the section text again, whitespace aside.
- No chunk is over 300 words.

### Gold passages

Where the 495 gold passages land:

| Strategy | Passage inside one chunk | Passage is exactly one chunk | Median words of the chunk holding it |
| --- | --- | --- | --- |
| `paragraph` | 442 | 393 | 59 |
| `merged` | 482 | 99 | 155 |
| `section` | 478 | 234 | 107 |

Every gold `block_id` is in all three files.

Keep two things in mind when the strategies get compared.

The gold set leans towards `paragraph`. Most passages were sampled as top-level paragraphs, so 393 of them are exactly one `paragraph` chunk. A question written for one paragraph is easiest to match with a chunk that is that paragraph and nothing else.

Bigger chunks get hits more easily. A chunk is a hit if it holds one gold block, whatever else is in it. The average `merged` chunk is about twice the size of the average `paragraph` chunk (136 against 70 words), so the top 5 of `merged` return twice the text.

So recall@k at the same k is not a fair comparison. Compare at about the same amount of retrieved text (top 10 `paragraph` against top 5 `merged`) and break the scores down by question type.

Two notes for the scorer:

- `clause_selection` is scored by section, not by block. The 48 clause passages that are not "inside one chunk" under `paragraph` therefore mean nothing.
- Under `paragraph`, five more passages are spread over several chunks: three tables cut between rows (`4.1603`, `42.1503`, `53.300`) and two prescriptions whose paragraph was split (`47.207-6`, `23.109`). Any of those chunks is a hit. For the tables, `answer_span` shows which piece has the answer.
