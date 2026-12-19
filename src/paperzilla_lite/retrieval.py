"""Local BM25 plus MiniLM, merged with reciprocal rank fusion."""

import math
import re
from collections import Counter

from . import embeddings
from .config import digest

WINDOW = 40
K = 60
STOP = set(
    "with from using their into that this these which about where when what who why how does are can for and the over under than while including include measured results paper research study such only one least studies".split()
)


def tokens(text):
    return re.findall(r"[^\W_]+", text.casefold())


def terms(profile):
    if profile.keywords:
        return profile.keywords
    return list(
        dict.fromkeys(
            t for s in profile.interests for t in tokens(s) if len(t) >= 3 and t not in STOP
        )
    )[:64]


def patterns(words):
    """Match complete token phrases, allowing only an explicit final prefix wildcard."""
    for phrase in dict.fromkeys(w.casefold() for w in words):
        parts = tokens(phrase)
        if parts:
            tail = r"\w*" if phrase.endswith("*") and len(parts[-1]) >= 3 else ""
            yield re.compile(r"\b" + " ".join(parts) + tail + r"\b")


def bm25(docs, words):
    """Robertson BM25 with positive IDF, k1=1.2 and b=0.75."""
    norm = {k: " ".join(tokens(v)) for k, v in docs.items()}
    lengths = {k: len(v.split()) for k, v in norm.items()}
    avg = sum(lengths.values()) / len(norm) if norm else 0
    scores = Counter()
    for pat in patterns(words):
        freq = {k: len(matches) for k, v in norm.items() if (matches := pat.findall(v))}
        idf = math.log(1 + (len(norm) - len(freq) + 0.5) / (len(freq) + 0.5))
        for key, n in freq.items():
            scores[key] += idf * n * 2.2 / (n + 1.2 * (0.25 + 0.75 * lengths[key] / avg))
    return dict(scores)


def fuse(dense, sparse, window=WINDOW):
    """Use 1-based ranks. Every hit in either window survives, including exact-only hits."""

    def ranks(scores):
        order = sorted(scores, key=lambda k: (-scores[k], k))
        return {key: i for i, key in enumerate(order, 1)}

    sem, lex = ranks(dense), ranks(sparse)
    results = {}
    for key in dense:
        a, b = sem[key], lex.get(key)
        score = sum(1 / (K + n) for n in (a, b) if n is not None and n <= window)
        results[key] = (a, b, score)
    return results


def plan(store, profile, day):
    rows = store.candidates(profile, day)
    if not rows:
        return
    version = profile.revision(store.cfg)
    fingerprint = digest("\n".join(sorted(r["id"] for r in rows)))
    if all(r["pool"] == fingerprint for r in rows):
        return
    rows.sort(key=lambda r: r["id"])
    dense = embeddings.similarities(store, rows, profile.interests)
    sparse = bm25(
        {r["id"]: r["title"] + " " + r["title"] + " " + r["abstract"] for r in rows}, terms(profile)
    )
    results = fuse(dense, sparse)
    with store.db(True) as db:
        db.executemany(
            "INSERT OR REPLACE INTO rankings VALUES(?,?,?,?,?,?)",
            [(k, version, fingerprint, *values) for k, values in results.items()],
        )
