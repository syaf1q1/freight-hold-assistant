"""Search index over masked chunks: embeddings (OpenAI-compatible endpoint) plus a plain BM25 keyword index.

Only masked text is embedded: procedures hold no personal data, cases are masked when chunked, and every
query is masked by the caller before it is embedded. Vectors are cached by text hash so a rebuild only pays
for new or changed chunks.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

import numpy as np
import requests

from .chunks import Chunk

STOP = set("""a an the and or of to in on for is are was were be been it this that with by at as from not no
do does did can cannot will would should may might what which who why how when where my our your their his her
its i we you they he she me us them pls please ke ini itu yang dan untuk tak tidak belum ada""".split())


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+(?:[/&][a-z0-9]+)?", text.lower()) if t not in STOP and len(t) > 1]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.tf = [Counter(tokens(d)) for d in docs]
        self.len = [sum(t.values()) for t in self.tf]
        self.avg = sum(self.len) / max(1, len(self.len))
        df = Counter(w for t in self.tf for w in t)
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: str) -> np.ndarray:
        q = tokens(query)
        out = np.zeros(len(self.tf))
        for i, (tf, ln) in enumerate(zip(self.tf, self.len)):
            s = 0.0
            for w in q:
                f = tf.get(w, 0)
                if f:
                    s += self.idf[w] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * ln / self.avg))
            out[i] = s
        return out


class Embedder:
    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1",
                 cache_file: Path | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.model = model.split("/", 1)[1] if "api.openai.com" in self.base_url and "/" in model else model
        self.api_key, self.timeout, self.cache_file = api_key, timeout, cache_file
        self.cache: dict[str, list[float]] = {}
        if cache_file and cache_file.exists():
            self.cache = json.loads(cache_file.read_text(encoding="utf-8"))
        self.tokens_used = 0

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}|{text}".encode()).hexdigest()[:24]

    def embed(self, texts: list[str], batch: int = 64) -> np.ndarray:
        todo = [t for t in dict.fromkeys(texts) if self._key(t) not in self.cache]
        for i in range(0, len(todo), batch):
            part = todo[i:i + batch]
            r = requests.post(f"{self.base_url}/embeddings", timeout=self.timeout,
                              headers={"Authorization": f"Bearer {self.api_key}"},
                              json={"model": self.model, "input": part})
            r.raise_for_status()
            body = r.json()
            self.tokens_used += (body.get("usage") or {}).get("total_tokens", 0)
            for t, d in zip(part, sorted(body["data"], key=lambda d: d["index"])):
                self.cache[self._key(t)] = d["embedding"]
        if todo and self.cache_file:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(self.cache), encoding="utf-8")
        v = np.array([self.cache[self._key(t)] for t in texts], dtype=np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)


class Index:
    def __init__(self, chunks: list[Chunk], vectors: np.ndarray | None):
        self.chunks, self.vectors = chunks, vectors
        self.bm25 = BM25([c.text + " " + c.title for c in chunks])

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "chunks.json").write_text(json.dumps([c.to_dict() for c in self.chunks], ensure_ascii=False,
                                                       indent=1), encoding="utf-8")
        if self.vectors is not None:
            np.save(folder / "vectors.npy", self.vectors)

    @classmethod
    def load(cls, folder: Path) -> "Index":
        chunks = [Chunk(**d) for d in json.loads((folder / "chunks.json").read_text(encoding="utf-8"))]
        vp = folder / "vectors.npy"
        return cls(chunks, np.load(vp) if vp.exists() else None)

    def search(self, query: str, qvec: np.ndarray | None, mode: str = "hybrid", kind: str | None = None,
               k: int = 5) -> list[tuple[Chunk, float]]:
        """mode: semantic / keyword / hybrid (reciprocal-rank fusion of both). Scores: cosine for semantic,
        BM25 for keyword, the semantic cosine for hybrid (used for the 'no match' threshold)."""
        mask = np.array([kind is None or c.kind == kind for c in self.chunks])
        kw = np.where(mask, self.bm25.scores(query), -1.0)
        sem = np.where(mask, self.vectors @ qvec, -1.0) if (qvec is not None and self.vectors is not None) else None
        if mode == "keyword" or sem is None:
            order = np.argsort(-kw)
            return [(self.chunks[i], float(kw[i])) for i in order[:k] if kw[i] > 0]
        if mode == "semantic":
            order = np.argsort(-sem)
            return [(self.chunks[i], float(sem[i])) for i in order[:k] if mask[i]]
        rank_s = {int(i): r for r, i in enumerate(np.argsort(-sem))}
        rank_k = {int(i): r for r, i in enumerate(np.argsort(-kw)) if kw[i] > 0}
        fused = {i: 1 / (60 + rank_s[i]) + (1 / (60 + rank_k[i]) if i in rank_k else 0)
                 for i in range(len(self.chunks)) if mask[i]}
        order = sorted(fused, key=lambda i: -fused[i])
        return [(self.chunks[i], float(sem[i])) for i in order[:k]]
