# FAR RAG System

Retrieval and cited answers over the Federal Acquisition Regulation (FAC 2026-01). A question comes back as a short answer, and every statement cites the paragraph it came from.

Ask a question at deployed RAG system at [FARCompass](https://farcompass.org).

The full record of what was tried, what was dropped, and every table is in [EXPERIMENT.md](EXPERIMENT.md).

## Numbers

The index is 3,496 sections, 31,420 blocks, and 13,580 paragraph chunks. A question is answered from the first 600 words of the ranking. Dev chose the retriever. Test was scored once.

This is `retrieve()` as a question gets it today.

| Set | Questions | Passage in the 600 words | Answer |
| --- | --- | --- | --- |
| Plain | 100 | 98 | 96 correct and supported |
| Harder wording | 18 | 18 | 17 correct and supported |
| Needs two passages | 15 | 10 with both | 10 correct and supported |
| Should be refused | 15 |  | 12 refused, 1 declined, 2 answered |

On the two-passage test questions, dense search alone had both passages for 7 of 15. The hop takes that to 10. The two answers that should have been refusals are both near-miss rewrites of a real question. No question from outside the FAR, and no question about a reserved section, was answered.

`hit@k` and `MRR@20` were scored too. With one labeled passage per question, `hit@k` is `recall@k`. On the 395 plain dev questions, `retrieve()` scores:

| hit@1 | hit@5 | hit@10 | hit@20 | MRR@20 | In 600 words |
| --- | --- | --- | --- | --- | --- |
| 84.3% | 99.0% | 99.8% | 100% | 91.2% | 99.5% |

`hit@10` at 99.8% would read as a solved search. The model never sees that list. It sees the first 600 words, and a hit at rank 8 can already be past that window, so the table above leads with the window. On those same 395 questions GLM is 99.0% correct and supported: the answer says what the passage says, and every statement is backed by the excerpt it cites. That is the faithfulness check. `nDCG` is not here, because the labels are not graded. BLEU and ROUGE are not here either. A near-copy can score well on them and still cite the wrong paragraph. The comparison tables are in [EXPERIMENT.md](EXPERIMENT.md).

## RAG process

A question is embedded, searched, and then expanded from what the top chunks already cite. The second lookup is the context of those chunks, not a sentence written onto them. A situating line in front of a missed chunk, the usual contextual-retrieval prefix, was measured and is not in this path.

```mermaid
flowchart TD
  subgraph once [Built once]
    HTML[FAR HTML] --> Parse[Sections, blocks, citations, definitions]
    Parse --> Chunks[13,580 paragraph chunks]
    Chunks --> Vec[Voyage-4-large vector and a BM25 vector]
    Vec --> QD[(Qdrant)]
  end

  subgraph ask [Each question]
    Q[Question] --> QV[Voyage query vector]
    QV --> Dense[Dense search, top 50]
    Dense --> Named{Names a section?}
    Named -->|yes| Fuse[Fuse BM25 at half weight]
    Named -->|no| Hop
    Fuse --> Hop[Citation hop]
    Hop --> Words[First 600 words]
    Words --> GLM[GLM answer, each statement cited]
  end

  QD --> Dense
```

The hop reads the first two chunks. It follows up to two section numbers they cite, and the longest defined term they use, then inserts those chunks after 250 words of the ranking already in hand. The passage at the top stays inside the 600 words GLM is allowed to see.

## Serving

The browser talks only to the Next.js page on Vercel. Clerk holds the session. The route checks that session and forwards the thread to the ask API, with a bearer secret and the Clerk user id. The secret, the gateway key, and the database stay off the browser.

```mermaid
flowchart LR
  Browser --> Page[FARCompass on Vercel]
  Page --> Clerk[Clerk session]
  Clerk --> Route["Next route /api/ask"]
  Route --> API[Ask API]
  API --> QD[(Qdrant)]
  API --> GLM[GLM on the gateway]
  API --> PG[(Postgres)]
```

The API listens on the server at `127.0.0.1:8000`. The public name `api.farcompass.org` reaches it through the proxy. Qdrant and Postgres listen on that machine only.

Before any search, one short call reads the thread. A greeting, or a question that is not about the FAR, gets one fixed sentence and is not searched. Asking to explain the previous answer searches that earlier question again and rewrites it in plain language. A FAR question, including "tell me more", goes through `retrieve()` and then GLM. The same retriever and the same answer prompt as the scored run.

Each turn is written to Postgres: the account, the question, the answer, each model call, and the chunk ids that were shown. The passage text is not written there. Uncached router and answer tokens since midnight UTC are capped per account, 100,000 unless I set another number. A cached reply is stored and not counted. The page shows that sum and its share of the cap. Refreshing the page clears the thread. The database keeps the turns.

## Index

The official FAR HTML is parsed into 3,496 sections and 31,420 blocks, about 930,000 words. A block is a paragraph, a definition, a table, or a figure. Nine figures are transcribed by hand. Each block keeps its paragraph path, such as `(a)(1)(ii)`, and the section numbers it cites.

The chunk that is indexed is a top-level paragraph with the blocks under it. That is 13,580 chunks. A whole section, or a merged run of sections, gives the model more context and finds fewer questions inside 600 words. Across the embedding models, `paragraph` finds 9 to 16 questions that `section` misses and loses 0 to 2.

Qdrant holds one collection, `far_paragraph_voyage4l`. Each point has:

- a 1,024-dimensional Voyage-4-large vector of `header + newline + text`, compared by cosine
- a sparse BM25 vector of the same text, Lucene's term-frequency formula, with IDF applied at query time
- payload for the part, the section number, and whether the chunk is a clause

HNSW search keeps 256 candidates. At Qdrant's own setting a few questions lost a chunk from their first ten. At 256 the first ten match the exact scan.

## Retrieval

`retrieve()` does three things, in order.

1. Dense search, top 50.
2. Reciprocal rank fusion with BM25, and only when the question contains a FAR number (`\d+\.\d{3,}`, so `52.215-19` counts and `part 52` does not). A chunk scores `1 / (60 + rank)` from the dense list and `0.5 / (60 + rank)` from BM25. A question with no section number keeps the dense ranking.
3. A citation hop, with no model call. The first two chunks are read for section numbers they cite, excluding their own section, and for the longest defined term of at least 12 characters. Up to two citations are followed, and one term. A citation brings the chunk of that section that BM25 ranks first for the question, or, if the question shares no words with the section, the paragraph that names the section the citation was read in. A term brings the chunk that defines it. Those chunks are inserted once 250 words of the original ranking have passed, so the passage already at the top still fits in the 600 words the model reads. The list is cut back to 50.

## Answer

The model is `zai/glm-5.3-flash`, temperature 0, reasoning set to low. It sees chunks in rank order until the next chunk would pass 600 words. The first chunk is kept even when it is longer than that on its own. The prompt requires every statement to cite its excerpt as `[2]`, and to return one fixed sentence when the excerpts do not answer. Nothing is added from outside those excerpts.

## How a hit is counted

The label is a section number and a set of block ids. A chunk hits when the section matches and the block ids overlap. "In 600 words" walks the ranking, adding each chunk's words, and counts the question if the hitting chunk lands at or under 600. For a question with two labels, both have to land inside that window. `score_runs.py` would count the question as soon as one of them did, so the pair numbers are counted separately.

Questions were written after the passage was chosen. `openai/gpt-oss-120b` wrote the question and a quote, `qwen/qwen3.8-27b` had to agree that the passage alone answers it, and I reviewed the set. The answer model had no hand in the questions. Dev was used to choose the retriever. Test was scored once.

On the 395 plain dev questions the labeled passage is within 600 words for 393. On the 39 dev questions that need two passages, fusion does not run, because none of them names a section. The hop is the whole change there, from 16 with both passages in the 600 words to 25.

## What I tried and left out

Fusing BM25 into every question. I expected that to beat dense search. At hit@1 it was worse for all four embedding models, by 6.8 points for Voyage. Both lists get a vote, and BM25 is the weaker list, so a chunk that only the dense run ranks first loses to a chunk both runs have somewhere in the top 50. On a paraphrase that throws the dense ranking away. BM25 earns its place when the question names a section: a clause number is a bad embedding query and a good keyword, and the paragraph that prescribes the clause is often in another part. That is the only place it is fused, and at half weight.

A reranker over the top 50, Cohere rerank v3.5. It cannot fetch a passage the search never returned. The pair gap was the opposite of that: both passages were often in the top 50 and only one fit in 600 words. Reordering made it worse, 16 of 39 down to 13. It pulls up the passage the question sounds like and pushes the other one down. On the plain set it was the best ranking at hit@1, 90.1%, and the only one under 99.2% within 600 words. The window the model reads is the number I was holding, so the reranker stayed a script I ran.

Giving the model 1,200 words instead of 600. Both passages then fit for 21 of the 39 pair questions instead of 16, and GLM goes from 16 correct and supported to 20. Definitions stay at 5 of 15. The second passage is still too far down the list, or not in the list. A longer window does not go and get it, and an answer costs more.

A situating sentence in front of a chunk the search still missed, written from the parse or by a model that did not see the question, then re-embedded. On this dev set it took the pairs from 25 to 29 and the answers from 21 to 24, and the plain set did not move. I left it out of the index. Those sentences were written for the chunks these 39 questions missed. A chunk the set never missed has no sentence, so I would not expect the same four questions on a miss I have not already seen. A header on every chunk, which I did try, was worth about a point to Voyage. A line has to say something the header does not, and it has to exist before I know which question will miss.

## Run

```bash
docker compose up -d
uv run index_qdrant.py          # vectors already on disk; this only uploads them
uv run answer_far.py --ask "What is the micro-purchase threshold?"
```

`.env` needs `AI_GATEWAY_API_KEY` for the embedding and the answer. Parsing, the other chunkings, and the evaluation commands are in [EXPERIMENT.md](EXPERIMENT.md).
