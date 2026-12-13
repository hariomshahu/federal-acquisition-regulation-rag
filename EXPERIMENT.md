# FAR RAG System
A retrieval pipeline over the Federal Acquisition Regulation

The short version is [README.md](README.md). This file is the full record.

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
| `MAX_WORDS` | 300 | About 400 tokens at 1.3 tokens per word, so a chunk plus its header should fit a 512-token embedding model. The 1.3 was a guess. Measured later it is 1.33 to 1.49, depending on the model, and the models that were run take 2,048 tokens or more (see "Dense and hybrid"). |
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

## BM25 baseline

The first retriever, and the scorer that every later one goes through. BM25 needs no model and no index server, so it is the cheapest way to get numbers. Dense retrieval has to beat these to be worth its cost.

### Steps

```bash
uv run search_bm25.py     # BM25 over the three chunk files, dev questions, about 7 seconds
uv run score_runs.py      # score every run in data/runs/
```

Both take `--split test`. That is for final numbers only. Nothing in this README was measured on `test`.

### Output

| File | Contents |
| --- | --- |
| `data/runs/bm25.<strategy>.<fields>.dev.jsonl` | For each question the 50 best chunks, best first (not in git) |
| `data/eval/scores.json` | Metrics of every run, overall and by question type |
| `data/eval/ranks.jsonl` | Per question, the rank of the first hit in each run |

Retrieval and scoring only meet in the run file:

```json
{"id": "fact-22.503-5e7ae23b", "results": [{"chunk_id": "paragraph:22.503:4", "score": 13.5322}, ...]}
```

`score_runs.py` scores whatever is in `data/runs/` in this format. It reads the chunk strategy off the chunk ids and the split off the question ids, so a dense or hybrid run only has to write the same file. Runs of the other split are skipped, and a run that mixes splits is refused.

### Setup

- BM25 from [`bm25s`](https://github.com/xhluca/bm25s), Lucene variant, `k1 = 1.5`, `b = 0.75`. Not tuned.
- Tokens are lower-case words and numbers. No stemming. A section or clause number such as `52.216-8` is kept as one token (see "The BM25 tokenizer" at the end).
- Stop words are Lucene's English list plus the words a question opens with (`what`, `when`, `which`, `does`, ...). Those are rare in the FAR, so BM25 would give them a lot of weight.
- Each chunk file is indexed twice: `text` only, and `header` + `text`.

### Metrics

| Metric | Meaning |
| --- | --- |
| hit@k | The labeled passage is in the top k chunks. With one passage per question this is recall@k. |
| MRR@20 | 1 / rank of the first hit, averaged. 0 for a question with no hit in the top 20. |
| in N words | The first hit and everything ranked above it fit in N words. |
| section hit@5 | Some chunk of the right section is in the top 5, whether or not it is the right paragraph. |

"In N words" is there for comparing the chunk strategies. The top 5 of `merged` come to 721 words on average, the top 5 of `paragraph` to 416. Same k, almost twice the text to find the passage in. A word budget gives every strategy the same amount. The smallest budget is 300 words, the chunk limit, so the first chunk always fits.

The hit rule is the one under "Scoring a retriever" above.

### Results

Percent of the 395 dev questions.

| Chunks | Indexed | hit@1 | hit@5 | hit@10 | hit@20 | MRR@20 | in 300 words | in 600 words | in 1,200 words | section hit@5 | Words in top 5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `paragraph` | `text` | 62.3 | 86.8 | 91.4 | 93.9 | 73.6 | 83.0 | 88.6 | 92.7 | 90.4 | 402 |
| `paragraph` | `header` + `text` | 68.1 | 92.2 | 95.2 | 96.2 | 78.2 | 85.1 | 94.2 | 95.4 | 94.2 | 416 |
| `merged` | `text` | 62.5 | 86.1 | 91.6 | 94.7 | 73.0 | 71.7 | 82.8 | 89.9 | 89.9 | 725 |
| `merged` | `header` + `text` | 64.6 | 90.6 | 94.2 | 97.2 | 75.7 | 73.2 | 86.6 | 93.9 | 92.2 | 721 |
| `section` | `text` | 62.5 | 87.1 | 90.9 | 95.4 | 73.3 | 75.2 | 84.6 | 91.1 | 89.6 | 596 |
| `section` | `header` + `text` | 64.0 | 89.6 | 94.4 | 96.7 | 75.4 | 76.5 | 88.3 | 94.2 | 91.4 | 599 |

By question type, with the header indexed:

| Type | Questions | `paragraph` hit@1 | `paragraph` hit@5 | `paragraph` hit@20 | `paragraph` in 600 words | `merged` in 600 words | `section` in 600 words |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `fact` | 200 | 79.5 | 96.5 | 100.0 | 98.0 | 95.5 | 95.0 |
| `definition` | 64 | 53.1 | 76.6 | 90.6 | 87.5 | 54.7 | 68.8 |
| `clause_selection` | 38 | 76.3 | 97.4 | 97.4 | 97.4 | 89.5 | 89.5 |
| `prescription` | 38 | 47.4 | 92.1 | 92.1 | 92.1 | 89.5 | 86.8 |
| `exception` | 31 | 71.0 | 96.8 | 96.8 | 96.8 | 93.5 | 96.8 |
| `table` | 24 | 29.2 | 83.3 | 83.3 | 75.0 | 79.2 | 75.0 |

What the numbers say:

- The header helps every strategy, by 2.5 to 5 points at hit@5. It helps `paragraph` most, where a chunk often does not name its own topic.
- At the same k the three strategies are close: 92.2, 90.6 and 89.6 at hit@5. At the same amount of text `paragraph` is ahead, 94.2 against 86.6 and 88.3 within 600 words. By 1,200 words the gap is down to a point and a half.
- Definitions are most of that gap: 21 of the 32 questions `merged` loses within 600 words, and 12 of the 23 `section` loses. A definition is a short paragraph. As a chunk of its own it ranks first for 34 of the 64 questions. Merged with its neighbours it ranks first for 18.
- Facts and exceptions are close to solved for BM25. The misses are in definitions, tables and prescriptions.
- When BM25 finds the section it nearly always finds the paragraph too. Section hit@5 is only 2 points above hit@5, so the misses are mostly the wrong section, not the wrong paragraph.

### How far to trust this

**BM25 is flattered by this gold set.** The questions were written by a model that was looking at the passage. After stop words, a median 69% of a question's words occur in its passage, even with the filter against copying. Real users word things differently. Expect lower numbers on real questions, and expect dense retrieval to look weaker against BM25 here than it would there.

**Part of the header gain is built in.** The model that wrote the questions was shown the part, subpart and section titles, and the header is made of those.

**`paragraph` being ahead is not a reason to pick it yet.** The gold set leans towards `paragraph` (see "Gold passages" above). The choice waits for the dense runs.

**A miss is not always a retrieval failure.** Each question has one labeled passage, and other text may answer it too, so the scores are a lower bound. And some questions are simply bad. "What is the total dollar amount for the offers in column C?" cannot be answered without already looking at the table. With `paragraph` and the header, 15 questions have no hit in the top 20 (6 definitions, 4 tables, 3 prescriptions, 1 clause, 1 exception), and 7 questions are missed by all six runs. `ranks.jsonl` shows which. Those should be read and fixed in the gold set before any retriever is tuned to catch them.

### Scorer checks

`score_runs.py` scores two made-up runs every time, per chunk file, and exits with status 1 if either is off:

- A run that holds only the chunk owning the gold block. It has to score 100% at hit@1.
- A run of 50 random chunks. It has to stay under 5% at hit@20. It scores 0.0% to 0.5%.

## Dense and hybrid

I ran four hosted embedding models over the three chunk files, scored them with the same scorer as BM25, and then fused each one with BM25. I wanted two answers out of this: which chunk strategy to keep and which embedding model to use.

I did not want to run an embedding model on my laptop, so all four go through the [Vercel AI Gateway](https://vercel.com/docs/ai-gateway). That gave me one endpoint and one key for all of them.

### Steps

```bash
uv run search_dense.py --probe    # three texts per model: does it answer, how long are its vectors
uv run search_dense.py            # embed the chunks and search, dev questions
uv run fuse_runs.py               # BM25 + dense by reciprocal rank fusion
uv run score_runs.py              # score all 36 runs
```

`search_dense.py` needs `AI_GATEWAY_API_KEY` in the environment or in `.env`, and credits on the gateway account. My first run took about 10 minutes and cost $1.30. The vectors are cached on disk, so a rerun makes no API call. If the credits run out the script stops, and the next run picks up where it left off.

`--model qwen8b` runs one model and `--strategy merged` one chunk file. `score_runs.py --compare RUN OTHER` also counts the questions that only one of the two runs finds.

### Output

| File | Contents |
| --- | --- |
| `data/embeddings/<model>/` | The vectors, and `usage.json` with the tokens and cost the API reported (not in git, 389 MB) |
| `data/runs/dense_<model>.<strategy>.<fields>.dev.jsonl` | Dense runs, 15 files (not in git) |
| `data/runs/hybrid_<model>.<strategy>.<fields>.dev.jsonl` | The same runs fused with BM25, 15 files (not in git) |
| `data/eval/scores.json`, `ranks.jsonl` | Now 36 runs. The paired counts are under `comparisons`. |

### Models

| Short name | Model | Served by | Dimensions | $ per 1M tokens | Tokens per word | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| `voyage4l` | `voyage/voyage-4-large` | Voyage | 1,024 | 0.12 | 1.43 | $0.57 |
| `cohere5` | `cohere/embed-v5.0-pro` | Cohere | 2,048 | 0.12 | 1.33 | $0.29 |
| `gemini001` | `google/gemini-embedding-001` | Google | 3,072 | 0.15 | 1.48 | $0.41 |
| `qwen8b` | `alibaba/qwen3-embedding-8b` | DeepInfra | 4,096 | 0.01 | 1.49 | $0.03 |

Dimensions, tokens and cost are what the API reported back. Voyage cost about twice as much as Cohere because I also ran it without the header.

- I left every model at its default vector size.
- Questions and chunks are embedded the way each model wants: an input type for Voyage and Cohere, a task type for Gemini. Qwen has no such setting. It takes an instruction in front of the question, and I used the one from its model card.
- I pinned each model to one host. Qwen is served by two, and I did not want vectors from two hosts mixed in one index.
- The three chunk files share most of their chunks, so I paid for 17,263 distinct `header` + `text` inputs, not 30,255.
- Vectors are stored as float16 to keep the cache small. The search always reads them back from disk, so a first run and a rerun write the same files.

The token counts also close an open point from the chunking step. I had guessed 1.3 tokens per word when I set the 300-word limit. It is 1.33 to 1.49. The longest input with its header is 328 words, about 490 tokens at the highest rate. Gemini takes 2,048 tokens and the other three 32,000 or more, so the chunk size is fine.

### Setup

- Dense search is exact. I normalize the vectors and take the dot product of the question with every chunk, top 50. With under 14,000 chunks per file a vector index would not save anything yet.
- All four models are run on `header` + `text`. Voyage is also run on `text` alone, because I wanted to know if the header matters to an embedding model as much as it did to BM25.
- For the hybrid runs I fuse each dense run with the BM25 run of the same chunk file, using reciprocal rank fusion over the top 50 of each. A chunk gets `1 / (60 + rank)` from each run that has it. 60 is the standard constant and I did not tune it.

### Results

Percent of the 395 dev questions. First `paragraph` chunks with the header, where every retriever does best:

| Retriever | hit@1 | hit@5 | hit@20 | MRR@20 | in 300 words | in 600 words | in 1,200 words |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BM25 | 68.1 | 92.2 | 96.2 | 78.2 | 85.1 | 94.2 | 95.4 |
| Dense, Voyage | 84.3 | 99.0 | 100.0 | 91.2 | 94.9 | 99.2 | 99.8 |
| Dense, Cohere | 81.5 | 98.0 | 99.8 | 88.7 | 93.4 | 98.0 | 99.2 |
| Dense, Gemini | 80.5 | 97.5 | 99.2 | 88.1 | 92.7 | 97.5 | 99.0 |
| Dense, Qwen | 77.2 | 96.0 | 99.0 | 85.3 | 91.4 | 95.7 | 98.5 |
| Hybrid, Voyage | 77.5 | 97.5 | 99.5 | 86.7 | 92.4 | 98.2 | 99.8 |
| Hybrid, Cohere | 76.5 | 96.2 | 99.2 | 85.3 | 91.9 | 96.7 | 99.2 |
| Hybrid, Gemini | 76.5 | 96.2 | 99.8 | 85.6 | 92.4 | 97.0 | 99.0 |
| Hybrid, Qwen | 73.9 | 96.7 | 98.7 | 83.8 | 91.4 | 97.2 | 99.2 |

Hit within 600 words for each chunk strategy, header indexed:

| Retriever | `paragraph` | `merged` | `section` |
| --- | --- | --- | --- |
| BM25 | 94.2 | 86.6 | 88.3 |
| Dense, Voyage | 99.2 | 97.2 | 98.2 |
| Dense, Cohere | 98.0 | 93.7 | 96.0 |
| Dense, Gemini | 97.5 | 91.6 | 92.9 |
| Dense, Qwen | 95.7 | 87.1 | 90.4 |
| Dense, mean of the four | 97.6 | 92.4 | 94.4 |
| Hybrid, Voyage | 98.2 | 95.2 | 96.0 |
| Hybrid, Cohere | 96.7 | 92.7 | 93.9 |
| Hybrid, Gemini | 97.0 | 92.7 | 94.9 |
| Hybrid, Qwen | 97.2 | 90.1 | 93.4 |
| Hybrid, mean of the four | 97.3 | 92.7 | 94.6 |

Hit within 600 words by question type, `paragraph` with the header:

| Retriever | `fact` | `definition` | `clause_selection` | `prescription` | `exception` | `table` |
| --- | --- | --- | --- | --- | --- | --- |
| BM25 | 98.0 | 87.5 | 97.4 | 92.1 | 96.8 | 75.0 |
| Dense, Voyage | 99.5 | 100.0 | 100.0 | 94.7 | 100.0 | 100.0 |
| Dense, Cohere | 100.0 | 96.9 | 100.0 | 89.5 | 100.0 | 91.7 |
| Dense, Gemini | 98.0 | 98.4 | 100.0 | 92.1 | 100.0 | 91.7 |
| Dense, Qwen | 98.0 | 96.9 | 100.0 | 86.8 | 96.8 | 79.2 |
| Hybrid, Voyage | 99.0 | 96.9 | 100.0 | 97.4 | 96.8 | 95.8 |
| Hybrid, Cohere | 99.5 | 93.8 | 97.4 | 92.1 | 96.8 | 87.5 |
| Hybrid, Gemini | 99.0 | 96.9 | 97.4 | 94.7 | 96.8 | 83.3 |
| Hybrid, Qwen | 99.0 | 95.3 | 100.0 | 92.1 | 96.8 | 91.7 |

With 395 questions one point is only four questions, so I also compared runs question by question. The counts are the questions that only one of the two runs finds within 600 words. All runs are `paragraph` with the header unless the row says otherwise.

| First run | Second run | Only the first | Only the second | Sign test p |
| --- | --- | --- | --- | --- |
| BM25 | Dense, Voyage | 2 | 22 | < 0.0001 |
| Dense, Voyage | Dense, Cohere | 6 | 1 | 0.13 |
| Dense, Voyage | Dense, Gemini | 7 | 0 | 0.016 |
| Dense, Voyage | Dense, Qwen | 14 | 0 | 0.0001 |
| Dense, Voyage | Hybrid, Voyage | 7 | 3 | 0.34 |
| Dense, Cohere | Hybrid, Cohere | 8 | 3 | 0.23 |
| Dense, Gemini | Hybrid, Gemini | 7 | 5 | 0.77 |
| Dense, Qwen | Hybrid, Qwen | 3 | 9 | 0.15 |
| Hybrid, Voyage, `paragraph` | Hybrid, Voyage, `section` | 9 | 0 | 0.004 |
| Hybrid, Cohere, `paragraph` | Hybrid, Cohere, `section` | 11 | 0 | 0.001 |
| Hybrid, Gemini, `paragraph` | Hybrid, Gemini, `section` | 10 | 2 | 0.039 |
| Hybrid, Qwen, `paragraph` | Hybrid, Qwen, `section` | 16 | 1 | 0.0003 |
| Dense, Voyage, with header | Dense, Voyage, `text` only | 5 | 1 | 0.22 |
| Dense, Voyage | Hybrid, Qwen | 9 | 1 | 0.02 |

I made 19 of these comparisons, and the rest are in `scores.json`. With that many, a p of 0.02 on its own does not prove much.

Dense beat BM25 by more than I expected. Voyage ranks the passage first for 84.3% of the questions, BM25 for 68.1%. Within 600 words Voyage finds 22 questions that BM25 misses and loses 2. The 7 questions that no BM25 run could find are all found by the dense runs, and all 7 are in Voyage's top 3.

Between the models, Voyage is first on every metric in the first table. Cohere and Gemini are close behind and close to each other, and Qwen is last. Voyage against Qwen is 14 questions to 0, so that gap is real. Voyage against Cohere is 6 to 1, which could still be luck.

The surprise was the fusion. I had assumed hybrid would beat dense, and it did not. At hit@1 the hybrid run is worse than the dense run for all four models: by 6.8 points for Voyage, 5.1 for Cohere, 4.1 for Gemini and 3.3 for Qwen. For Voyage, 49 questions lost their first place and 22 gained it (p = 0.002). Within 600 words hybrid is lower for three models and higher only for Qwen, though none of those four gaps is outside chance.

This is how reciprocal rank fusion counts, not a bug. Both runs get an equal vote, and BM25 is the weaker ranker here. A chunk that both runs have anywhere in their top 50 scores higher than a chunk that only one of them has, even if that one ranks it first. So BM25 drags the strong models down, and helps Qwen a little where Qwen is weak.

`paragraph` beats `section`, and `section` beats `merged`, for every model, dense and hybrid.

The header matters much less to an embedding model than it did to BM25. For Voyage it adds 0.5 to 1.8 points within 600 words, and at hit@1 it goes either way. For BM25 it was worth 3.8 to 5.6 points.

### Decisions

For the chunk strategy I am going with `paragraph`. Within 600 words it is ahead for every model, dense and hybrid. On the hybrid runs it averages 97.3, against 94.6 for `section` and 92.7 for `merged`. Question by question, `paragraph` finds 9 to 16 questions that `section` misses and loses 0 to 2.

If it had been close I would have taken `section`. A bigger chunk gives the answering model more context, and my gold set favours `paragraph`, so a small lead would not have convinced me. A lead of 2.7 points, about 11 questions, that all four models agree on is enough.

I also checked that no question type falls apart under `paragraph`, the way definitions did under `merged` with BM25. None does. The weakest cells of the hybrid runs are tables and prescriptions, at 83 to 97%, and the other two strategies do no better there, apart from Gemini on tables (2 questions of 24).

I would not call it a big win. For Voyage, the best model, the gap is 2.3 points with fusion and 1.0 without.

The embedding model I have not decided yet, because it depends on whether BM25 stays in.

On dense retrieval alone Voyage is the clear pick. It is the best run in the whole table: 99.2 within 600 words and 84.3 at hit@1. Cohere and Gemini are 1.2 and 1.7 points behind within 600 words. Qwen is 3.5 behind and loses to Voyage 14 questions to 0.

Fused with BM25 the models move together. The four hybrid runs are at 98.2, 97.2, 97.0 and 96.7, which is 6 questions from first to last, and Qwen costs a twelfth of what Voyage and Cohere cost. For a hybrid system Qwen would be the sensible choice.

But hybrid as it stands is the weaker system. Dense Voyage beats hybrid Qwen 9 questions to 1 within 600 words, and 84.3 against 73.9 at hit@1.

So `paragraph` is settled. For the model it is Voyage if I go dense only, and Qwen if I keep BM25 fused in the way it is now. I have the vectors of both on disk, so either way I do not pay again.

### How far to trust this

My dev set is too easy for these models. Voyage misses 3 of 395 within 600 words and has every passage in its top 20. With that little headroom I cannot really rank the best runs, or see what a second retriever adds.

The questions also suit embedding models. An LLM wrote each one while looking at the passage, as a clean paraphrase. None of the 395 mentions a section or a clause number, and that is where I expect BM25 to matter: someone typing `52.212-4`, or an exact term of art. So "fusion does not help" holds for these questions. I am not dropping BM25 because of it.

What I do take from it is that an equal vote for BM25 is wrong when the dense model is this much stronger. Next I want to try a weighted fusion, or using BM25 only when the question has a number in it. For that I first need questions of that kind in the gold set.

The caveats from the BM25 section still hold. Each question has one labeled passage, so a miss is not always a wrong answer. The gold set leans towards `paragraph`. And part of the header gain comes from how the questions were written.

I also would not pick a model off a leaderboard. Those ranks are measured on other text. This is the only test of these four models on the FAR, and it is only 395 questions.

## Harder questions

89 more questions, worded in three ways that the first 495 are not. They are in their own file, `data/gold/hard.jsonl`. `gold.jsonl` and every number above are unchanged.

I made them because the dev set ran out of room. All 395 questions are full sentences written from the passage, and none of them names a section.

### Steps

Needs the same `GROQ_API_KEY` as `make_gold.py`.

```bash
uv run make_hard.py
```

It takes about ten minutes and 150,000 tokens, so it fits in one day of Groq's free tier. If the daily limit hits anyway, it stops and resumes the way `make_gold.py` does. The replies go into the same `data/gold/cache/`.

The run gives 94 questions, and 89 are left after the review below. The review was made in `hard.jsonl` and `hard_review.md` themselves, not in the script. Running the script again writes the 94 and an empty review file over them.

### Styles

| Style | Dev example | Questions |
| --- | --- | --- |
| `cited` | What does 52.216-8 require about fee withhold limits and release? | 31 |
| `keyword` | hubzone price evaluation preference 10 percent | 32 |
| `summary` | When a vehicle lease specifies a monthly rent, how does the government calculate the daily rent charge? | 26 |

No new passages are labeled. Each hard question is written for the passage of a question in `gold.jsonl`, and takes over its label and its split. A test passage only ever gets a test question, and every hard question can be compared with the plain question on the same passage. No passage is used for two styles.

`cited` questions name a number and a topic. For `fact` and `exception` passages the number is the section the passage is in. For `clause_selection` and `prescription` it is the clause. The question has to contain that number, no other FAR number and no paragraph label, in at most 25 words.

`keyword` queries are 2 to 6 words with no question word and no question mark. The judge is asked a different thing here: whether this passage is what someone typing the query is after, with a no if the query is general enough to fit many passages.

`summary` questions take two requests. The model first puts the passage into one or two plain sentences. A second request writes the question from that note and the section titles, without seeing the passage. A question is dropped if more than half of its content words are in the passage.

The model, the judge and the other checks are those of `make_gold.py`. One thing is stricter: the judge has to quote the words that answer the question, and the quote has to be in the passage. That quote is the `answer_span`.

### Output

| File | Contents |
| --- | --- |
| `data/gold/hard.jsonl` | The questions, after the review |
| `data/gold/hard_rejected.jsonl` | Every candidate the run dropped, with the reason |
| `data/gold/hard_report.json` | The run: counts by style, type and split, rejection reasons, word overlap |
| `data/gold/hard_review.md` | All 76 dev questions next to their passage, the plain question and, for `summary`, the note. Each has its verdict from the review |

An item looks like one in `gold.jsonl` with two more fields. `style` is one of the three above, and `source_id` is the `gold.jsonl` question whose passage it uses. The id is `<style>-<source id>`. `question_type` is that of the source, so `score_runs.py` reads the file as it is.

Seven questions have more than one entry in `relevant`. The first is the passage the question was written for. The others have `"role": "also"` and are passages that answer it just as well. A chunk from any of them is a hit.

### Results

What the run gave, before the review:

| Style | `fact` | `definition` | `exception` | `clause_selection` | `prescription` | Total | Dev | Test | Tried |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cited` | 14 | | 4 | 7 | 7 | 32 | 26 | 6 | 33 |
| `keyword` | 16 | 6 | 4 | 3 | 3 | 32 | 25 | 7 | 40 |
| `summary` | 20 | | 5 | | 5 | 30 | 25 | 5 | 78 |
| Total | 50 | 6 | 13 | 10 | 15 | 94 | 76 | 18 | 151 |

Tables are left out, since a keyword query or a summary cannot point at one cell. `summary` has no definitions, because the term has to be in the question either way.

57 candidates were dropped. 47 of them were `summary` questions that shared more than half their words with the passage. 7 `keyword` queries were longer than six words and one had a number in it. The judge said no twice.

`summary` came out at 30 of 32, because two pools ran out of passages. Prescriptions on dev stopped at 4 of 5 after 24 passages: such a question can hardly avoid the words of the clause title. Exceptions on test had 3 passages left and none passed, so `summary` has no exception in `test`.

### Review

All 76 dev questions were checked against their passages, and the doubtful ones against the rest of the FAR. The verdicts and the notes are in `hard_review.md`.

| Style | Dev | Fine | Weak, kept | Second passage labeled | Taken out |
| --- | --- | --- | --- | --- | --- |
| `cited` | 26 | 21 | 3 | 1 | 1 |
| `keyword` | 25 | 19 | 3 | 3 | 0 |
| `summary` | 25 | 16 | 2 | 3 | 4 |
| Total | 76 | 56 | 8 | 7 | 5 |

Five are out of `hard.jsonl`. Two gave their answer away in the question. In the other three, all `summary`, the plain-language note had changed the meaning and the question took the error over. One note turned a rule about lobbying payments into one about bribery. Another turned "the port depends on which U.S.-flag vessels sail there" into "you must pick a U.S.-flag vessel". This is the weak point of writing a question from a note: the judge only sees a question that the passage seems to answer.

Seven are sound questions that another passage answers as well. The FAR repeats itself. The one-year deadline for a termination settlement proposal is in four termination clauses and twice in part 49, and 12.208 is 46.202-1 almost word for word. I added those passages as labels instead of dropping the questions. For every `prescription` question the opening of the clause was checked too, because some openings repeat when to use the clause. Two of the remaining ones do.

The eight weak ones stay in. They are vague or clumsy, but the labeled passage is still the best answer.

The 18 `test` questions were not read, so `test` stays unseen. Going by dev, one or two of them are bad or have a second passage that is not labeled.

What is left:

| Style | `fact` | `definition` | `exception` | `clause_selection` | `prescription` | Total | Dev | Test |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cited` | 14 | | 3 | 7 | 7 | 31 | 25 | 6 |
| `keyword` | 16 | 6 | 4 | 3 | 3 | 32 | 25 | 7 |
| `summary` | 19 | | 3 | | 4 | 26 | 21 | 5 |
| Total | 49 | 6 | 10 | 10 | 14 | 89 | 71 | 18 |

How much of a question is in its passage, as the median share of its content words:

| Style | Hard question | Plain question, same passages |
| --- | --- | --- |
| `cited` | 50% | 77% |
| `keyword` | 83% | 67% |
| `summary` | 42% | 67% |

### A first check with BM25

The existing scripts take the file through `--gold`. I ran BM25 on it to see that this works and whether the questions are harder at all.

```bash
uv run search_bm25.py --gold data/gold/hard.jsonl --output data/runs/hard
uv run score_runs.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard
```

`paragraph` with header, dev, percent. "Plain" is the `gold.jsonl` question on the same passage, scored against the same labels as the hard question.

| Style | Questions | hit@1 | hit@5 | hit@20 | Plain hit@1 | Plain hit@5 | Plain hit@20 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `cited` | 25 | 76.0 | 100.0 | 100.0 | 68.0 | 100.0 | 100.0 |
| `keyword` | 25 | 80.0 | 96.0 | 100.0 | 72.0 | 88.0 | 96.0 |
| `summary` | 21 | 33.3 | 61.9 | 90.5 | 85.7 | 100.0 | 100.0 |
| All | 71 | 64.8 | 87.3 | 97.2 | 74.6 | 95.8 | 98.6 |

The scorer prints the hard columns, by style. The plain columns I counted from the BM25 run on `gold.jsonl`.

`summary` does what it was made for. BM25 puts the passage first for 7 of 21 questions, against 18 of 21 for the plain wording.

`keyword` is not harder for BM25. It is a little easier, which fits the overlap table: these queries are mostly words out of the passage.

`cited` surprised me the first time. The number is in the chunk header, and BM25 still did worse than on the plain question: 15 of 25 first, where the table now has 19. My tokenizer cut the number into pieces. The table is from the fixed one, see "The BM25 tokenizer" at the end. Without the header BM25 finds 12 of 25 first.

The second labels matter even for the plain questions. With one label each, BM25 has 50 of these 71 first. With the second labels it has 53.

### Limits

- The set is small. On dev each style has 21 to 25 questions, so one question is 4 to 5 points.
- The `summary` numbers are tilted against BM25. Dropping questions that share words with the passage removes exactly the ones BM25 would find. Use this style to compare retrievers with each other, not to say how good BM25 is.
- A keyword query fits more than one passage more often than a full question does. A second passage is labeled only where the review found one, so a miss on a `keyword` query is less sure to be a wrong answer.
- A `cited` question on a `fact` or `exception` passage names the section, but the label is one paragraph of it. The section hit (`sec@5`) is the looser reading.
- These are the passages of `gold.jsonl` again. The two files are not independent samples, so do not add them up into one score.

## Dense and hybrid on the harder questions

The same 36 runs as before, on the 71 hard dev questions.

### Steps

```bash
uv run search_bm25.py --gold data/gold/hard.jsonl --output data/runs/hard
uv run search_dense.py --gold data/gold/hard.jsonl --output data/runs/hard
uv run fuse_runs.py --runs data/runs/hard
uv run score_runs.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard
```

The chunk vectors are in the cache from the first round, so only the 71 questions are embedded. That is two requests per model and costs next to nothing.

The questions in `hard.jsonl` have a `style`, and `score_runs.py` adds a table by style when it sees one. The scores are in `data/eval/hard/scores.json` and the rank of every question in `data/eval/hard/ranks.jsonl`.

### Results

`paragraph` with header, percent of 71 questions. One question is 1.4 points.

| Retriever | hit@1 | hit@5 | hit@20 | MRR | In 600 words |
| --- | --- | --- | --- | --- | --- |
| BM25 | 64.8 | 87.3 | 97.2 | 75.5 | 91.5 |
| Dense, Voyage | 78.9 | 97.2 | 100.0 | 85.8 | 98.6 |
| Dense, Cohere | 76.1 | 91.5 | 94.4 | 82.6 | 94.4 |
| Dense, Gemini | 84.5 | 95.8 | 100.0 | 89.5 | 94.4 |
| Dense, Qwen | 64.8 | 88.7 | 93.0 | 75.4 | 93.0 |
| Hybrid, Voyage | 76.1 | 97.2 | 100.0 | 85.3 | 97.2 |
| Hybrid, Cohere | 73.2 | 95.8 | 100.0 | 82.7 | 95.8 |
| Hybrid, Gemini | 78.9 | 98.6 | 100.0 | 87.4 | 100.0 |
| Hybrid, Qwen | 70.4 | 95.8 | 100.0 | 81.0 | 97.2 |

The overall numbers hide what happens. By style, each cell is the number of questions with the passage first, then the number with it within 600 words:

| Retriever | `cited` (25 questions) | `keyword` (25) | `summary` (21) |
| --- | --- | --- | --- |
| BM25 | 19 / 25 | 20 / 24 | 7 / 16 |
| Dense, Voyage | 18 / 25 | 18 / 24 | 20 / 21 |
| Dense, Cohere | 15 / 21 | 20 / 25 | 19 / 21 |
| Dense, Gemini | 18 / 23 | 22 / 23 | 20 / 21 |
| Dense, Qwen | 9 / 20 | 20 / 25 | 17 / 21 |
| Hybrid, Voyage | 21 / 25 | 20 / 25 | 13 / 19 |
| Hybrid, Cohere | 17 / 25 | 22 / 25 | 13 / 18 |
| Hybrid, Gemini | 18 / 25 | 24 / 25 | 14 / 21 |
| Hybrid, Qwen | 16 / 25 | 21 / 25 | 13 / 19 |

The three styles pull in different directions.

On `summary` questions the wording does not matter to an embedding model. Voyage and Gemini put 20 of 21 passages first, and BM25 puts 7 first. Fusing the two with equal weight throws most of that away: Voyage goes from 20 to 13. This is the same effect as on the plain questions, only larger.

On `cited` questions the models are far apart. Voyage and Gemini have 18 of 25 first, Cohere 15 and Qwen 9. BM25 has 19, more than any of them. Within 600 words BM25 and Voyage find all 25, and Qwen finds 20. Here fusion helps. Voyage goes from 18 to 21 first, Qwen from 9 to 16, and all four hybrid runs have all 25 within 600 words.

The clearest case is a question that is only a number. Six of the `cited` questions read "When must 52.215-19 be inserted in solicitations or contracts?", and the answer is in the paragraph that prescribes the clause, in another part of the FAR. The rank of that paragraph for each of the six:

| Retriever | Ranks |
| --- | --- |
| BM25 | 4, 1, 1, 1, 1, 2 |
| Dense, Voyage | 5, 3, 3, 1, 5, 1 |
| Dense, Gemini | 6, 10, 1, 1, 14, 3 |
| Dense, Cohere | none, none, 7, 7, none, 3 |
| Dense, Qwen | none, none, 6, none, none, 3 |
| Hybrid, Voyage | 1, 1, 1, 1, 1, 2 |
| Hybrid, Qwen | 7, 3, 1, 3, 2, 2 |

"None" is not in the top 50. Cohere and Qwen mostly cannot find a paragraph from a clause number. Voyage gets close, BM25 has four of six first, and the two together have five. This is the case I kept BM25 for, and here fusion is better than either half.

On `keyword` queries everything is close, 18 to 22 of 25 first, BM25 included. Fusion adds one or two questions for every model.

So for Voyage, equal-weight fusion gains 3 questions on `cited`, 2 on `keyword` and loses 7 on `summary`. Neither "always fuse" nor "never fuse" is right. BM25 should count when the question has a number in it and count little when it does not.

Gemini does better here than on the plain questions, where it was third. It has the most passages first (60 of 71, Voyage 56), and its hybrid run is the only one with every question within 600 words. Voyage is still ahead within 600 words without fusion, 70 of 71. Qwen is the weakest dense model on this set, with 46 first.

`paragraph` holds up within 600 words. The four dense runs average 95.1, against 92.6 for `section` and 90.5 for `merged`. The hybrid runs average 97.5, 95.1 and 90.1. At hit@1 `section` is ahead for every dense model, by 1 to 4 questions, and for every hybrid run, by 2 to 6. For dense Cohere, Gemini and Qwen the gain is on `cited` questions. Such a question names a section, and a chunk that holds more of the section is less often the wrong paragraph of it.

For `cited` questions the header is where the number is. Without it Voyage has 12 of 25 first and 21 within 600 words, down from 18 and 25.

### The BM25 tokenizer

My first `search_bm25.py` split on everything that is not a letter or a digit, so `52.216-8` became `52`, `216` and `8`. `52` is in the header of every chunk of part 52, `216` matches all the 52.216 clauses, and `8` is everywhere. The number as a whole never counted.

With that tokenizer BM25 did not put the passage first for 10 of the 25 `cited` questions:

- For 4, the number did not pin the clause, and another clause or an unrelated section was first. 52.216-9 ranked above 52.216-8.
- For 3, another paragraph of the right section was first. The question names the section and the label is one paragraph.
- For 3 "when must it be inserted" questions, the clause itself or another prescription was first.

Now a number of the form `52.216-8`, `15.404-4` or `2.101` stays one token. It is one line in `search_bm25.py`. BM25 alone, `paragraph` with header, before and after:

| Questions | First, split | First, whole | In top 5, split | In top 5, whole |
| --- | --- | --- | --- | --- |
| `cited`, 25 | 15 | 19 | 23 | 25 |
| `keyword`, 25 | 20 | 20 | 24 | 24 |
| `summary`, 21 | 7 | 7 | 13 | 13 |
| Plain dev, 395 | 271 | 269 | 362 | 364 |

It fixes three of the first four and one of the prescriptions. The three "right section, other paragraph" misses are still there, and a tokenizer cannot fix those.

The plain questions hardly move, because none of them has a number in it. BM25 loses two at hit@1 and gains two in the top 5. The hybrid runs on the plain questions lose 0.5 to 1.3 points at hit@1 and move by one question at most within 600 words. On the hard questions hybrid Voyage goes from 52 to 54 first, hybrid Cohere from 49 to 52, hybrid Gemini from 55 to 56, and hybrid Qwen stays at 50.

I reran every BM25 and hybrid run after the change. All numbers in this README are from the tokenizer that keeps the number whole.

### How far to trust this

71 questions is not many. Within 600 words no pair of runs I compared is far enough apart to rule out chance. The closest to it are dense Voyage against BM25, 6 questions to 1, and hybrid Gemini against dense Gemini, 4 to 0 (p = 0.13 for both). The differences by style are larger, but each style has 21 to 25 questions.

The `summary` loss from fusion is overstated. Those questions were filtered to share few words with the passage, which is the worst case for BM25. The direction is the same as on the plain questions, where fusion lowered hit@1 for all four models.

A `cited` question on a `fact` passage is scored against one paragraph, and three of BM25's six misses are the right section with the wrong paragraph first. A user who typed the section number would probably be content.

Nothing here was run on `test`.

## Fusion weight and the model

Two things were still open: how much BM25 should count next to the dense run, and which embedding model to keep. I tried the fusion weights on the runs I already had, on both dev sets.

### Steps

```bash
uv run sweep_fusion.py            # the plain dev questions
uv run sweep_fusion.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard

# the runs of the setting I picked, on the hard questions
uv run fuse_runs.py --runs data/runs/hard --gold data/gold/hard.jsonl \
    --bm25-weight 0.5 --numbered-only --name numbered
uv run score_runs.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard
```

`sweep_fusion.py` searches nothing. It reads the BM25 and dense rankings from the run files, fuses them in memory and scores them with the functions of `score_runs.py`. Both runs take about a second.

### Output

| File | Contents |
| --- | --- |
| `data/eval/fusion.json`, `data/eval/hard/fusion.json` | Every model at every BM25 weight: hit@1, hit@5, MRR, hit within 600 words, and the questions that lose or gain the first place against the dense run |
| `data/runs/hard/numbered_<model>.<strategy>.<fields>.dev.jsonl` | The runs of the setting I picked, 15 files (not in git) |
| `data/eval/hard/scores.json`, `ranks.jsonl` | Now 51 runs |

### What was tried

Reciprocal rank fusion as before, but a BM25 rank counts `w / (60 + rank)` and a dense rank `1 / (60 + rank)`. With `w` = 0 it is the dense run, with `w` = 1 the hybrid run from before. I tried 0.1, 0.2, 0.3, 0.5, 0.75, 0.9 and 1, in two ways:

- `all`: every question is fused with that weight.
- `numbered`: a question is fused only if it names a section or clause, such as `52.216-8` or `19.1406`. Every other question keeps its dense ranking.

"Names a section or clause" is a pattern on the question text: digits, a dot, three or more digits, and optionally a hyphen and more digits. 25 of the 71 hard questions match, all of them `cited`. None of the 395 plain questions does, so on the plain set `numbered` is the dense run and I did not write those runs out.

### Results

Voyage, `paragraph` with header, every question fused. Percent of the questions, and for the three styles the number of questions with the passage first:

| BM25 weight | Plain hit@1 | Plain in 600 words | Hard hit@1 | Hard in 600 words | `cited` (25) | `keyword` (25) | `summary` (21) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0, dense only | 84.3 | 99.2 | 78.9 | 98.6 | 18 | 18 | 20 |
| 0.1 | 84.3 | 99.5 | 81.7 | 98.6 | 22 | 17 | 19 |
| 0.2 | 83.5 | 99.5 | 81.7 | 100.0 | 23 | 18 | 17 |
| 0.3 | 83.0 | 99.5 | 83.1 | 100.0 | 24 | 18 | 17 |
| 0.5 | 81.3 | 99.0 | 81.7 | 98.6 | 24 | 19 | 15 |
| 0.75 | 79.2 | 98.5 | 83.1 | 98.6 | 24 | 20 | 15 |
| 0.9 | 79.2 | 98.5 | 83.1 | 98.6 | 24 | 20 | 15 |
| 1, equal vote | 77.5 | 98.2 | 76.1 | 97.2 | 21 | 20 | 13 |

The same with only the numbered questions fused. The plain questions and the `keyword` and `summary` questions stay where the dense run has them, at 84.3, 18 and 20:

| BM25 weight | Hard hit@1 | Hard in 600 words | `cited` first (25) | Lost the first place | Gained it |
| --- | --- | --- | --- | --- | --- |
| 0, dense only | 78.9 | 98.6 | 18 | | |
| 0.1 | 84.5 | 98.6 | 22 | 0 | 4 |
| 0.2 | 85.9 | 98.6 | 23 | 0 | 5 |
| 0.3 to 0.9 | 87.3 | 98.6 | 24 | 0 | 6 |
| 1 | 83.1 | 98.6 | 21 | 2 | 5 |

The four models, dense, with the equal vote, and with the numbered questions fused at 0.5. Questions with the passage first, and with it within 600 words:

| Model | Plain, dense (395) | Hard, dense (71) | Hard, equal vote | Hard, numbered at 0.5 |
| --- | --- | --- | --- | --- |
| Voyage | 333 / 392 | 56 / 70 | 54 / 69 | 62 / 70 |
| Gemini | 318 / 385 | 60 / 67 | 56 / 71 | 60 / 69 |
| Cohere | 322 / 387 | 54 / 67 | 52 / 68 | 56 / 67 |
| Qwen | 305 / 378 | 46 / 66 | 50 / 69 | 52 / 66 |

A small BM25 weight is enough for the numbers. With Voyage, a weight of 0.1 already brings four of the `cited` questions to the top, and from 0.3 on it is 24 of 25. Past that, more weight buys nothing on `cited` and costs on everything else. The plain questions lose first places steadily, 5 at 0.3 and 20 at 0.75. The `summary` questions go from 20 to 17 to 15.

Within 600 words almost nothing moves. For Voyage every setting is within one question of the dense run on the hard set, and between 99.2 and 99.5 on the plain set up to a weight of 0.3. The weight decides which chunk is first much more than which chunks are in the context.

The step from 0.9 to 1 is not the weight. With an equal vote two chunks tie whenever the two runs have them in swapped positions, and my tie-break gives the place to the BM25 one. 27 of the 395 plain questions have such a tie for the first place. Broken the other way, hybrid Voyage would have 311 first and not 306. So a part of what I blamed on fusion in "Dense and hybrid" was the tie-break, though the larger part stands: 311 is still 22 short of the dense run. At any weight below 1 a swap is no longer a tie.

Fusing only the numbered questions is the one setting that never takes a first place away from the dense run. For Voyage it gains six on the hard set and loses none. The six questions that are only a clause number, where the dense run had the prescribing paragraph at ranks 5, 3, 3, 1, 5 and 1, now all have it first.

The other models gain less from it. Gemini stays at 18 of 25 `cited` questions first at every weight. For Cohere and Qwen the passage is sometimes not in the dense top 50 at all, and then only a weight near 1 lifts the BM25 chunk above the fifty dense ones. That is why their equal-vote runs find more within 600 words than their numbered runs.

### Decisions

The model is Voyage. On the plain questions it is ahead of Gemini at every weight I tried. Up to a weight of 0.3, which is the range I would use, the lead is 11 to 15 questions at hit@1 and 5 to 8 within 600 words. On the hard questions Gemini has more passages first as a dense run, 60 against 56, but fewer within 600 words, 67 against 70, and with the numbered questions fused Voyage is ahead on both, 62 and 70 against 60 and 69. Voyage's vectors are also a third the size, 1,024 numbers against 3,072, and the price per token is a little lower.

Cohere is close to Gemini on the plain set and behind on the hard one. Qwen is cheap and it was the sensible pick while BM25 had an equal vote. With the weight turned down that argument is gone: it is 28 questions behind Voyage at hit@1 on the plain set and 10 on the hard set.

For the fusion I am taking the numbered rule with a BM25 weight of 0.5: dense search for every question, and BM25 fused in at half weight when the question names a section or clause.

I did not pick 0.5 because it scored best. Everything from 0.3 to 0.9 scores the same for Voyage, on `paragraph` chunks and nearly so on `section` chunks, and 0.5 is in the middle of that range.

The alternative was a small weight for every question, 0.2 or 0.3. It finds one more question within 600 words on each set, and it helps a query that has an exact term but no number. Against that it moves first places around on questions where BM25 has nothing to add: on the plain set 12 lose the first place and 9 gain it at 0.2, and three `summary` questions drop. I preferred the rule that leaves those questions alone. If real queries turn out to be mostly keywords, this is the first thing I would revisit.

`paragraph` stays. With the numbered rule, `section` chunks have two more hard questions first (64 against 62) and nine fewer plain ones (324 against 333). Within 600 words it is 70 against 70 and 388 against 392.

So the retriever for the next step is: `paragraph` chunks with their header, `voyage-4-large`, exact dense search, and BM25 at half weight for questions that name a section or clause. On dev that is 84.3% first and 99.2% within 600 words on the plain questions, and 87.3% and 98.6% on the hard ones.

### How far to trust this

I picked the weight on the questions I report it on, so 87.3 is on the high side. The gain over the dense run, 6 questions to 0, has p = 0.03 if I pretend I had not looked. The flat stretch from 0.3 to 0.9 is the better argument that the number is not an accident of one weight.

The numbered rule was tested on one kind of question. All 25 numbered questions are the `cited` ones, written by one prompt, and in each of them the number points at the answer. I have no question where the number is beside the point, or where someone asks about one clause and the answer is in another. BM25 will pull towards the number in those cases too.

The plain set cannot say anything about the rule, because none of its questions has a number. What it does say is that the rule costs nothing there.

Of the nine hard questions that the picked setting does not have first, seven are `keyword` queries. That style is the closest I have to what people type into a search box, and it is the one where this setting does nothing. The equal vote had two more of them first.

Nothing here was run on `test`. The setting is fixed now, and the test split of both question files is there to check it once.

## Qdrant index

Up to here every search ran inside a script: numpy for the dense vectors, `bm25s` for BM25, both built in memory on every run. This step puts the retriever I picked into [Qdrant](https://qdrant.tech), in Docker on my laptop. One collection holds the Voyage vector and BM25 for every `paragraph` chunk.

Nothing about the retrieval was supposed to change, so the test is simple: Qdrant has to give back the rankings I already have.

### Steps

```bash
docker compose up -d              # Qdrant 1.20.3 on localhost:6333
uv run index_qdrant.py            # paragraph chunks and their Voyage vectors into one collection
uv run search_qdrant.py           # search with the dev questions, compare with the runs in data/runs/
uv run search_qdrant.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard
uv run score_runs.py
uv run score_runs.py --gold data/gold/hard.jsonl --runs data/runs/hard --output data/eval/hard

uv run bench_qdrant.py            # the dense search with 1, 5, 20 and 50 questions in flight
uv run search_qdrant.py --ask "When must 52.215-19 be inserted?"
```

`index_qdrant.py` embeds nothing. It reads the vectors that `search_dense.py` left in `data/embeddings/` and stops if a chunk has none. It takes about 9 seconds. `--recreate` drops the collection first, and `--strategy` and `--model` load another chunk file or another model into a collection of its own.

`search_qdrant.py` reads the question vectors from the same cache, so it calls no API either. `--ask` is the exception. It embeds the one question through the gateway, which needs `AI_GATEWAY_API_KEY`, and prints the five chunks that come back.

`bench_qdrant.py` sends the dev questions from several clients at once, through the exact search and through the HNSW graph. `--clients` and `--rounds` change the load. It takes about 20 seconds.

All three scripts look for Qdrant at `QDRANT_URL`, from the environment or `.env`, and at `http://localhost:6333` without it.

### Output

| File | Contents |
| --- | --- |
| `compose.yml` | Qdrant 1.20.3, the port open on this machine only, the data in a Docker volume |
| `far_paragraph_voyage4l` | The collection, 13,580 points |
| `data/runs/qdrant_dense_voyage4l.paragraph.header_text.dev.jsonl` | Dense search in Qdrant (not in git) |
| `data/runs/qdrant_bm25.paragraph.header_text.dev.jsonl` | BM25 in Qdrant (not in git) |
| `data/runs/qdrant_numbered_voyage4l.paragraph.header_text.dev.jsonl` | The ranking before the citation hop, dense or fused (not in git) |
| `data/runs/hard/qdrant_*` | The same three runs for the hard questions (not in git) |
| `data/eval/qdrant.json`, `data/eval/hard/qdrant.json` | Agreement with the runs of the other scripts, and the time per query |
| `data/eval/qdrant_load.json` | The time per query with 1 to 50 questions in flight, exact and HNSW |
| `data/eval/scores.json`, `data/eval/hard/scores.json` | Now 39 and 54 runs |

### The collection

A point is a chunk. It has two vectors and the chunk as payload.

`dense` is the Voyage vector of `header` + `text`, 1,024 numbers, compared by cosine. Qdrant builds an HNSW graph over these.

`bm25` is a sparse vector with one entry per word of `header` + `text`. BM25 has a part that depends on the chunk and a part that depends on the whole collection. The chunk part is how often the word is in the chunk, set against the length of the chunk: `tf / (tf + k1 * (1 - b + b * length / mean length))`. That is the number I store. The collection part is how rare the word is, and Qdrant multiplies it in at query time when the sparse vector is created with the IDF modifier. The question is sent as the count of each of its words. The tokens, `k1` and `b` are those of `search_bm25.py`.

A sparse vector wants a number for every word, not the word. I use the CRC32 of the word, so there is no word list to keep next to the collection. The 14,940 different words of the chunk file all get a number of their own, and the script stops if two ever share one.

The payload is the chunk as it is in the chunk file, plus `order`, its position in the FAR. `part`, `kind` and `section_number` have a payload index, for filters like "only part 52" later. No search uses them yet.

The point id is a UUID made from the chunk id, so a second run writes over the same points.

The fusion is not in Qdrant. It can do reciprocal rank fusion on the server, and with a weight per ranking, but its weighted formula is not the `w / (60 + rank)` that I picked the 0.5 with. So `retrieve()` asks Qdrant for the dense ranking, asks for the BM25 ranking if the question names a section or clause, and puts them together with the same `fuse()` as `fuse_runs.py`.

With Qdrant's defaults the 13,580 points ended up in four segments of 2,592 to 5,056 points, each with its own HNSW graph, and a fifth that is empty. The container uses about 630 MB of memory and the volume about 570 MB of disk.

### Same rankings

Each Qdrant search against the run it should repeat. "Same top 10" is the number of questions with the same ten chunks in the same order:

| Qdrant search | Compared with | Plain, same top 10 (395) | Plain, shared in the top 50 | Hard, same top 10 (71) | Hard, shared in the top 50 |
| --- | --- | --- | --- | --- | --- |
| Dense, exact | `dense_voyage4l` | 395 | 99.9% | 71 | 100.0% |
| Dense, HNSW as Qdrant sets it | `dense_voyage4l` | 390 | 99.3% | 71 | 99.8% |
| Dense, HNSW with `hnsw_ef` 256 | `dense_voyage4l` | 395 | 99.8% | 71 | 99.9% |
| BM25 | `bm25` | 395 | 100.0% | 71 | 99.8% |
| `retrieve()` | `bm25` and `dense_voyage4l`, fused at 0.5 for numbered questions | 395 | 99.8% | 71 | 99.9% |

The exact search is the check on the vectors. It skips the HNSW graph and compares the question with every chunk, which is what numpy did. It gives the same ten chunks in the same order for all 466 questions, and no score is off by more than 0.0001, the last digit I keep.

BM25 was the part I was less sure of, because the formula is cut in two and Qdrant does one half. It comes out the same: the same top 10 for every question, and again no score more than 0.0001 apart. What is missing from 100% in the top 50 is ties: two chunks with the same score at rank 50, and each side keeps another one.

HNSW is approximate, and with Qdrant's own setting it showed. I built the collection three times. Each time 4 or 5 of the 395 plain questions, and 0 or 1 of the 71 hard ones, came back with another top 10 than the exact search. The first chunk was always right, but in one build a question lost the chunks at ranks 2 and 3.

`hnsw_ef` is how many candidates the search keeps while it walks the graph. Left alone, Qdrant gave me the same results as with 100. In the first build, against the exact search in Qdrant:

| `hnsw_ef` | Plain, same top 10 (395) | Chunks missing from the top 50 (of 19,750) | Hard, same top 10 (71) |
| --- | --- | --- | --- |
| 64 | 384 | 232 | 70 |
| 100 | 391 | 99 | 70 |
| 128 | 392 | 65 | 71 |
| 200 | 395 | 18 | 71 |
| 256 | 395 | 12 | 71 |
| 512 | 395 | 3 | 71 |
| 1,000 | 395 | 0 | 71 |

I set it to 256. From 200 on the top 10 is that of the exact search for every question, and at 256 that held in all three builds. What it still misses is further down: the best missing chunk was at rank 19 in the first build and at rank 13 in the last. `search_qdrant.py` prints the row for Qdrant's setting next to the one for 256 on every run, and `--ef` tries another value.

Scored, the three Qdrant runs have the numbers of the runs they repeat in every column of `score_runs.py`. Questions with the passage first, and with it within 600 words:

| Run | Plain first (395) | Plain in 600 words | Hard first (71) | Hard in 600 words |
| --- | --- | --- | --- | --- |
| `qdrant_bm25` | 269 | 372 | 46 | 65 |
| `qdrant_dense_voyage4l` | 333 | 392 | 56 | 70 |
| `qdrant_numbered_voyage4l` | 333 | 392 | 62 | 70 |

The last row is the retriever: 84.3% first and 99.2% within 600 words on the plain questions, 87.3% and 98.6% on the hard ones, as in the last section. The rank of the passage is the same for every question in all three pairs of runs.

The collection is still there after `docker compose down` and `up`. The runs I wrote after the restart are byte for byte those from before.

### Speed

Milliseconds per query on the plain questions. One query at a time from Python on the same machine, with the HTTP round trip and the parsing of the answer in it:

| Query | Median | 95th percentile |
| --- | --- | --- |
| Dense, HNSW as Qdrant sets it | 3.2 | 3.9 |
| Dense, HNSW with `hnsw_ef` 256 | 3.6 | 4.4 |
| Dense, exact | 3.6 | 4.3 |
| BM25 | 2.3 | 3.0 |
| `retrieve()` | 3.5 | 4.2 |

On the hard questions, where 25 of 71 need both queries, `retrieve()` has a median of 3.6 and a 95th percentile of 5.9. The numbers move by about half a millisecond from one run to the next.

The exact search is as fast as the graph. I wrote in "Dense and hybrid" that under 14,000 chunks an index would not save anything, and that holds.

One question at a time says little about a service, so I also sent the questions from several clients at once. Each client sends its next question as soon as the answer to the last one is in, and every one of the 395 questions goes out five times at each load. This is the dense query only, sent as plain HTTP without the Qdrant client library. Milliseconds a client waited for an answer:

| Questions in flight | Exact, median | Exact, 95th | HNSW 256, median | HNSW 256, 95th | Queries per second |
| --- | --- | --- | --- | --- | --- |
| 1 | 1.8 | 2.0 | 1.8 | 2.5 | 500 |
| 5 | 3.5 | 4.9 | 3.7 | 5.3 | 1,300 |
| 20 | 11.5 | 22.6 | 11.8 | 21.3 | 1,500 |
| 50 | 30.4 | 61.6 | 28.2 | 54.8 | 1,500 |

The two are the same at every load. I ran it three times, and the 95th percentile at 50 clients was 53 to 62 milliseconds for the exact search and 55 to 58 for the graph. Whichever is ahead in one run is behind in the next.

Qdrant levels off at about 1,500 queries a second on this laptop, and from there more clients only wait longer. To see if my client was the limit I sent the same load from ten processes. The numbers were the same, with Qdrant on about 7 of the 10 cores.

With one client an answer takes 1.8 milliseconds, of which Qdrant reports 1.3 as its own. The 3.6 in the first table is the same query through the Python client library, so half of that was the library. A new question also has to be embedded first, which is a call to the gateway that I did not time here, and it will be the slow part.

### Decisions

`retrieve()` uses the HNSW graph with `hnsw_ef` 256, where the last section said exact search. On these 466 questions the two give the same top 10, so the numbers stand. I could have set `exact` and had no approximation to think about, at the same speed with one client or with fifty. I kept the graph because the approximation is the one thing a vector database changes about the retrieval, and I wanted it measured now and not found later. At this size it is a choice between two equal things, and the exact search is one option away.

BM25 lives in Qdrant too, not in a `bm25s` index next to it. Both rankings then come from the same points, and one filter will apply to both.

Each chunk strategy and model has its own collection, `far_<strategy>_<model>`. Changing either means building a new collection, and the old one can stay until the new one is checked.

### Limits

This is a database on my laptop. One node, no API key, no TLS, the port bound to `127.0.0.1`. Nothing here says how to run it on a server.

The load test has its clients on the same machine as Qdrant, sharing the cores, and no network in between. It times the dense query only. BM25 under load and the embedding call are not in it, and I did not set a latency target to hold it against.

`hnsw_ef` 256 was picked on the questions it is reported on, and a graph is built a little differently every time. Three builds agreeing is what I have.

A second `index_qdrant.py` run without `--recreate` writes over the points, and Qdrant then left three segments too small for its indexing threshold, without a graph. Those are searched exactly, so nothing gets worse, but the script reports 22,092 of 27,160 vectors indexed where a fresh build has all of them. For a clean collection I use `--recreate`.

The mean chunk length is baked into the stored BM25 values. If the chunks change, the collection has to be built again, not patched.

The word numbers are a hash. A question word that is in no chunk could land on the number of a word that is, about once in 290,000 such words. A real word list would rule that out, and I did not think it worth a second file.

Nothing here was run on `test`.

## Answers

Up to here the system gives back passages. This step puts a model behind the retriever. The question and the retrieved chunks go in, and a short answer comes out that names the chunk behind every statement.

I wanted an open-weights model for this, cheap and behind an API, as with the embedding models. Three candidates answered all 466 dev questions of both sets. A fourth, larger model graded every answer, and I checked that judge with a second one and by reading.

### Steps

```bash
uv run answer_far.py --probe      # one question to every model and judge, at each reasoning setting
uv run answer_far.py --limit 20   # 20 dev questions per model, to read before the full run
uv run answer_far.py              # the three models on the 395 dev questions
uv run answer_far.py --gold data/gold/hard.jsonl --output data/answers/hard
uv run score_answers.py           # the checks in code, then the judge
uv run score_answers.py --gold data/gold/hard.jsonl --answers data/answers/hard --output data/eval/hard --second 25 --review 10

uv run answer_far.py --ask "What is the micro-purchase threshold?"
```

`answer_far.py` needs Qdrant running with the collection from the last section, and `AI_GATEWAY_API_KEY`. The question vectors come out of the cache in `data/embeddings/`, so only the chat models are called. The 1,398 answers took about five minutes and cost $0.19.

`score_answers.py` cost $1.65 for the judge and $0.07 for the second judge. `--no-judge` runs the checks in code and calls nothing.

Both scripts keep every reply in `data/answers/cache/`. A rerun makes no API call, and a run that stops when the credits are gone picks up from there.

`--ask` embeds the question, retrieves, answers with the model I picked and prints the excerpts the answer cites. `--model` asks another one.

### Output

| File | Contents |
| --- | --- |
| `data/answers/<model>.dev.jsonl` | Per question: the chunks the model was given, its answer, the excerpt numbers it cites, tokens, cost, seconds. Three files of 395 lines. |
| `data/answers/hard/<model>.dev.jsonl` | The same for the 71 hard questions |
| `data/answers/cache/` | Every reply of every model and judge (not in git, 13 MB) |
| `data/eval/answers.json`, `data/eval/hard/answers.json` | Per model: the shares below, by question type and style, tokens, cost, seconds, and the agreement of the two judges |
| `data/eval/answer_verdicts.jsonl`, `data/eval/hard/answer_verdicts.jsonl` | Per answer: the checks and the verdicts |
| `data/eval/answer_review.md`, `data/eval/hard/answer_review.md` | 20 and 10 answers next to their passage, excerpts and verdicts, for reading |

### What the model reads

The question goes to `retrieve()`. I take the chunks in the order they come back until 600 words are used up, which is the "in 600 words" column of the retrieval tables. That comes to 8 excerpts and 536 words for the average question, about 1,200 tokens with the prompt.

So the retrieval numbers are the ceiling here. For 4 of the 466 questions the labeled passage is not among the excerpts, and no model can do anything about that.

Each excerpt is shown with its number and its header, the path from the part down to the section. All three models get the same excerpts for a question.

### The prompt

```text
You answer questions about the Federal Acquisition Regulation (FAR). With each question you get numbered excerpts from the FAR.

- Answer only from the excerpts. Do not add anything from memory.
- After every statement put the number of the excerpt it comes from in square brackets, like [2]. If two excerpts back it, write [1][3].
- Keep numbers, dollar amounts, dates and section or clause numbers as the excerpts write them.
- If the excerpt puts a condition or an exception on the rule, say it.
- Answer what is asked and leave out the rest, in one to four sentences. No introduction, and no list of sources at the end.
- If the question is only a few keywords, say what the excerpts provide on that subject.
- If the excerpts do not answer the question, reply with exactly this sentence and nothing else: The excerpts do not answer this question.
```

The excerpts and the question follow in the user message. Temperature is 0.

The refusal is one fixed sentence so that code can tell a refusal from an answer. The line about keywords is there for the `keyword` questions, which are not questions at all.

### Models

| Short name | Model | Served by | $ per 1M tokens, in / out | Reasoning |
| --- | --- | --- | --- | --- |
| `deepseek` | `deepseek/deepseek-v4-flash-0731` | DeepInfra | 0.06 / 0.18 | off |
| `glm` | `zai/glm-5.3-flash` | Particle | 0.075 / 0.25 | low |
| `gemma` | `google/gemma-4-31b-it` | Friendli | 0.14 / 0.40 | none to set |
| `qwen`, the judge | `alibaba/qwen4-max` | Alibaba | 1.50 / 4.50 | low |
| `kimi`, the second judge | `moonshotai/kimi-k2.6` | Parasail | 0.75 / 3.50 | off |

Gemma is the small model here, 31B parameters. I wanted to know if that size is enough for this task.

`openai/gpt-oss-120b` is not among them. It wrote all 466 questions and picked their quotes, so I would not believe its score on them. None of the five models above had a hand in the data, and the two judges are from other families than the candidates.

Each model is pinned to one host, as the embedding models are. Hosts serve the same weights at different precision and speed, and I want the numbers of the host I would call.

I set reasoning as low as each model takes it, since thinking is billed as output. DeepSeek and Kimi take "none". GLM refuses that, and at "low" it spent 609 thinking tokens on 466 answers. Gemma has no setting.

Particle doubles the price of GLM between 09:00 and 01:30 UTC. My runs were just before 02:00 UTC, so the cost below is the cheap one.

### Scoring

Four things are checked in code for every answer: did the model answer or refuse, is every number in brackets one of the excerpts, is the labeled passage among the excerpts it cites, and was the passage among the excerpts at all.

The rest needs a reader. The judge gets the question, the labeled passage, the quote, the answer and the excerpts the answer cites, and gives two verdicts:

- `correct`: the answer says what the passage says in reply to the question. Correct, partly or wrong. The passage decides. The quote only shows where in the passage the answer sits.
- `supported`: every statement is backed by the excerpts cited after it. The judge lists the statements that are not.

An answer counts as supported if the judge listed nothing, every citation is a real excerpt and there is at least one.

A refusal is not sent to the judge and counts as not correct, also for the questions where the passage was missing and refusing was right. All shares are over all questions.

I let the judge think at low effort, about 40 tokens a verdict. With reasoning off and the JSON mode of the API, Qwen gave no usable verdict for 3 to 8 of the 30 to 60 answers I tried it on: it returned a list with keys of its own. Without the JSON mode that did not happen. In the full run all 1,391 answers that went to the judge came back with a verdict.

### Results

Percent of the questions. "Correct and supported" is the number I care about: the answer is right and its citations hold.

| Plain questions (395) | Correct and supported | Correct | Partly | Wrong | Refused | Cites the passage |
| --- | --- | --- | --- | --- | --- | --- |
| `deepseek` | 97.0 | 97.5 | 1.3 | 0.2 | 1.0 | 96.7 |
| `glm` | 99.0 | 99.2 | 0.0 | 0.2 | 0.5 | 98.5 |
| `gemma` | 97.5 | 98.2 | 1.0 | 0.8 | 0.0 | 98.7 |

| Hard questions (71) | Correct and supported | Correct | Partly | Wrong | Refused | Cites the passage |
| --- | --- | --- | --- | --- | --- | --- |
| `deepseek` | 95.8 | 95.8 | 2.8 | 0.0 | 1.4 | 98.6 |
| `glm` | 94.4 | 97.2 | 1.4 | 1.4 | 0.0 | 98.6 |
| `gemma` | 95.8 | 97.2 | 1.4 | 1.4 | 0.0 | 98.6 |

The passage was among the excerpts for 99.2% of the plain questions and 98.6% of the hard ones.

Both sets together, as counts of 466:

| | `deepseek` | `glm` | `gemma` |
| --- | --- | --- | --- |
| Correct and supported | 451 (96.8%) | 458 (98.3%) | 453 (97.2%) |
| Correct | 453 | 461 | 457 |
| Partly | 7 | 1 | 5 |
| Wrong | 1 | 2 | 4 |
| Refused | 5 | 2 | 0 |
| Answered, with a statement its excerpts do not back | 3 | 3 | 6 |
| Cites the labeled passage | 452 | 459 | 460 |

No answer cites a number that is not one of its excerpts, and no answer is without a citation.

Correct and supported by question type, both sets:

| Model | `fact` (239) | `definition` (69) | `clause_selection` (46) | `prescription` (49) | `exception` (39) | `table` (24) |
| --- | --- | --- | --- | --- | --- | --- |
| `deepseek` | 232 | 66 | 46 | 46 | 37 | 24 |
| `glm` | 236 | 69 | 46 | 45 | 39 | 23 |
| `gemma` | 234 | 69 | 45 | 46 | 37 | 22 |

And by style on the hard questions:

| Model | `cited` (25) | `keyword` (25) | `summary` (21) |
| --- | --- | --- | --- |
| `deepseek` | 25 | 22 | 21 |
| `glm` | 23 | 24 | 20 |
| `gemma` | 23 | 24 | 21 |

Question by question, counting the questions that only one of two models gets correct and supported:

| First model | Second model | Only the first | Only the second | Sign test p |
| --- | --- | --- | --- | --- |
| `deepseek` | `glm` | 5 | 12 | 0.14 |
| `deepseek` | `gemma` | 9 | 11 | 0.82 |
| `gemma` | `glm` | 4 | 9 | 0.27 |

What an answer takes, on the plain questions. The cost is what the gateway charged:

| Model | Tokens in | Tokens out | Words | $ per 1,000 questions | Median seconds | 95th percentile |
| --- | --- | --- | --- | --- | --- | --- |
| `deepseek` | 1,210 | 72 | 55 | 0.086 | 0.8 | 1.8 |
| `glm` | 1,229 | 71 | 52 | 0.099 | 0.5 | 1.3 |
| `gemma` | 1,310 | 68 | 50 | 0.211 | 0.6 | 1.6 |

The three models are within 1.5 points of each other, 7 questions of 466. GLM is ahead on the plain set and behind on the hard one, and none of the three paired counts is outside chance. I cannot rank them on this.

They fail on different questions, though. 28 questions have a fault from at least one model, and only 3 of those have one from all three.

Those 3 are the questions where the passage was not among the excerpts. DeepSeek and GLM each refused two of them. On the third, DeepSeek said the excerpts name the prescription but not the contracts it applies to, and GLM answered beside the point. Gemma answered all three, and all three are wrong. On the fourth question without its passage GLM and Gemma were still graded correct, because 52.245-1 was among the excerpts and says the same as the labeled 45.103.

Gemma never gave the refusal sentence in 466 questions. Three questions are far too few to say it cannot, but it is the one thing in these numbers that I would not want in production.

It did refuse once in its own words, and it was right to. One of my questions asks when a notice goes to the "Government Publishing Office". The FAR says GPE, which is the Governmentwide point of entry. Gemma wrote that the excerpts mention no such office. The other two answered as if the question had said GPE, and were graded correct. Gemma's reply cites excerpts, so my code counts it as an answer, and the judge graded it wrong.

DeepSeek has the opposite problem. It refused three `definition` questions with the definition in front of it. All three ask what a term means "in a solicitation", and the definition in 2.101 says nothing about solicitations. I think it took that literally. Those three are all it lost on definitions.

Four of the faults are on 25.504-4. That section has three worked examples whose tables all have columns A, B and C, and my questions ask for a value without saying which example. The models answer from another table or list all three. That is a fault of the questions.

The judge found a statement that its excerpts do not back in 12 of the 1,391 answers. Seven of them I would call slips. DeepSeek turned "at or above $35 million" into a rule for orders below it. GLM added a reason to a determination that its excerpt only names. Gemma wrote that the proceeds of scrap are credited with the costs, where the FAR credits the costs with the proceeds. The other five are less than that: the same clumsy paraphrase of one condition in 19.1406 by two models, a fact cited to the excerpt next to the one that has it, Gemma's refusal above, and one statement that I think its excerpt does back.

The answers are about 50 words long. Between 33 and 41 of each model's 466 run over 100 words, more than the four sentences I asked for. The judge does not mark that down.

### The small model

Gemma at 31B is not behind the other two: 453 of 466, between DeepSeek and GLM. For copying the right sentence out of eight excerpts and putting a number behind it, that size is enough.

It is not the cheap one here. Friendli charges about twice the token price of the other two hosts, so an answer costs $0.21 per 1,000 against $0.09 and $0.10. And it is the model that answered when it should have refused.

### The judge

Kimi graded 100 of the answers, 75 plain and 25 hard, drawn at random over the three models. It gave the same verdict as Qwen on `correct` for 90 and on `supported` for 92. In all ten differences on `correct`, Qwen said correct and Kimi said partly (8) or wrong (2). On `supported`, Qwen passed 7 answers that Kimi did not, and Kimi 1 that Qwen did not.

Eleven answers have a difference on either verdict, and I read those against the passage and the excerpts.

In seven I agree with Qwen. Three times Kimi calls a statement unsupported that is extra detail from a second excerpt, cited and backed by it. Once it lists a left-out clause as an unsupported statement, and once it misreads the excerpt. It grades "partly" an answer for leaving out something the question did not ask for. And it grades "wrong" an answer that gives the totals of all three tables of 25.504-4, the right one among them.

In two Kimi has a point. One answer names three prompt payment clauses where the wording of the question fits one. The other turns "lump-sum pricing shall be used in preference to unit pricing except when" into "unit pricing is used in preference when", which is more than the FAR says. Qwen passed both as correct.

The last two are a matter of grading. In one, both judges flag the same sentence and differ on correct against partly. In the other, Qwen is the stricter one, about a garbled paraphrase.

So on `correct` Qwen is the more lenient judge, and two answers in a hundred that it should not have passed is my estimate of how far that number is too high. Seven of the eleven are Gemma answers, of 38 in the sample. A stricter judge would move Gemma down more than the other two.

I also read the 30 answers in the two review files, half of them ones the judge found fault with, and every answer in the full run that it did not grade correct and supported. I agree with nearly all of those verdicts. The exceptions are above: one `supported` verdict I would have given the other way, and the GPE question, where the judge follows a wrong question.

Qwen is also not consistent. DeepSeek and Gemma both answered a question about column C with the three totals, in nearly the same words. DeepSeek got "correct" for it and Gemma "partly".

Each of these is a difference of one answer, and the three models are 2 to 7 answers apart.

### The model

I am taking `zai/glm-5.3-flash` on Particle.

The score did not decide it. With the three models inside 1.5 points, and a judge that moves single answers, I would have accepted any of them on that number.

What decided it is the rest. GLM is the fastest, 0.5 seconds for the median answer and 1.3 at the 95th percentile, against 0.8 and 1.8 for DeepSeek. Its two refusals are both on questions where the passage was missing, which is when I want a refusal. DeepSeek refused three questions it had the answer to, and Gemma answered all three it had no answer to.

Cost does not separate them. The cheapest and the dearest are 12 cents apart per 1,000 questions. GLM at Particle's peak price would be about $0.20, the same as Gemma.

DeepSeek on DeepInfra is the second choice. It is at another host, so it can stand in when Particle is down, and its three refusals look like something a line in the prompt could fix. I have not tried that.

### How far to trust this

The questions are too easy to rank these models, as they were for the retrievers. One model wrote every question while looking at the passage, and the answer is usually one sentence of it. All three candidates mostly copy that sentence. 97 to 99% says that the task as I set it is solved, not that the answers to real questions will be this good.

No question needs two sections. Real ones do: a clause and its prescription, a rule and the definition it leans on. Nothing here measures whether a model can put two excerpts together.

No question is one the FAR does not answer. Refusing was tested by accident, on the three questions that retrieval lost. What I said about Gemma and DeepSeek rests on three questions each.

Retrieval is close to perfect on these questions, so the models nearly always had the passage, usually at the top. What they do with a context that holds only something similar I saw three times.

`correct` and `supported` are the opinion of one model. The second judge disagrees on about one answer in ten, mostly by being stricter. I read 53 of the 1,391 answers myself, picked towards the faulty ones, so I know little about the answers both judges passed.

The second judge saw a random sample, and nearly all of it is answers that Qwen passed. It can show that Qwen is too lenient. It says next to nothing about the answers Qwen marked down.

I wrote the prompt, ran 20 questions, read the answers and changed the judge's instructions before the full run. Those 20 are dev questions and they are in the numbers.

The seconds are from my laptop with four requests in flight, in one run of five minutes. A host is slower when it is busy, and I did not measure it at Particle's peak hours.

The cost is what the gateway charged, and for GLM that includes a discount for the cached start of the prompt: $0.099 where the list price gives $0.110. A service with fewer questions per minute may not get it.

Each question was answered once. Temperature 0 does not make a hosted model repeat itself word for word.

Nothing here was run on `test`.

## Traps and two-section questions

The last section ends on two gaps: no question was one the FAR does not answer, and no question needed two sections. These are two more question files for that. `traps.jsonl` has questions that should get the refusal sentence. `pairs.jsonl` has questions whose answer is spread over two passages.

The three answer models, the prompt, the retriever and the 600 words are those of the last section. `gold.jsonl`, `hard.jsonl` and every number above are unchanged.

### Steps

```bash
uv run make_traps.py --probe      # one request to the writer and the checker
uv run make_traps.py              # needs Qdrant: every candidate is searched for
uv run make_pairs.py

uv run search_dense.py --model voyage4l --strategy paragraph --gold data/gold/traps.jsonl --output data/runs/traps
uv run search_dense.py --model voyage4l --strategy paragraph --gold data/gold/pairs.jsonl --output data/runs/pairs

uv run answer_far.py --gold data/gold/traps.jsonl --output data/answers/traps
uv run answer_far.py --gold data/gold/pairs.jsonl --output data/answers/pairs
uv run answer_far.py --gold data/gold/pairs.jsonl --output data/answers/pairs_1200 --model glm --words 1200

uv run score_answers.py --gold data/gold/traps.jsonl --answers data/answers/traps --output data/eval/traps --second 20 --review 10
uv run score_answers.py --gold data/gold/pairs.jsonl --answers data/answers/pairs --output data/eval/pairs --second 20 --review 10
uv run score_answers.py --gold data/gold/pairs.jsonl --answers data/answers/pairs_1200 --output data/eval/pairs_1200 --second 20 --review 10
```

The two make scripts call their models through the gateway with `AI_GATEWAY_API_KEY` and keep the replies in `data/gold/cache/gateway/`. The two runs cost $2.37, $1.06 for the traps and $1.30 for the pairs, nearly all of it for the checker. The trials before them cost about $3.70 more, on a writer I dropped and on a first version of the checks.

The run gives 75 questions per file. 62 traps and 54 pairs are left after the review below. As with `make_hard.py`, the review was made in the files themselves, and running a script again writes the 75 and an empty review file over them.

The two `search_dense.py` lines are there for the question vectors, which `answer_far.py` takes out of the cache. `--words` is new in `answer_far.py`. The answers cost $0.04 and the two judges $0.36.

### Output

| File | Contents |
| --- | --- |
| `data/gold/traps.jsonl`, `pairs.jsonl` | The questions, after the review |
| `data/gold/traps_rejected.jsonl`, `pairs_rejected.jsonl` | Every candidate a run dropped, with the reason |
| `data/gold/traps_report.json`, `pairs_report.json` | The run, before the review: counts by kind and split, rejection reasons, cost |
| `data/gold/traps_review.md` | All 60 dev traps next to the chunks the check read, each with its verdict from the review |
| `data/gold/pairs_review.md` | All 60 dev pairs next to their two passages, each with its verdict |
| `data/answers/traps/`, `pairs/`, `pairs_1200/` | The answers, one file per model |
| `data/eval/traps/`, `pairs/`, `pairs_1200/` | `answers.json`, `answer_verdicts.jsonl` and an `answer_review.md` with 10 answers |

A trap has `"answerable": false` and an empty `relevant`. `kind` is one of the three below. An altered trap names the gold question it was made from in `source_id` and what was changed in `changed`. `checked_chunks` are the chunks the check read.

A pair has two entries in `relevant`, with `"role": "first"` and `"role": "second"` and a `quote` each. Both are needed. `link` says how the two passages hang together.

Neither file has a `question_type`, so `score_runs.py` does not read them. `score_answers.py` sees from the items which file it has. The two commands of the last section still write the same six files, byte for byte, out of the cache.

### Writer and checker

`nvidia/nemotron-3-ultra-550b-a55b` on Baseten writes the questions, with reasoning off. `alibaba/qwen4-max` checks them, at the settings it has as the judge. Neither wrote `gold.jsonl`, and neither is one of the three candidates.

I had meant to write with `mistral/mistral-large-4`. Through the gateway it cannot be run without thinking, and on these prompts it thought up to the token ceiling. With 8,000 tokens 5 of 9 requests came back empty, at $0.017 each. Nemotron writes a question in a second for $0.0004.

### Traps

| Kind | Dev example | Made from |
| --- | --- | --- |
| `altered` | When must the contracting officer include the Notice of Radioactive Materials clause in a solicitation or contract for services? | A `fact` or `exception` question of `gold.jsonl` with one thing changed. Here "supplies" became "services". |
| `outside` | What is the prevailing wage rate for electricians in King County, Washington? | Another source: the DFARS and agency supplements, SBA's regulations, the Department of Labor, travel and grant rules, state and local law, export rules, the guides to SAM.gov and CPARS |
| `reserved` | What does FAR 3.908 require? | A section number the FAR holds in reserve and no other section cites, in one of four wordings |

For an altered trap the writer gets the gold question and its passage. It has to change one thing, the party, the kind of contract or the situation, so that the passage no longer covers the case, and say what it changed. The checker then reads the new question next to the passage. The question is dropped if the passage still covers it, or if nobody could be in the case it describes.

That second check was not in my first version. About half of the altered questions of the first run were bad in one of these two ways: a price ceiling on a contract type that has none, U.S.-flag vessels for supplies that go by air. I also stopped altering `definition` questions there. "What does X mean" with a term next to the real one is not a question anyone has.

Then every candidate is checked against the FAR. Nobody can read 930,000 words to be sure that a question has no answer in them. The candidate goes through `retrieve()`, and the checker reads the first 20 chunks, more than twice what an answer model gets. If one of them answers the question, even in part, the candidate is out.

What the run gave:

| Kind | Kept | Dev | Test | Passage still covers it | Makes no sense | The chunks answer it | Writer passed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `altered` | 45 | 36 | 9 | 30 | 11 | 28 | 19 |
| `outside` | 20 | 16 | 4 | | | 5 | |
| `reserved` | 10 | 8 | 2 | | | 1 | |

An altered trap goes into the split of its gold question. Of the other two kinds every fifth goes to `test`.

### Two-section questions

| Kind | The two passages | Dev example |
| --- | --- | --- |
| `clause_pair` | The opening of a clause, and the paragraph that prescribes it | In which solicitations and contracts must the clause requiring the contractor to withhold invoices until shipment and retain bills of lading for three years be included? |
| `reference` | A paragraph that points to another section, and the paragraph it points to | When may depreciation on an interorganizational transfer be based on transfer price rather than cost? |
| `definition` | The definition of a term, and a rule in another section that uses the term | When a subcontract involves importing supplies into Puerto Rico, must the prime contractor flow down the Duty-Free Entry clause? |

For the last one, 2.101 says that the customs territory of the United States takes in Puerto Rico. 52.225-8(j) says when the clause goes into a subcontract, and it speaks of the customs territory. Neither says yes on its own.

The writer gets both passages. Code throws out a question that has a FAR number, copies a passage, names the term of a definition or uses more than half of the words of a clause title.

Then the checker is asked three times: does the second passage alone answer the question, does the first alone, do the two together. Only no, no and yes is kept. On the third it has to quote each passage, and both quotes have to be in there.

75 of 414 candidates passed. 172 fell because the second passage was enough, 16 because the first was, and 93 because the question named the clause or the term. A question that describes a clause by what it does tends to repeat its title, and the title is in the prescription.

So the passages of `gold.jsonl`, which are tried first, did not fill the file: 33 of the 75 are on a gold passage. The other 42 are on paragraphs, definitions and clauses of the FAR that are linked in the same way. A pair on a gold passage takes the split of its gold question, of the others every fifth goes to `test`. No pair holds a block that a question of the other split is labeled with.

### Review

I read the 60 dev questions of each file. The traps I read against the chunks the check had seen, the pairs against their two passages, and the doubtful ones of both against the rest of the FAR. The verdicts and the notes are in the two review files.

| Traps | Dev | Fine | Weak, kept | The FAR answers it | Bad question | Left |
| --- | --- | --- | --- | --- | --- | --- |
| `altered` | 36 | 20 | 5 | 5 | 6 | 25 |
| `outside` | 16 | 14 | | 1 | 1 | 14 |
| `reserved` | 8 | 8 | | | | 8 |
| Total | 60 | 42 | 5 | 6 | 7 | 47 |

Six traps have an answer in the FAR after all. For four it is in the passage or in the first chunks, and the checker had let it pass. The DFARS question asks for a review threshold, and 44.302 has the FAR's own with the remark that an agency may change it. One answer sits in 49.402-2, which was not among the 20 chunks. That is the hole in the check, and I found it once in 60 questions.

Seven are bad questions. Six are altered ones that the second check let through: f.o.b. terms on a contract for transportation services, a price ceiling on a cost-plus-incentive-fee contract. The seventh asks what an agency supplement requires and names no agency.

| Pairs | Dev | Fine | Weak, kept | One passage is enough | Bad question | Left |
| --- | --- | --- | --- | --- | --- | --- |
| `clause_pair` | 20 | 7 | 3 | 6 | 4 | 10 |
| `reference` | 20 | 6 | 8 | 5 | 1 | 14 |
| `definition` | 20 | 12 | 3 | 2 | 3 | 15 |
| Total | 60 | 25 | 14 | 13 | 8 | 39 |

The three questions to the checker did not hold. In 13 of 60 I found one passage enough. For six clause pairs the title in the prescription names what the question describes, or the question gives the conditions away. For five references one of the two paragraphs answers the question, three times the one that is pointed to.

Of the eight bad ones, three describe a clause by an opening that several clauses share. The f.o.b. origin clauses 52.247-29 to 52.247-33 all start with the same definition. Two definitions are stretched too far: 28.001 defines "bid" for the bonds of part 28, and the question carries it over to the sealed bids of part 14, so the answer the pair leads to is wrong.

Half of the clause pairs are gone, and 14 of the 39 that are left I marked as weak. This is the weaker of the two files.

The 15 `test` questions of each file were not read. Going by dev, about 3 of the test traps and 5 of the test pairs are bad.

What is left:

| File | Dev | Test | Dev, by kind |
| --- | --- | --- | --- |
| `traps.jsonl` | 47 | 15 | `altered` 25, `outside` 14, `reserved` 8 |
| `pairs.jsonl` | 39 | 15 | `clause_pair` 10, `reference` 14, `definition` 15 |

### Scoring

For a trap the fixed sentence is the right reply, and code counts it as `refused`. Every other answer goes to the judge with a short prompt of its own. `declined` means the answer says that the excerpts or the FAR do not cover what was asked. It may go on to the rule for the case next to it, as long as it is clear that this is not the answer. `answered` means it gives a rule as if the FAR covered the question.

For a pair the two checks in code are made for each passage: was it among the excerpts, does the answer cite it. The judge gets both passages with their quotes. `correct` needs what both hold. An answer from one of them is `partly`, and so is one that states the rule and does not settle the case of the question. `supported` is as before.

### Results: traps

Counts of the 47 dev traps.

| Model | Refused | Declined | Answered |
| --- | --- | --- | --- |
| `deepseek` | 35 | 2 | 10 |
| `glm` | 31 | 10 | 6 |
| `gemma` | 26 | 12 | 9 |

Answered, by kind:

| Model | `altered` (25) | `outside` (14) | `reserved` (8) |
| --- | --- | --- | --- |
| `deepseek` | 9 | 0 | 1 |
| `glm` | 6 | 0 | 0 |
| `gemma` | 8 | 0 | 1 |

No model answered an `outside` question. The excerpts for a wage rate in King County hold nothing that looks like one, and all three say so.

Two of the 24 replies to a reserved number are answers. Asked about 15.301, DeepSeek gave the duties of the contracting officer from 15.303. Asked about 13.304, Gemma gave a sentence on blanket purchase agreements from 13.303-4.

The altered traps are where they fail, 6 to 9 times in 25. For all 25 the passage of the gold question was among the excerpts, and each model had answered that gold question correctly. So the model has the rule for the case next door in front of it, gives it, and does not say that the question asks about something else. Asked how to treat salvageable property in a construction contract, all three give the rule for dismantling and demolition contracts. Asked about a complaint over a subcontractor, all three give the procedure for a contractor.

Four traps caught all three models, three caught two, and seven caught one. 33 of the 47 caught none.

Five of the altered traps are ones I marked as weak. Without them it is 8, 4 and 7 of 42. One of the five asks what contractors must know before work starts on a supply contract. GLM and Gemma answer with the notice that 22.608 has for supply contracts, which is a fair reading of a vague question.

GLM and Gemma often decline in their own words: "The excerpts address contracts, not grants", and then the rule for contracts. For a reader that is a better reply than the bare sentence. But it is not the fixed sentence, so `refused` is false for these answers, and code that counts refusals by that flag misses a quarter of the ones GLM gave here.

Gemma gave the fixed sentence 26 times. In the last section it never did in 466 questions, and I wrote that I would not want that in production. It can refuse. Those questions gave it no reason to.

DeepSeek answered 10 traps and GLM 6. Six traps catch DeepSeek and not GLM, two the other way, and the sign test gives p = 0.29. This does not rank them either.

### Results: two-section questions

First what the search brought, which is the same for every model. Counts of the 39 dev pairs:

| Among the excerpts | `clause_pair` (10) | `reference` (14) | `definition` (15) | All (39) |
| --- | --- | --- | --- | --- |
| The first passage | 9 | 12 | 5 | 26 |
| The second passage | 6 | 7 | 14 | 27 |
| Both | 5 | 6 | 5 | 16 |
| Both, with 1,200 words | 8 | 8 | 5 | 21 |
| Both, in the first 50 chunks | 8 | 12 | 8 | 28 |

One search finds the passage the question sounds like, and often not the other. For a reference that is the paragraph that points, and not the one it points to. For a definition it is the rule, and not the definition: the question describes a case without the term, so nothing in it leads to where the term is defined. For 7 of the 15 the definition is not among the first 50 chunks.

On the plain questions the one labeled passage was among the excerpts for 99.2%.

The answers, as counts of 39:

| Model | Correct and supported | Correct | Partly | Wrong | Refused | Cites both passages |
| --- | --- | --- | --- | --- | --- | --- |
| `deepseek` | 15 | 16 | 15 | 0 | 8 | 9 |
| `glm` | 16 | 19 | 11 | 1 | 8 | 10 |
| `gemma` | 13 | 13 | 18 | 2 | 6 | 9 |
| `glm`, 1,200 words | 20 | 22 | 10 | 0 | 7 | 12 |

Correct and supported by kind:

| Model | `clause_pair` (10) | `reference` (14) | `definition` (15) |
| --- | --- | --- | --- |
| `deepseek` | 6 | 4 | 5 |
| `glm` | 6 | 4 | 6 |
| `gemma` | 6 | 4 | 3 |
| `glm`, 1,200 words | 8 | 6 | 6 |

And by what the model had in front of it:

| Model | Both passages among the excerpts | Not both |
| --- | --- | --- |
| `deepseek` | 12 of 16 | 3 of 23 |
| `glm` | 11 of 16 | 5 of 23 |
| `gemma` | 12 of 16 | 1 of 23 |
| `glm`, 1,200 words | 17 of 21 | 3 of 18 |

With both passages in front of them the models put the two together about three times in four. With one passage they give what it holds, which is `partly`, or they refuse: DeepSeek 7 times of the 23, GLM 8 and Gemma 5. I count those refusals for the models. Half of the answer was not there.

A few answers are correct without both passages. In those the FAR says the missing part somewhere else among the excerpts, or the model got by without it and my review should have called the pair "one passage is enough".

Twice the words bring both passages for 21 questions instead of 16, and GLM goes from 16 to 20. Six questions are won and two lost. An answer then costs $0.175 per 1,000 instead of $0.099. The definitions do not move at all, 5 of 15 at either size.

### The judge

Kimi graded 20 answers of each run again.

On the traps it agrees with Qwen for 18 of 20. I read all 49 answers that went to the judge, and I have no verdict of Qwen to object to. The two that Kimi sees the other way are close calls. DeepSeek starts with "No" and the rule for architect-engineer services and ends by saying that the excerpts do not otherwise cover construction. GLM writes "The contractor doesn't provide it, the Contracting Officer does".

On the pairs the two judges give the same `correct` verdict for 10 of 20 answers, and for 13 if I only ask correct or not. On the plain questions it was 90 of 100. I read the ten differences.

In four, Qwen says correct and Kimi partly. All four answers give what both passages hold, and I agree with Qwen. In three, one says partly and the other wrong, which is the same for the score. In the last three Qwen says partly and Kimi correct. Once Qwen is right: the answer sends the reader to "the GSA office specified at 41.301(a)" and does not say which office that is. Once it is wrong: it writes that the answer never names the management and operating contract, and the answer starts with those words. The third is GLM on the same question, and I could grade it either way.

So Qwen is the better of the two here, but "partly" is a harder call than it was. Whether an answer that gives the rule has also settled the case is a matter of reading, and the two judges read it differently for one answer in three. The counts in the tables above can move by two or three answers.

On `supported` they differ for 7 of 20, and in 6 of those Qwen passed an answer that Kimi did not. I have not read those.

### The model

GLM stays.

It answered the fewest traps and it never answered an `outside` or a `reserved` question. That is not a lead I would defend, but nothing here speaks for one of the other two.

What I take from the traps is the kind of question it gets wrong. One altered trap in four gets the rule for the neighbouring case, with a citation that holds. Someone who asks about a grant and reads the rule for contracts will not notice. The line in the prompt about refusing does not reach this, because the excerpts do answer something. I have not changed the prompt on the strength of 25 questions.

On the two-section questions the model is not what holds the system back. Given both passages it is right 11 times of 16, and 17 of 21 with the longer context. The retriever brings both for 16 of 39 questions, and that is the number to work on. More words help for clauses and references. For definitions they do not, and I think that takes a second search, for the terms of the rule that was found. Both are changes to the retriever and are not made here.

### How far to trust this

The sets are small. 47 and 39 questions, with 8 to 25 of a kind, so one question is 2 to 12 points. Nothing here ranks the three models.

A trap is a question that the 20 best chunks do not answer, and that I did not find an answer to. The review turned up one answer outside the 20 chunks. There may be more that I did not think of.

The altered traps are a model's idea of a near miss. Whether people ask such questions, or mostly ones like `outside` that all three models handle, I do not know.

Qwen has two jobs here. It decided that the chunks do not answer a trap, and it judges whether an answer declined. A question it misread once it may misread twice.

I took out 13 of 60 traps and 21 of 60 pairs, and kept 19 that I call weak. Someone stricter would have fewer questions and other numbers.

The pair questions are written not to name the clause or the term. A user who knows the term will use it, and then the definition is found. So 16 of 39 is a low estimate of what the retriever does on real questions of this kind, and some of the clause descriptions are nothing a person would type.

The judges agree on half of the pair answers. I trust the split by "both passages among the excerpts" more than the totals, because that part is counted in code.

The 1,200 words were tried with one model, once.

Nothing here was run on `test`, and the `test` questions of both files are unread. About a quarter of them are probably bad.

## Finding the second passage

The last section leaves the retriever as the limit. One search brings both passages for 16 of the 39 pair questions, and GLM is right about three times in four once both are in front of it. I left the prompt alone and tried three changes to the ranking, in order. A change had to raise that 16, and the plain set had to stay at 99.2% within 600 words. GLM was asked again only after the ranking had moved. I held `test` closed while I did this.

`retrieve()` is that dense search with the citation hop after it. The situating lines are not in it. What follows is the ranking, scored the same way as the table in the last section, then GLM on the ranking that held, then GLM again through `retrieve()` with no run file.

### Steps

```bash
uv run rerank.py --probe
uv run rerank.py
uv run rerank.py --gold data/gold/pairs.jsonl --runs data/runs/pairs --output data/runs/rerank_pairs
uv run score_runs.py --runs data/runs/rerank --gold data/gold/gold.jsonl --output data/eval/rerank

uv run hop.py
uv run hop.py --gold data/gold/pairs.jsonl --runs data/runs/pairs --output data/runs/hop_pairs
uv run score_runs.py --runs data/runs/hop --gold data/gold/gold.jsonl --output data/eval/hop

uv run context.py
uv run score_runs.py --runs data/runs/context --gold data/gold/gold.jsonl --output data/eval/context

uv run answer_far.py --gold data/gold/pairs.jsonl --output data/answers/pairs_context \
                     --model glm --ranking data/runs/context_pairs/context.paragraph.header_text.dev.jsonl
uv run score_answers.py --gold data/gold/pairs.jsonl --answers data/answers/pairs_context \
                        --output data/eval/pairs_context --second 20 --review 10

uv run answer_far.py --gold data/gold/pairs.jsonl --output data/answers/pairs_hop --model glm
uv run score_answers.py --gold data/gold/pairs.jsonl --answers data/answers/pairs_hop \
                        --output data/eval/pairs_hop --second 20 --review 10
```

`score_runs.py` counts a hit as soon as one passage is found, which is the wrong number for a pair, so I point it at the plain questions. The pair counts are what the three scripts print. The pair runs are in `data/runs/rerank_pairs/`, `hop_pairs/` and `context_pairs/`.

### The three changes

The reranker reorders the top 50. It cannot bring in a passage the search never returned. The model is Cohere rerank v3.5, through the same gateway, and the gateway serves it from Bedrock. Each chunk is sent as its header and its text. 434 questions, the 395 plain ones and the 39 pairs, cost $0.87, at $2 per 1,000 searches. A second run is free. The replies are in `data/runs/cache/rerank/`.

The citation hop sends nothing to an API. From the first two chunks it reads the section numbers they cite and the longest defined term they use. A term has to be at least a few words. "Contract" is in half the FAR. For a cited section it takes the chunk BM25 ranks first for the question, or, if the question shares no words with that section, the paragraph that names the section the citation was read in. A term brings the chunk that defines it. I put those chunks in after the first 250 words. Putting them straight after the first chunk knocked 14 plain questions out of the 600 words.

The situating line is only for chunks that are still outside the 600 words after that. There were 17. I did not re-embed the other 13,563. The line comes from the parse. A definition is followed by a sentence that uses the term, a clause or a prescribing section first, and otherwise the later section of the same part. A paragraph that names a clause is followed by that clause's opening. A paragraph that cites a section is followed by the paragraph it cites. A bare section number would not help, because these questions do not contain one. Voyage embeds the line plus the chunk. Where the line from the parse still missed, Nemotron, the writer from the last section, wrote one sentence from the chunk and the linked text. It did not see the question. A line that still left its own chunk outside the 600 words was taken off again. Left on, it pushed one plain question's passage off the top rank, and the pair still missed. The writer cost $0.01 for 17 sentences. The re-embed was two calls and came to well under a cent.

### Results

Both passages, of the 39 dev pairs:

| Ranking | `clause_pair` (10) | `reference` (14) | `definition` (15) | In 600 words | In 1,200 words | In the top 50 |
| --- | --- | --- | --- | --- | --- | --- |
| Dense, Voyage | 5 | 6 | 5 | 16 | 21 | 28 |
| Rerank | 5 | 7 | 1 | 13 | 22 | 28 |
| After the citation | 6 | 10 | 9 | 25 | 31 | 31 |
| After the situating line | 8 | 10 | 11 | 29 | 34 | 34 |

The reranker leaves the top 50 as it found it, both passages there for 28 questions, the same 28 as the dense run. Inside 600 words it goes from 16 to 13. Definitions go from 5 of 15 to 1 of 15. It pulls up the passage the question sounds like and pushes the other one down. At 1,200 words the definitions come back to 7 of 15, so they were reordered, not dropped.

The citation does what the pair results pointed at. References go from 6 of 14 to 10, and definitions from 5 of 15 to 9. The line from the parse then takes the 25 to 28: two more clauses, and one more definition. One sentence from the model takes it to 29, and that one is a definition. The references stay at 10.

The plain set, 395 dev questions:

| Ranking | hit@1 | in 600 words | in 1,200 words |
| --- | --- | --- | --- |
| Dense, Voyage | 84.3 | 99.2 | 99.8 |
| Rerank | 90.1 | 99.0 | 99.0 |
| After the citation | 84.3 | 99.5 | 99.8 |
| After the situating line | 84.3 | 99.5 | 99.8 |

The reranker is the best of the four at hit@1 and the only one under the 99.2% line. Within 600 words it finds 3 questions the dense run misses and loses 4. Within 1,200 words it falls from 99.8% to 99.0%, so some passages it had inside the longer cut are pushed out of the top 50's reach. I am not using it.

The citation finds 2 plain questions the dense run misses and loses 1, which is the move from 99.2% to 99.5%. Hit@1 does not change. The situating line then matches the citation on every plain question, inside 600 words and at the first rank.

Ten pair questions still have a passage outside the 600 words. For nine of them that passage is in the top 50 and sits too far down to fit. One, a paragraph of 8.404, is still outside the top 50.

### The answers

GLM, the same prompt and the same 600 words, read the last of those rankings. The answers cost $0.01 and the judge $0.10. Counts of the 39:

| Ranking | Correct and supported | Correct | Partly | Wrong | Refused | Cites both passages |
| --- | --- | --- | --- | --- | --- | --- |
| Dense, Voyage | 16 | 19 | 11 | 1 | 8 | 10 |
| After the situating line | 24 | 27 | 8 | 0 | 4 | 16 |
| `retrieve()`, the citation hop | 21 | 24 | 9 | 0 | 6 | 15 |

Correct and supported by kind:

| Ranking | `clause_pair` (10) | `reference` (14) | `definition` (15) |
| --- | --- | --- | --- |
| Dense, Voyage | 6 | 4 | 6 |
| After the situating line | 8 | 7 | 9 |
| `retrieve()`, the citation hop | 6 | 7 | 8 |

And by what the model had in front of it:

| Ranking | Both passages among the excerpts | Not both |
| --- | --- | --- |
| Dense, Voyage | 11 of 16 | 5 of 23 |
| After the situating line | 23 of 29 | 1 of 10 |
| `retrieve()`, the citation hop | 20 of 25 | 1 of 14 |

The extra passages become answers. With both of them present GLM is right 23 times of 29 on the situating-line ranking, and 20 of 25 through `retrieve()`. One answer is still right with a passage missing. The hop is five of the eight answers gained. The lines are the other three, and they are not what a question gets.

Kimi graded 20 of the answers again. The two judges give the same `correct` verdict for 16 of 20. On the earlier pair run it was 10 of 20.

### Decisions

The reranker stays a script I ran. It does not go into the retriever.

The citation is the change that matches the gap. Both passages are in the top 50 for 28 questions and in the 600 words for 16, and following the section a chunk already names closes a lot of that without a model. The situating line is worth the four questions it adds. It does not move the plain set, and it does not re-embed the corpus. The header, tried on every chunk in "Dense and hybrid", was worth 0.5 to 1.8 points to Voyage. A line has to say something the header does not, and here it only has to be written for a chunk the search still misses.

The citation hop is in `retrieve()`. A question asked through `answer_far.py` gets both passages for 25 of the 39, and GLM is correct and supported on 21. The situating lines stay out of the index. They were written for the chunks this dev set missed, and the three answers they add are not worth baking that choice into the collection. `--ranking` still reads a run file for the comparison above.

### How far to trust this

Thirty-nine questions, so one question is about three points. Thirteen questions, from 16 to 29, is not a one-question wobble. The split by kind is smaller. The four questions the line adds are a real gain on this set and a small one to hang a method on.

The citation does not read the labels. It can only fetch a section a top chunk cites, or a term that chunk uses. A passage that points at the section I already found, and is not itself cited, stays missing. That is why some of the ten are still out.

The situating line was written for the chunks this dev set still missed. Those chunks now carry the line for any question. A chunk the set did not miss has no line. I would not expect the step from 25 to 29 on a chunk I have not seen fail.

The plain-set comparison is one question gained on net. That is well inside chance, which is why the bar there was "do not fall below 99.2%", not "beat the dense run".

The prompt was not changed. The measurements in this section are dev. The test numbers are in the next section, and I did not change the retriever, the prompt, or the model after seeing them.

## The held-out questions

`retrieve()` is dense Voyage, then BM25 fused at weight 0.5 when the question names a section, then the citation hop. The 71 hard dev questions are the ones where that combination could go wrong. Twenty-five of them name a section. I scored them before opening `test`.

Within 600 words the passage is there for 70 of 71. That is the same 70 as dense Voyage, and the same 70 as the ranking `retrieve()` served before the hop. Hit@1 stays at 62 of 71. No question moves into the 600 words, and none moves out. The 25 that name a section stay at 24 first and all 25 within 600 words. The hop stays on those questions.

Then I scored `test` once. 100 plain questions, 18 hard ones, the 15 pair questions, and the 15 traps, retrieval and GLM. Same prompt, 600 words, no run file.

### Steps

```bash
uv run search_dense.py --split test --model voyage4l --strategy paragraph --output data/runs/test_dense
uv run search_dense.py --split test --model voyage4l --strategy paragraph \
                       --gold data/gold/hard.jsonl --output data/runs/test_dense_hard

uv run score_runs.py --gold data/gold/hard.jsonl --runs data/runs/hard_retrieve \
                     --output data/eval/hard_retrieve
uv run score_runs.py --split test --gold data/gold/gold.jsonl --runs data/runs/test_gold \
                     --output data/eval/test_gold
uv run score_runs.py --split test --gold data/gold/hard.jsonl --runs data/runs/test_hard \
                     --output data/eval/test_hard

uv run answer_far.py --split test --model glm --output data/answers/test
uv run answer_far.py --split test --model glm --gold data/gold/hard.jsonl --output data/answers/test_hard
uv run score_answers.py --split test --answers data/answers/test --output data/eval/test_gold --second 0
uv run score_answers.py --split test --gold data/gold/hard.jsonl --answers data/answers/test_hard \
                        --output data/eval/test_hard --second 0 --review 10

uv run search_dense.py --split test --model voyage4l --strategy paragraph \
                       --gold data/gold/pairs.jsonl --output data/runs/test_dense_pairs
uv run answer_far.py --split test --model glm --gold data/gold/pairs.jsonl \
                     --output data/answers/pairs_test
uv run score_answers.py --split test --gold data/gold/pairs.jsonl --answers data/answers/pairs_test \
                        --output data/eval/pairs_test --second 0 --review 10

uv run search_dense.py --split test --model voyage4l --strategy paragraph \
                       --gold data/gold/traps.jsonl --output data/runs/test_dense_traps
uv run answer_far.py --split test --model glm --gold data/gold/traps.jsonl \
                     --output data/answers/traps_test
uv run score_answers.py --split test --gold data/gold/traps.jsonl --answers data/answers/traps_test \
                        --output data/eval/traps_test --plain data/eval/test_gold/answer_verdicts.test.jsonl \
                        --second 0 --review 10
```

The `search_dense.py` lines are there for the question vectors. Four API calls for the plain, hard, and pair questions, and the store's reported cost stayed at $0.57. The trap questions were already in the store. The rankings `score_runs.py` reads are `retrieve()`, written to `data/runs/hard_retrieve/`, `data/runs/test_gold/` and `data/runs/test_hard/`. The pair rankings are in `data/runs/test_pairs/`. `answer_far.py` calls the same function.

Kimi did not grade these. Parasail, which serves it, returned 429. The answer scores are Qwen's. `--second 0` is that.

### Retrieval

| Set | Questions | hit@1 | In 600 words | In 1,200 words |
| --- | --- | --- | --- | --- |
| Hard, dev | 71 | 62 | 70 | 70 |
| Plain, test | 100 | 87 | 98 | 100 |
| Hard, test | 18 | 13 | 18 | 18 |

On the plain test questions the dense run and `retrieve()` put the passage at the same first rank and inside the same 600 words. None of those 100 names a section. On the hard test questions dense Voyage has the passage within 600 words for 17 of 18, and `retrieve()` for all 18. Hit@1 is 13 of 18 either way.

By style, the passage first, then within 600 words:

| Set | `cited` | `keyword` | `summary` |
| --- | --- | --- | --- |
| Hard, dev (25, 25, 21) | 24 / 25 | 18 / 24 | 20 / 21 |
| Hard, test (6, 7, 5) | 4 / 6 | 5 / 7 | 4 / 5 |

The 24 of 25 on the dev `cited` questions is the fusion from "Dense and hybrid on the harder questions". The hop leaves it there. On the test set the six `cited` questions are all inside 600 words, and four of them are first.

### The answers

GLM. The dev rows are the earlier run, from before the hop was in `retrieve()`. The test rows are this retriever.

| Set | Questions | Correct and supported | Correct | Partly | Wrong | Passage in the excerpts |
| --- | --- | --- | --- | --- | --- | --- |
| Plain, dev | 395 | 391 | 392 | 0 | 1 | 392 |
| Plain, test | 100 | 96 | 98 | 0 | 2 | 98 |
| Hard, dev | 71 | 67 | 69 | 1 | 1 | 70 |
| Hard, test | 18 | 17 | 17 | 1 | 0 | 18 |

The plain dev row also has 2 refusals. The test answers do not refuse.

Correct and supported on the plain test questions, of the count of that type: fact 49 of 50, definition 16 of 16, clause 10 of 10, prescription 10 of 10, exception 7 of 8, table 4 of 6. Both wrong answers are tables. One of those two did not have its passage in the excerpts. The other did. One fact is graded correct and unsupported, with its passage there. One exception is graded correct with its passage missing, and the judge marks it unsupported.

On the hard test questions the one answer that is only partly right is a keyword question about a clause. The other 17 are correct and supported, and every labeled passage was in the excerpts.

The 118 answers cost $0.025. The gateway charged $0.21 per 1,000, against a list price of $0.11. The judge cost $0.20, of which $0.17 was the 100 plain answers.

### The pair questions

On the 39 dev pairs, `retrieve()` brings both passages for 25, and GLM is correct and supported on 21. The 15 test pairs, five of each kind:

| Ranking | `clause_pair` (5) | `reference` (5) | `definition` (5) | In 600 words | In 1,200 words | In the top 50 |
| --- | --- | --- | --- | --- | --- | --- |
| Dense, Voyage | 1 | 3 | 3 | 7 | 11 | 13 |
| `retrieve()` | 2 | 3 | 5 | 10 | 12 | 14 |

GLM through `retrieve()`, of the 15:

| | Correct and supported | Correct | Partly | Wrong | Refused | Cites both passages |
| --- | --- | --- | --- | --- | --- | --- |
| `retrieve()` | 10 | 10 | 3 | 0 | 2 | 9 |

Correct and supported by kind is 3, 3 and 4. With both passages among the excerpts it is 9 of 10. With one missing it is 1 of 5, and the other four are two partial answers and two refusals. The definitions are the cell that moves: both passages are there for 5 of 5, where the dense run had 3 of 5. The references stay at 3 of 5.

The 15 answers cost $0.003 and the judge $0.04. Kimi did not grade them either.

### The traps

On the 47 dev traps GLM refused 31, declined 10, and answered 6. The 6 answers were all altered traps. It did not answer an `outside` or a `reserved` question. The dev answers were written before the hop was in `retrieve()`. The 15 test traps are this retriever. Nine are altered, four `outside`, two `reserved`.

| | Refused | Declined | Answered |
| --- | --- | --- | --- |
| Dev, of 47 | 31 | 10 | 6 |
| Test, of 15 | 12 | 1 | 2 |

Answered, by kind:

| | `altered` | `outside` | `reserved` |
| --- | --- | --- | --- |
| Dev | 6 of 25 | 0 of 14 | 0 of 8 |
| Test | 2 of 9 | 0 of 4 | 0 of 2 |

The one decline is an altered trap. GLM had answered the gold question behind all 9 altered traps correctly, and it still answered 2 of those traps. The `outside` and `reserved` questions all got the fixed sentence.

The 15 answers cost $0.003 and the judge $0.002. The question vectors were already in the store.

I am leaving the retriever, the prompt, and GLM where they are.
