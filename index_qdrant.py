#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bm25s>=0.3", "numpy>=2.3", "qdrant-client>=1.17"]
# ///
"""
Load a chunk file into Qdrant: the dense vectors and BM25, on the same points.

    docker compose up -d                          Qdrant on localhost:6333
    uv run index_qdrant.py                        paragraph chunks, Voyage vectors
    uv run index_qdrant.py --recreate             drop the collection first
    uv run index_qdrant.py --strategy section --model gemini001

Reads data/chunks/<strategy>.jsonl and the vectors that search_dense.py left
in data/embeddings/<model>/. Nothing is embedded here and no API is called. A
chunk without a vector stops the script.

Every strategy and model has a collection of its own, far_<strategy>_<model>,
so two of them can be in Qdrant at the same time. A point holds

    dense     the vector of header + text, compared by cosine
    bm25      a sparse vector: one entry per word of header + text
    payload   the chunk as it is in the chunk file, and its position in the FAR

BM25 is split between the two sides. The part that depends on the chunk, how
often a word is in it and how long it is, is the value stored here. The part
that depends on the whole collection, how rare the word is, Qdrant multiplies
in when a question comes (the IDF modifier). Tokens, k1 and b are those of
search_bm25.py, so the ranking is the one of the BM25 runs.

The address is QDRANT_URL, and QDRANT_API_KEY if the server wants a key. Both
are read from the environment or from .env. Without them it is
http://localhost:6333 and no key.
"""

import argparse
import json
import os
import sys
import time
import uuid
import zlib
from collections import Counter
from pathlib import Path

import numpy as np
from qdrant_client import QdrantClient, models

from search_bm25 import B, K1, tokens
from search_dense import MODELS, STRATEGIES, Stop, Store, read_jsonl, unit

LOCAL_URL = "http://localhost:6333"
DENSE, SPARSE = "dense", "bm25"       # the names of the two vectors of a point
BATCH = 256                           # points per request
GREEN_WITHIN = 300                    # seconds to wait for the index to be built
# chunk ids like "paragraph:1.000:1" are not valid point ids, Qdrant takes numbers and UUIDs
ID_NAMESPACE = uuid.UUID("5f0c1a52-1d7e-4c58-9a57-0e9d3f6b2f11")


def setting(name):
    """A value from the environment, or from .env. None if it is in neither."""
    value = os.environ.get(name)
    env = Path(".env")
    if not value and env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition("=")
            if key.strip() == name:
                value = rest.strip().strip("\"'")
    return value or None


def connect():
    url = setting("QDRANT_URL") or LOCAL_URL
    client = QdrantClient(url=url, api_key=setting("QDRANT_API_KEY"), timeout=60)
    try:
        client.get_collections()
    except Exception as problem:
        hint = "Start it with: docker compose up -d" if url == LOCAL_URL else \
               "Check QDRANT_URL and QDRANT_API_KEY."
        raise Stop(f"cannot reach Qdrant at {url} ({type(problem).__name__}). {hint}")
    return client, url


def collection_name(strategy, model):
    return f"far_{strategy}_{model}"


def point_id(chunk_id):
    """The same chunk always gets the same point, so a second run overwrites it."""
    return str(uuid.uuid5(ID_NAMESPACE, chunk_id))


def token_id(token):
    """A sparse vector wants a number per word. A hash, so that nobody has to keep a word list."""
    return zlib.crc32(token.encode("utf-8"))


def indexed_text(chunk):
    return chunk["header"] + "\n" + chunk["text"]


def bm25_vectors(chunks):
    """The chunk side of BM25 for every chunk, as {token id: value}.

    The value is tf / (tf + k1 * (1 - b + b * length / mean length)), the
    Lucene form that search_bm25.py uses. The IDF is not in it.
    """
    token_lists = [tokens(indexed_text(c)) for c in chunks]
    mean_length = sum(len(t) for t in token_lists) / len(token_lists)

    ids = {}
    for token in {t for token_list in token_lists for t in token_list}:
        other = ids.setdefault(token_id(token), token)
        if other != token:
            # two words on one number would be counted as the same word
            raise Stop(f"\"{token}\" and \"{other}\" hash to the same token id. "
                       "token_id() needs another hash.")

    vectors = []
    for token_list in token_lists:
        norm = K1 * (1 - B + B * len(token_list) / mean_length)
        vectors.append({token_id(token): tf / (tf + norm)
                        for token, tf in Counter(token_list).items()})
    return vectors, len(ids), mean_length


def dense_vectors(store, chunks, strategy):
    keys = [store.key("chunk", indexed_text(c)) for c in chunks]
    missing = sum(1 for key in keys if key not in store.vectors)
    if missing:
        raise Stop(f"{missing:,} of {len(chunks):,} chunks have no vector in {store.folder}. "
                   f"Run: uv run search_dense.py --model {store.folder.name} "
                   f"--strategy {strategy}")
    return unit(np.stack([store.vectors[key] for key in keys]))


def create(client, name, size):
    client.create_collection(
        name,
        vectors_config={DENSE: models.VectorParams(size=size, distance=models.Distance.COSINE)},
        sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
    )
    # for filters: "only part 52", "only clauses", "this section"
    for field, kind in (("part", models.PayloadSchemaType.INTEGER),
                        ("kind", models.PayloadSchemaType.KEYWORD),
                        ("section_number", models.PayloadSchemaType.KEYWORD)):
        client.create_payload_index(name, field_name=field, field_schema=kind)


def upload(client, name, chunks, dense, sparse):
    for start in range(0, len(chunks), BATCH):
        points = []
        for i in range(start, min(start + BATCH, len(chunks))):
            chunk = chunks[i]
            points.append(models.PointStruct(
                id=point_id(chunk["chunk_id"]),
                vector={DENSE: dense[i].tolist(),
                        SPARSE: models.SparseVector(indices=list(sparse[i]),
                                                    values=list(sparse[i].values()))},
                # order: the position in the FAR, to put equal scores in a fixed order
                payload={**chunk, "order": i}))
        client.upsert(name, points=points, wait=True)
        done = start + len(points)
        if done % (BATCH * 8) == 0 or done == len(chunks):
            print(f"    {done:,} of {len(chunks):,} points", flush=True)


def wait_for_green(client, name):
    """The collection once Qdrant is done with it. Indexing goes on after the upload.

    Green right after the upload can also mean that the indexing has not
    started yet. So it has to be green twice, with nothing indexed in between.
    """
    deadline = time.time() + GREEN_WITHIN
    before = None
    while True:
        info = client.get_collection(name)
        green = info.status == models.CollectionStatus.GREEN
        if green and before == info.indexed_vectors_count:
            return info
        if info.status == models.CollectionStatus.RED or time.time() > deadline:
            raise Stop(f"{name} is {info.status.value} after the upload, not green")
        before = info.indexed_vectors_count if green else None
        time.sleep(2)


def parse_args():
    ap = argparse.ArgumentParser(description="Load a chunk file into Qdrant.")
    ap.add_argument("--chunks", type=Path, default=Path("data/chunks"),
                    help="folder of chunk files from chunk_far.py")
    ap.add_argument("--embeddings", type=Path, default=Path("data/embeddings"),
                    help="where search_dense.py keeps the vectors")
    ap.add_argument("--strategy", choices=STRATEGIES, default="paragraph",
                    help="chunk file to load (default: paragraph)")
    ap.add_argument("--model", choices=tuple(MODELS), default="voyage4l",
                    help="embedding model whose vectors to load (default: voyage4l)")
    ap.add_argument("--recreate", action="store_true",
                    help="drop the collection and build it again")
    return ap.parse_args()


def main():
    args = parse_args()
    chunk_path = args.chunks / f"{args.strategy}.jsonl"
    for path in (chunk_path, args.embeddings / args.model):
        if not path.exists():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2

    name = collection_name(args.strategy, args.model)
    chunks = read_jsonl(chunk_path)
    started = time.time()
    try:
        dense = dense_vectors(Store(args.embeddings / args.model, MODELS[args.model]),
                              chunks, args.strategy)
        sparse, words, mean_length = bm25_vectors(chunks)
        client, url = connect()
        print(f"{name} at {url}: {len(chunks):,} chunks, {dense.shape[1]} dimensions, "
              f"{words:,} different words, {mean_length:.0f} words per chunk")

        if args.recreate and client.collection_exists(name):
            client.delete_collection(name)
            print("    dropped the old collection")
        if not client.collection_exists(name):
            create(client, name, dense.shape[1])
        upload(client, name, chunks, dense, sparse)

        info = wait_for_green(client, name)
        if info.points_count != len(chunks):
            # chunks that are no longer in the chunk file are still in there
            raise Stop(f"{name} has {info.points_count:,} points, the chunk file has "
                       f"{len(chunks):,}. Run again with --recreate.")
    except Stop as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2

    # Qdrant counts the dense and the sparse vector of a point one each
    indexed, vectors = info.indexed_vectors_count or 0, 2 * info.points_count
    print(f"  {info.points_count:,} points, status {info.status.value}, "
          f"{info.segments_count} segments, {indexed:,} of {vectors:,} vectors indexed, "
          f"{time.time() - started:.0f} seconds")
    if indexed < vectors:
        print("  not everything is indexed: a segment under Qdrant's indexing threshold gets "
              "no HNSW graph and is searched vector by vector, which is exact. "
              "--recreate builds the collection in one go.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
