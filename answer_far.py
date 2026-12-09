#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
"""
Answer questions about the FAR from retrieved chunks, with citations.

    uv run answer_far.py --probe                one question to every model, at each reasoning setting
    uv run answer_far.py --limit 10             ten dev questions per model, to read before a full run
    uv run answer_far.py                        all three models, the dev questions
    uv run answer_far.py --gold data/gold/hard.jsonl --output data/answers/hard
    uv run answer_far.py --gold data/gold/pairs.jsonl --output data/answers/pairs_1200 \
                         --model glm --words 1200
    uv run answer_far.py --gold data/gold/pairs.jsonl --output data/answers/pairs_context \
                         --model glm --ranking data/runs/context_pairs/context.paragraph.header_text.dev.jsonl
    uv run answer_far.py --model deepseek       one model
    uv run answer_far.py --ask "When must 52.215-19 be inserted?"

A question goes to retrieve() of search_qdrant.py, which follows the citation
after the dense search. The chunks it brings back
are taken in their order until 600 words are used up, numbered [1], [2], ...
and given to a model with the question. The model has to answer from them
alone, put the number of the excerpt after every statement, and say so in one
fixed sentence if the excerpts do not hold the answer.

--ranking reads a run file instead of retrieve(). The same 600-word cut is
taken from that order, and the chunk text comes from the chunk file. Qdrant
is not asked. That is how a ranking that is not in the index yet gets answered.

Every model gets the same excerpts for a question, so the answers differ only
by the model. The models are open-weights ones, called through the Vercel AI
Gateway (AI_GATEWAY_API_KEY in the environment or in .env), each pinned to
one provider. Nothing runs on this machine but Qdrant.

Writes one file per model into data/answers/

    <model>.<split>.jsonl

with a line per question: the chunks the model was given, its answer, the
excerpt numbers it cites, tokens, cost and seconds. score_answers.py checks
and judges them.

Every reply is kept in data/answers/cache/. A second run makes no API call
and costs nothing. When the credits run out the script stops, and the next
run goes on from the replies that are on disk.
"""

import argparse
import hashlib
import json
import random
import re
import socket
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fuse_runs import FAR_NUMBER
from index_qdrant import collection_name, connect, point_id
from score_runs import TYPE_ORDER, WORD_BUDGETS
from search_dense import MODELS as EMBEDDERS
from search_dense import (STRATEGIES, Gateway, Stop, Store, Unreachable, as_sent, read_jsonl,
                          read_key, unit)
from search_qdrant import question_vectors, retrieve

API_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"

WORDS = WORD_BUDGETS[1]     # words of chunk text a model gets to read: 600
ANSWER_TOKENS = 2000        # ceiling for a reply. Thinking counts against it, the answers are short.
WORKERS = 4                 # requests in flight
SEED = 202601
ASK_MODEL = "glm"           # what --ask answers with: the model that came out of the comparison

# "provider" pins a model to one host, as in search_dense.py. Hosts serve the
# same weights at different precision, so a benchmark on one host says little
# about another. "effort" is the lowest reasoning setting the model takes,
# found with --probe. Thinking is billed as output. "price" is dollars per
# million tokens, in and out, and only used when the gateway does not say
# what it charged.
MODELS = {
    "deepseek": {"id": "deepseek/deepseek-v4-flash-0731", "provider": "deepinfra",
                 "effort": "none", "price": (0.06, 0.18)},
    "glm": {"id": "zai/glm-5.3-flash", "provider": "particle",
            "effort": "low", "price": (0.075, 0.25)},
    "gemma": {"id": "google/gemma-4-31b-it", "provider": "friendli",
              "effort": "none", "price": (0.14, 0.40)},
}
# score_answers.py judges with these. They are here so that --probe tries them too.
# The first one thinks at low effort, about 70 tokens a verdict. The second does not think.
JUDGES = {
    "qwen": {"id": "alibaba/qwen4-max", "provider": "alibaba",
             "effort": "low", "price": (1.50, 4.50)},
    "kimi": {"id": "moonshotai/kimi-k2.6", "provider": "parasail",
             "effort": "none", "price": (0.75, 3.50)},
}
PROBE_EFFORTS = ("none", "minimal", "low")

REFUSAL = "The excerpts do not answer this question."
SYSTEM = f"""\
You answer questions about the Federal Acquisition Regulation (FAR). With each question you \
get numbered excerpts from the FAR.

- Answer only from the excerpts. Do not add anything from memory.
- After every statement put the number of the excerpt it comes from in square brackets, \
like [2]. If two excerpts back it, write [1][3].
- Keep numbers, dollar amounts, dates and section or clause numbers as the excerpts write them.
- If the excerpt puts a condition or an exception on the rule, say it.
- Answer what is asked and leave out the rest, in one to four sentences. No introduction, \
and no list of sources at the end.
- If the question is only a few keywords, say what the excerpts provide on that subject.
- If the excerpts do not answer the question, reply with exactly this sentence and nothing \
else: {REFUSAL}"""

CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")      # [2], and [1, 3] if a model writes that


class Chat:
    """The chat endpoint of the Vercel AI Gateway, with every reply kept on disk."""

    def __init__(self, key, cache_dir):
        self.key = key
        self.cache_dir = cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)

    def ask(self, model, messages, max_tokens, fresh=False, replace=False):
        """The reply to these messages: its text, and what it used.

        Out of the cache if the same was sent before. fresh=True asks again
        and leaves the cache alone. replace=True asks again and keeps the new
        reply in place of the old one.
        """
        name = json.dumps([model["id"], model["provider"], model["effort"], messages,
                           max_tokens], ensure_ascii=False)
        path = self.cache_dir / (hashlib.sha256(name.encode()).hexdigest()[:32] + ".json")
        if path.is_file() and not fresh and not replace:
            return {**json.loads(path.read_text(encoding="utf-8")), "cached": True}

        reply = self._call(model, messages, max_tokens)
        if reply["text"] and not fresh:
            # an empty reply is not kept, the next run should ask again.
            # Written under another name first, a half-written file must not be read back.
            tmp = path.with_suffix(".writing")
            tmp.write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        return {**reply, "cached": False}

    def _call(self, model, messages, max_tokens):
        body = {"model": model["id"], "messages": messages, "temperature": 0,
                "max_tokens": max_tokens,
                "providerOptions": {"gateway": {"only": [model["provider"]]}}}
        if model["effort"]:
            body["reasoning"] = {"effort": model["effort"]}
        failures = 0

        while True:
            started = time.perf_counter()
            try:
                status, headers, payload = self._post(body)
            except (urllib.error.URLError, socket.timeout, ConnectionError) as e:
                failures += 1
                if failures > 5:
                    raise Stop(f"cannot reach the gateway: {e}")
                time.sleep(2 ** failures)
                continue
            took = time.perf_counter() - started

            if status == 200:
                return self._reply(model, payload, took)

            error = payload.get("error") or {}
            message = " ".join(str(error.get("message") or payload).split())[:240]
            if status == 402:
                raise Stop(f"no credits left on the gateway account ({message})")
            if status == 401:
                sys.exit(f"The gateway refused the key (401): {message}")
            if status == 429 or status >= 500:
                failures += 1
                if failures > 6:
                    raise Stop(f"gateway error {status} after {failures - 1} retries: {message}")
                wait = headers.get("retry-after")
                time.sleep(float(wait) if wait else 2 ** failures)
            else:
                # 400, 403, 404: a wrong model id, a setting the model does not take
                raise Unreachable(f"{status}: {message}")

    def _reply(self, model, payload, took):
        message = (payload.get("choices") or [{}])[0].get("message") or {}
        usage = payload.get("usage") or {}
        meta = (message.get("provider_metadata") or {}).get("gateway") or {}
        tokens_in = usage.get("prompt_tokens") or 0
        tokens_out = usage.get("completion_tokens") or 0
        price_in, price_out = model["price"]
        return {
            "text": (message.get("content") or "").strip(),
            "provider": (meta.get("routing") or {}).get("finalProvider"),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,       # the thinking is part of it
            "tokens_thinking": (usage.get("completion_tokens_details") or {})
                               .get("reasoning_tokens") or 0,
            # the gateway says what it charged. Without that, the list price.
            "cost": float(meta.get("cost") or usage.get("cost")
                          or (tokens_in * price_in + tokens_out * price_out) / 1e6),
            "seconds": round(took, 3),
        }

    def _post(self, body):
        request = urllib.request.Request(
            API_URL, data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
                     "User-Agent": "far-rag/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=180) as r:
                return r.status, r.headers, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"error": {"message": raw[:300]}}
            return e.code, e.headers, payload if isinstance(payload, dict) else {}


def contexts_from_ranking(path, questions, words):
    """The same cut as context(), taken from a run file instead of retrieve().

    Qdrant is not asked. The chunk text comes from the chunk file the ids name.
    """
    ranked = {line["id"]: [r["chunk_id"] for r in line["results"]] for line in read_jsonl(path)}
    missing = [q["id"] for q in questions if q["id"] not in ranked]
    if missing:
        raise Stop(f"{path.name} has no ranking for {missing[0]}"
                   + (f" and {len(missing) - 1} more" if len(missing) > 1 else ""))
    strategy = ranked[questions[0]["id"]][0].split(":", 1)[0]
    chunk_path = Path("data/chunks") / f"{strategy}.jsonl"
    if not chunk_path.is_file():
        raise Stop(f"no chunk file {chunk_path}")
    chunks = {c["chunk_id"]: c for c in read_jsonl(chunk_path)}
    contexts = {}
    for question in questions:
        picked, used = [], 0
        for chunk_id in ranked[question["id"]]:
            chunk = chunks[chunk_id]
            used += chunk["word_count"]
            if used > words and picked:
                break
            picked.append(chunk)
        contexts[question["id"]] = picked
    return contexts


def context(client, name, question, vector, words=WORDS):
    """The chunks a model gets to read for a question, best first.

    Down the ranking of retrieve() until `words` words are used up, the same
    cut as "hit within 600 words" in score_runs.py. So a question that scores
    a hit there has its passage in here.
    """
    ranked = [chunk_id for chunk_id, _ in retrieve(client, name, question, vector)]
    points = client.retrieve(name, ids=[point_id(c) for c in ranked], with_payload=True)
    chunks = {p.payload["chunk_id"]: p.payload for p in points}
    picked, used = [], 0
    for chunk_id in ranked:
        used += chunks[chunk_id]["word_count"]
        if used > words and picked:
            break
        picked.append(chunks[chunk_id])
    return picked


def prompt(question, chunks):
    excerpts = "\n\n".join(f"[{n}] {chunk['header']}\n{chunk['text']}"
                           for n, chunk in enumerate(chunks, 1))
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Excerpts from the FAR:\n\n{excerpts}\n\n"
                                        f"Question: {question}"}]


def cited(answer):
    """The excerpt numbers an answer cites, each once, in the order they come up."""
    numbers = [int(n) for group in CITATION.findall(answer) for n in group.split(",")]
    return list(dict.fromkeys(numbers))


def refused(answer):
    """Did the model say that the excerpts do not hold the answer?

    Some put a word or two around the sentence. An answer that cites an
    excerpt is an answer, whatever else it says.
    """
    return REFUSAL.rstrip(".").lower() in " ".join(answer.split()).lower() and not cited(answer)


def answer(chat, model, question, chunks):
    """One line of an answer file."""
    messages = prompt(question["question"], chunks)
    reply = chat.ask(model, messages, ANSWER_TOKENS)
    if not reply["text"]:
        reply = chat.ask(model, messages, ANSWER_TOKENS)    # now and then a reply comes back empty
    return {
        "id": question["id"],
        "context": [chunk["chunk_id"] for chunk in chunks],
        "answer": reply["text"],
        "citations": cited(reply["text"]),
        "refused": refused(reply["text"]),
        "provider": reply["provider"],
        "tokens": {"in": reply["tokens_in"], "out": reply["tokens_out"],
                   "thinking": reply["tokens_thinking"]},
        "cost": reply["cost"],
        "seconds": reply["seconds"],
        "new": not reply["cached"],
    }


def answer_all(chat, model, questions, contexts):
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = [pool.submit(answer, chat, model, q, contexts[q["id"]]) for q in questions]
        try:
            return [job.result() for job in jobs]
        except BaseException:
            for job in jobs:
                job.cancel()
            raise


def some(questions, limit, seed=SEED):
    """`limit` questions, one question type after the other, so that a short run has all types.

    traps.jsonl and pairs.jsonl have no question type. Their questions are
    taken by kind.
    """
    by_type = {}
    for q in questions:
        by_type.setdefault(q.get("question_type") or q["kind"], []).append(q)
    for qtype, items in by_type.items():
        random.Random(f"{seed}:{qtype}").shuffle(items)
    order = [t for t in TYPE_ORDER if t in by_type] + [t for t in by_type if t not in TYPE_ORDER]
    picked = []
    while len(picked) < min(limit, len(questions)):
        for qtype in order:
            if by_type[qtype] and len(picked) < limit:
                picked.append(by_type[qtype].pop())
    wanted = {q["id"] for q in picked}
    return [q for q in questions if q["id"] in wanted]


def percentile(values, share):
    ordered = sorted(values)
    return ordered[int(share * (len(ordered) - 1))]


def embed_question(store, question):
    """The vector of a question that was typed in. Out of the cache if it is a gold question."""
    (text,) = as_sent(store.model, "question", [question])
    key = store.key("question", text)
    if key in store.vectors:
        return unit([store.vectors[key]])[0]
    (vector,), _ = Gateway(read_key()).embed(store.model, "question", [text])
    return unit([vector])[0]


def ask(chat, model, client, name, store, question):
    """One question, typed in. Prints the answer and the excerpts it cites."""
    chunks = context(client, name, question, embed_question(store, question))
    line = answer(chat, model, {"id": "", "question": question}, chunks)
    found = FAR_NUMBER.search(question)
    print(f"{question}\n  " + (f"names {found.group()}: dense and BM25, fused" if found else
                               "no section or clause number: dense only")
          + f", {len(chunks)} excerpts, {sum(c['word_count'] for c in chunks)} words, "
            f"{model['id']}, {line['seconds']:.1f} s\n")
    print(f"{line['answer']}\n")
    for n in line["citations"]:
        if not 1 <= n <= len(chunks):
            print(f"  [{n}] is not one of the {len(chunks)} excerpts")
            continue
        chunk = chunks[n - 1]
        text = " ".join(chunk["text"].split())
        print(f"  [{n}] {chunk['header']}\n      {chunk['url']}\n"
              f"      {text[:300]}{'...' if len(text) > 300 else ''}\n")


def probe(chat, question, chunks):
    """One question to every model, answer models and judges, before a larger run.

    Each model is asked at the reasoning settings from the lowest up. The
    table shows which host answered, whether the setting was taken, how many
    tokens went into thinking, the cost and the time. The setting marked *
    is the one in MODELS.
    """
    messages = prompt(question, chunks)
    print(f"question: {question}\n{len(chunks)} excerpts, "
          f"{sum(c['word_count'] for c in chunks)} words\n")
    print(f"  {'':<9} {'effort':<9} {'provider':<10} {'in':>6} {'out':>5} {'thinking':>9} "
          f"{'cost':>9} {'seconds':>8}  reply")
    failed = []
    for name, model in {**MODELS, **JUDGES}.items():
        for effort in PROBE_EFFORTS:
            mark = "*" if effort == model["effort"] else " "
            try:
                reply = chat.ask({**model, "effort": effort}, messages, ANSWER_TOKENS, fresh=True)
            except (Unreachable, Stop) as problem:
                print(f"  {name:<9} {effort + mark:<9} NOT TAKEN  {problem}")
                if mark == "*":
                    failed.append(name)
                continue
            text = " ".join(reply["text"].split())
            print(f"  {name:<9} {effort + mark:<9} {reply['provider'] or '':<10} "
                  f"{reply['tokens_in']:>6} {reply['tokens_out']:>5} "
                  f"{reply['tokens_thinking']:>9} {'$%.6f' % reply['cost']:>9} "
                  f"{reply['seconds']:>8.1f}  {text[:70] or 'EMPTY'}")
            if mark == "*" and not text:
                failed.append(name)
    if failed:
        print(f"\n  no answer from {', '.join(failed)} at the setting in MODELS", file=sys.stderr)
    return 1 if failed else 0


def print_summary(lines):
    answered = [line for line in lines if line["answer"] and not line["refused"]]
    empty = sum(1 for line in lines if not line["answer"])
    seconds = [line["seconds"] for line in lines]
    n = len(lines)
    print(f"    {n} questions: {len(answered)} answered, {n - len(answered) - empty} refused, "
          f"{empty} empty, {sum(1 for line in answered if not line['citations'])} without a "
          f"citation")
    print(f"    per answer {sum(line['tokens']['in'] for line in lines) / n:,.0f} tokens in, "
          f"{sum(line['tokens']['out'] for line in lines) / n:,.0f} out "
          f"({sum(line['tokens']['thinking'] for line in lines) / n:,.0f} thinking), "
          f"{statistics.median(seconds):.1f} s median, {percentile(seconds, 0.95):.1f} s 95th")
    print(f"    ${sum(line['cost'] for line in lines):.4f} in all, "
          f"${sum(line['cost'] for line in lines if line['new']):.4f} of it in this run, "
          f"via {', '.join(sorted({line['provider'] or '?' for line in lines}))}", flush=True)


def parse_args():
    ap = argparse.ArgumentParser(description="Answer FAR questions from retrieved chunks.")
    ap.add_argument("--gold", type=Path, default=Path("data/gold/gold.jsonl"))
    ap.add_argument("--output", type=Path, default=Path("data/answers"), help="output folder")
    ap.add_argument("--cache", type=Path, default=Path("data/answers/cache"),
                    help="where the replies are kept")
    ap.add_argument("--embeddings", type=Path, default=Path("data/embeddings"),
                    help="where search_dense.py keeps the vectors")
    ap.add_argument("--runs", type=Path, default=Path("data/runs"),
                    help="only named in the message when question vectors are missing")
    ap.add_argument("--ranking", type=Path,
                    help="a run file to read instead of retrieve(). Same 600-word cut")
    ap.add_argument("--strategy", choices=STRATEGIES, default="paragraph")
    ap.add_argument("--embedder", choices=tuple(EMBEDDERS), default="voyage4l",
                    help="the embedding model of the collection")
    ap.add_argument("--model", choices=tuple(MODELS), help="one answer model (default: all)")
    ap.add_argument("--split", choices=("dev", "test"), default="dev",
                    help="which questions to answer (default: dev)")
    ap.add_argument("--limit", type=int, metavar="N",
                    help="only N questions, taken in turn from each question type")
    ap.add_argument("--words", type=int, default=WORDS, metavar="N",
                    help=f"words of chunk text a model gets to read (default: {WORDS})")
    ap.add_argument("--probe", action="store_true",
                    help="send one question to every model and judge and stop")
    ap.add_argument("--ask", metavar="QUESTION", help="answer one question and print it")
    return ap.parse_args()


def main():
    args = parse_args()
    needed = [args.gold]
    if args.ranking:
        needed.append(args.ranking)
    else:
        needed.append(args.embeddings / args.embedder)
    for path in needed:
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    name = collection_name(args.strategy, args.embedder)
    names = [args.model] if args.model else list(MODELS)

    try:
        chat = Chat(read_key(), args.cache)
        if args.ranking and args.ask:
            raise Stop("--ask reads retrieve(). A ranking file has no answer for a new question.")
        if not args.ranking:
            client, url = connect()
            if not client.collection_exists(name):
                raise Stop(f"no collection {name} at {url}. Run: uv run index_qdrant.py "
                           f"--strategy {args.strategy} --model {args.embedder}")
            store = Store(args.embeddings / args.embedder, EMBEDDERS[args.embedder])
            if args.ask:
                ask(chat, MODELS[args.model or ASK_MODEL], client, name, store, args.ask)
                return 0

        questions = [q for q in read_jsonl(args.gold) if q["split"] == args.split]
        if args.limit:
            questions = some(questions, args.limit)
        if args.probe:
            questions = questions[:1]
        if args.split == "test":
            print("warning: these are the test questions. Use them for final numbers only, "
                  "all tuning belongs on dev.", file=sys.stderr)
        if args.ranking:
            contexts = contexts_from_ranking(args.ranking, questions, args.words)
            where = args.ranking.name
        else:
            vectors = question_vectors(store, questions, args.gold, args.runs)
            contexts = {q["id"]: context(client, name, q["question"], vector, args.words)
                        for q, vector in zip(questions, vectors)}
            where = f"{name} at {url}"
        if args.probe:
            return probe(chat, questions[0]["question"], contexts[questions[0]["id"]])
    except (Stop, Unreachable) as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    sizes = [len(chunks) for chunks in contexts.values()]
    print(f"{len(questions)} {args.split} questions of {args.gold}, {where}, "
          f"{statistics.mean(sizes):.1f} excerpts and "
          f"{statistics.mean(sum(c['word_count'] for c in chunks) for chunks in contexts.values()):.0f}"
          f" words per question")
    args.output.mkdir(parents=True, exist_ok=True)
    unreached, stopped = [], None
    for model_name in names:
        model = MODELS[model_name]
        print(f"  {model_name}  ({model['id']}, {model['provider']}, effort {model['effort']})",
              flush=True)
        try:
            lines = answer_all(chat, model, questions, contexts)
        except Unreachable as problem:
            print(f"    NOT REACHED: {problem}", flush=True)
            unreached.append(model_name)
            continue
        except Stop as problem:
            stopped = str(problem)
            break
        except KeyboardInterrupt:
            stopped = "interrupted"
            break
        print_summary(lines)
        path = args.output / f"{model_name}.{args.split}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for line in lines:
                del line["new"]
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        print(f"    wrote  {path}", flush=True)

    if stopped:
        print(f"  stopped early: {stopped}")
        print("  The replies so far are on disk. Run the same command again to go on from there.")
        return 2
    if unreached:
        print(f"  no answers from {', '.join(unreached)}: the model could not be reached. "
              "Nothing was put in its place.")
    return 1 if unreached else 0


if __name__ == "__main__":
    sys.exit(main())
