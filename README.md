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
- Tokens are lower-case words and numbers. No stemming.
- Stop words are Lucene's English list plus the words a question opens with (`what`, `when`, `which`, `does`, ...). Those are rare in the FAR, so BM25 would give them a lot of weight.
- Each chunk file is indexed twice: `text` only, and `header` + `text`.

### Metrics

| Metric | Meaning |
| --- | --- |
| hit@k | The labeled passage is in the top k chunks. With one passage per question this is recall@k. |
| MRR@20 | 1 / rank of the first hit, averaged. 0 for a question with no hit in the top 20. |
| in N words | The first hit and everything ranked above it fit in N words. |
| section hit@5 | Some chunk of the right section is in the top 5, whether or not it is the right paragraph. |

"In N words" is there for comparing the chunk strategies. The top 5 of `merged` come to 723 words on average, the top 5 of `paragraph` to 422. Same k, almost twice the text to find the passage in. A word budget gives every strategy the same amount. The smallest budget is 300 words, the chunk limit, so the first chunk always fits.

The hit rule is the one under "Scoring a retriever" above.

### Results

Percent of the 395 dev questions.

| Chunks | Indexed | hit@1 | hit@5 | hit@10 | hit@20 | MRR@20 | in 300 words | in 600 words | in 1,200 words | section hit@5 | Words in top 5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `paragraph` | `text` | 62.0 | 86.6 | 91.4 | 93.7 | 73.4 | 82.8 | 88.1 | 92.2 | 90.1 | 403 |
| `paragraph` | `header` + `text` | 68.6 | 91.6 | 95.2 | 96.2 | 78.3 | 85.1 | 93.9 | 95.4 | 93.7 | 422 |
| `merged` | `text` | 62.0 | 86.3 | 91.6 | 94.9 | 72.8 | 71.4 | 82.8 | 89.6 | 89.9 | 728 |
| `merged` | `header` + `text` | 64.1 | 90.6 | 94.4 | 97.0 | 75.5 | 73.4 | 87.1 | 93.9 | 92.2 | 723 |
| `section` | `text` | 62.3 | 87.1 | 90.9 | 94.7 | 73.2 | 74.7 | 85.3 | 90.9 | 89.6 | 598 |
| `section` | `header` + `text` | 63.3 | 90.1 | 94.2 | 96.7 | 75.1 | 76.5 | 88.9 | 94.2 | 91.6 | 610 |

By question type, with the header indexed:

| Type | Questions | `paragraph` hit@1 | `paragraph` hit@5 | `paragraph` hit@20 | `paragraph` in 600 words | `merged` in 600 words | `section` in 600 words |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `fact` | 200 | 80.0 | 96.5 | 100.0 | 98.0 | 95.5 | 95.5 |
| `definition` | 64 | 53.1 | 76.6 | 90.6 | 85.9 | 54.7 | 70.3 |
| `clause_selection` | 38 | 76.3 | 97.4 | 97.4 | 97.4 | 92.1 | 89.5 |
| `prescription` | 38 | 47.4 | 89.5 | 92.1 | 92.1 | 89.5 | 86.8 |
| `exception` | 31 | 74.2 | 96.8 | 96.8 | 96.8 | 93.5 | 96.8 |
| `table` | 24 | 29.2 | 79.2 | 83.3 | 75.0 | 83.3 | 75.0 |

What the numbers say:

- The header helps every strategy, by 3 to 5 points at hit@5. It helps `paragraph` most, where a chunk often does not name its own topic.
- At the same k the three strategies are close: 91.6, 90.6 and 90.1 at hit@5. At the same amount of text `paragraph` is ahead, 93.9 against 87.1 and 88.9 within 600 words. By 1,200 words the gap is down to a point and a half.
- Definitions are most of that gap: 20 of the 27 questions `merged` loses within 600 words, and 10 of the 20 `section` loses. A definition is a short paragraph. As a chunk of its own it ranks first for 34 of the 64 questions. Merged with its neighbours it ranks first for 18.
- Facts and exceptions are close to solved for BM25. The misses are in definitions, tables and prescriptions.
- When BM25 finds the section it nearly always finds the paragraph too. Section hit@5 is only 2 points above hit@5, so the misses are mostly the wrong section, not the wrong paragraph.

### How far to trust this

**BM25 is flattered by this gold set.** The questions were written by a model that was looking at the passage. After stop words, a median 69% of a question's words occur in its passage, even with the filter against copying. Real users word things differently. Expect lower numbers on real questions, and expect dense retrieval to look weaker against BM25 here than it would there.

**Part of the header gain is built in.** The model that wrote the questions was shown the part, subpart and section titles, and the header is made of those.

**`paragraph` being ahead is not a reason to pick it yet.** The gold set leans towards `paragraph` (see "Gold passages" above). The choice waits for the dense runs.

**A miss is not always a retrieval failure.** Each question has one labeled passage, and other text may answer it too, so the scores are a lower bound. And some questions are simply bad. "What is the total dollar amount for the offers in column C?" cannot be answered without already looking at the table. With `paragraph` and the header, 15 questions have no hit in the top 20 (6 definitions, 4 tables, 3 prescriptions, 1 clause, 1 exception), and 8 questions are missed by all six runs. `ranks.jsonl` shows which. Those should be read and fixed in the gold set before any retriever is tuned to catch them.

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
| BM25 | 68.6 | 91.6 | 96.2 | 78.3 | 85.1 | 93.9 | 95.4 |
| Dense, Voyage | 84.3 | 99.0 | 100.0 | 91.2 | 94.9 | 99.2 | 99.8 |
| Dense, Cohere | 81.5 | 98.0 | 99.8 | 88.7 | 93.4 | 98.0 | 99.2 |
| Dense, Gemini | 80.5 | 97.5 | 99.2 | 88.1 | 92.7 | 97.5 | 99.0 |
| Dense, Qwen | 77.2 | 96.0 | 99.0 | 85.3 | 91.4 | 95.7 | 98.5 |
| Hybrid, Voyage | 78.2 | 97.2 | 99.5 | 87.1 | 92.4 | 98.2 | 99.5 |
| Hybrid, Cohere | 77.0 | 96.0 | 99.0 | 85.5 | 91.1 | 96.5 | 99.0 |
| Hybrid, Gemini | 77.0 | 95.7 | 99.5 | 85.9 | 92.7 | 97.0 | 98.7 |
| Hybrid, Qwen | 75.2 | 96.5 | 98.7 | 84.5 | 91.4 | 97.2 | 99.2 |

Hit within 600 words for each chunk strategy, header indexed:

| Retriever | `paragraph` | `merged` | `section` |
| --- | --- | --- | --- |
| BM25 | 93.9 | 87.1 | 88.9 |
| Dense, Voyage | 99.2 | 97.2 | 98.2 |
| Dense, Cohere | 98.0 | 93.7 | 96.0 |
| Dense, Gemini | 97.5 | 91.6 | 92.9 |
| Dense, Qwen | 95.7 | 87.1 | 90.4 |
| Dense, mean of the four | 97.6 | 92.4 | 94.4 |
| Hybrid, Voyage | 98.2 | 95.2 | 96.2 |
| Hybrid, Cohere | 96.5 | 92.7 | 93.9 |
| Hybrid, Gemini | 97.0 | 92.4 | 94.4 |
| Hybrid, Qwen | 97.2 | 90.6 | 93.4 |
| Hybrid, mean of the four | 97.2 | 92.7 | 94.5 |

Hit within 600 words by question type, `paragraph` with the header:

| Retriever | `fact` | `definition` | `clause_selection` | `prescription` | `exception` | `table` |
| --- | --- | --- | --- | --- | --- | --- |
| BM25 | 98.0 | 85.9 | 97.4 | 92.1 | 96.8 | 75.0 |
| Dense, Voyage | 99.5 | 100.0 | 100.0 | 94.7 | 100.0 | 100.0 |
| Dense, Cohere | 100.0 | 96.9 | 100.0 | 89.5 | 100.0 | 91.7 |
| Dense, Gemini | 98.0 | 98.4 | 100.0 | 92.1 | 100.0 | 91.7 |
| Dense, Qwen | 98.0 | 96.9 | 100.0 | 86.8 | 96.8 | 79.2 |
| Hybrid, Voyage | 99.0 | 96.9 | 100.0 | 97.4 | 96.8 | 95.8 |
| Hybrid, Cohere | 99.5 | 93.8 | 97.4 | 89.5 | 96.8 | 87.5 |
| Hybrid, Gemini | 99.0 | 96.9 | 97.4 | 94.7 | 96.8 | 83.3 |
| Hybrid, Qwen | 99.0 | 95.3 | 100.0 | 92.1 | 96.8 | 91.7 |

With 395 questions one point is only four questions, so I also compared runs question by question. The counts are the questions that only one of the two runs finds within 600 words. All runs are `paragraph` with the header unless the row says otherwise.

| First run | Second run | Only the first | Only the second | Sign test p |
| --- | --- | --- | --- | --- |
| BM25 | Dense, Voyage | 2 | 23 | < 0.0001 |
| Dense, Voyage | Dense, Cohere | 6 | 1 | 0.13 |
| Dense, Voyage | Dense, Gemini | 7 | 0 | 0.016 |
| Dense, Voyage | Dense, Qwen | 14 | 0 | 0.0001 |
| Dense, Voyage | Hybrid, Voyage | 6 | 2 | 0.29 |
| Dense, Cohere | Hybrid, Cohere | 8 | 2 | 0.11 |
| Dense, Gemini | Hybrid, Gemini | 7 | 5 | 0.77 |
| Dense, Qwen | Hybrid, Qwen | 3 | 9 | 0.15 |
| Hybrid, Voyage, `paragraph` | Hybrid, Voyage, `section` | 8 | 0 | 0.008 |
| Hybrid, Cohere, `paragraph` | Hybrid, Cohere, `section` | 11 | 1 | 0.006 |
| Hybrid, Gemini, `paragraph` | Hybrid, Gemini, `section` | 12 | 2 | 0.013 |
| Hybrid, Qwen, `paragraph` | Hybrid, Qwen, `section` | 16 | 1 | 0.0003 |
| Dense, Voyage, with header | Dense, Voyage, `text` only | 5 | 1 | 0.22 |
| Dense, Voyage | Hybrid, Qwen | 9 | 1 | 0.02 |

I made 19 of these comparisons, and the rest are in `scores.json`. With that many, a p of 0.02 on its own does not prove much.

Dense beat BM25 by more than I expected. Voyage ranks the passage first for 84.3% of the questions, BM25 for 68.6%. Within 600 words Voyage finds 23 questions that BM25 misses and loses 2. The 8 questions that no BM25 run could find are all found by the dense runs, 7 of them in Voyage's top 3.

Between the models, Voyage is first on every metric in the first table. Cohere and Gemini are close behind and close to each other, and Qwen is last. Voyage against Qwen is 14 questions to 0, so that gap is real. Voyage against Cohere is 6 to 1, which could still be luck.

The surprise was the fusion. I had assumed hybrid would beat dense, and it did not. At hit@1 the hybrid run is worse than the dense run for all four models: by 6.1 points for Voyage, 4.5 for Cohere, 3.5 for Gemini and 2.0 for Qwen. For Voyage, 48 questions lost their first place and 24 gained it (p = 0.006). Within 600 words hybrid is lower for three models and higher only for Qwen, though none of those four gaps is outside chance.

This is how reciprocal rank fusion counts, not a bug. Both runs get an equal vote, and BM25 is the weaker ranker here. A chunk that both runs have anywhere in their top 50 scores higher than a chunk that only one of them has, even if that one ranks it first. So BM25 drags the strong models down, and helps Qwen a little where Qwen is weak.

`paragraph` beats `section`, and `section` beats `merged`, for every model, dense and hybrid.

The header matters much less to an embedding model than it did to BM25. For Voyage it adds 0.5 to 1.8 points within 600 words, and at hit@1 it goes either way. For BM25 it was worth 3.6 to 5.8 points.

### Decisions

For the chunk strategy I am going with `paragraph`. Within 600 words it is ahead for every model, dense and hybrid. On the hybrid runs it averages 97.2, against 94.5 for `section` and 92.7 for `merged`. Question by question, `paragraph` finds 8 to 16 questions that `section` misses and loses 0 to 2.

If it had been close I would have taken `section`. A bigger chunk gives the answering model more context, and my gold set favours `paragraph`, so a small lead would not have convinced me. A lead of 2.7 points, about 11 questions, that all four models agree on is enough.

I also checked that no question type falls apart under `paragraph`, the way definitions did under `merged` with BM25. None does. The weakest cells of the hybrid runs are tables and prescriptions, at 83 to 97%, and the other two strategies do no better there, apart from Gemini on tables (2 questions of 24).

I would not call it a big win. For Voyage, the best model, the gap is 2.0 points with fusion and 1.0 without.

The embedding model I have not decided yet, because it depends on whether BM25 stays in.

On dense retrieval alone Voyage is the clear pick. It is the best run in the whole table: 99.2 within 600 words and 84.3 at hit@1. Cohere and Gemini are 1.2 and 1.7 points behind within 600 words. Qwen is 3.5 behind and loses to Voyage 14 questions to 0.

Fused with BM25 the models move together. The four hybrid runs are at 98.2, 97.2, 97.0 and 96.5, which is 7 questions from first to last, and Qwen costs a twelfth of what Voyage and Cohere cost. For a hybrid system Qwen would be the sensible choice.

But hybrid as it stands is the weaker system. Dense Voyage beats hybrid Qwen 9 questions to 1 within 600 words, and 84.3 against 75.2 at hit@1.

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
| `cited` | 25 | 60.0 | 92.0 | 100.0 | 72.0 | 100.0 | 100.0 |
| `keyword` | 25 | 80.0 | 96.0 | 100.0 | 72.0 | 88.0 | 92.0 |
| `summary` | 21 | 33.3 | 61.9 | 90.5 | 81.0 | 100.0 | 100.0 |
| All | 71 | 59.2 | 84.5 | 97.2 | 74.6 | 95.8 | 97.2 |

The scorer has no table by style yet. I counted these from `data/eval/hard/ranks.jsonl`, where the style is the start of the id.

`summary` does what it was made for. BM25 puts the passage first for 7 of 21 questions, against 17 of 21 for the plain wording.

`keyword` is not harder for BM25. It is a little easier, which fits the overlap table: these queries are mostly words out of the passage. Whether they trouble the embedding models I have not measured.

`cited` surprised me. The number is in the chunk header, and BM25 still does worse than on the plain question. Without the header it finds 12 of 25 first. I have not looked into why yet.

The second labels matter even for the plain questions. With one label each, BM25 has 50 of these 71 first. With the second labels it has 53.

The dense and hybrid runs on this set are the next step.

### Limits

- The set is small. On dev each style has 21 to 25 questions, so one question is 4 to 5 points.
- The `summary` numbers are tilted against BM25. Dropping questions that share words with the passage removes exactly the ones BM25 would find. Use this style to compare retrievers with each other, not to say how good BM25 is.
- A keyword query fits more than one passage more often than a full question does. A second passage is labeled only where the review found one, so a miss on a `keyword` query is less sure to be a wrong answer.
- A `cited` question on a `fact` or `exception` passage names the section, but the label is one paragraph of it. The section hit (`sec@5`) is the looser reading.
- These are the passages of `gold.jsonl` again. The two files are not independent samples, so do not add them up into one score.

