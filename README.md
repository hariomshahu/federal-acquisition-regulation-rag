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