"""Lazy semantic memory and document retrieval with relevance thresholds."""
from __future__ import annotations

import hashlib
import math
import re
from collections import OrderedDict
from threading import RLock
from sqlalchemy import select
from atlas.memory.models import EMBEDDING_DIM, MemoryEpisode, MemoryFact


def words(text):
    return set(re.findall(r"[\wÀ-ÿ]{2,}", text.casefold()))


def lexical_score(query, content):
    terms = words(query)
    return len(terms & words(content)) / max(1, len(terms))


def cosine(a, b):
    denominator = math.sqrt(sum(x*x for x in a) * sum(x*x for x in b))
    return sum(x*y for x, y in zip(a, b)) / denominator if denominator else 0.0


class RAGMemory:
    def __init__(self, db, embedding_model="sentence-transformers/all-MiniLM-L6-v2", top_k=6,
                 min_similarity=.55, backend="semantic", allow_download=False, encoder=None):
        if backend not in {"semantic", "lexical"} or not 0 <= min_similarity <= 1 or top_k < 1:
            raise ValueError("Configuração do RAG inválida.")
        self.db, self.embedding_model = db, embedding_model
        self.top_k, self.min_similarity = top_k, min_similarity
        self.backend, self.allow_download = backend, allow_download
        self.model = encoder
        self._lock = RLock()
        self._cache = OrderedDict()
        self.last_error = None

    def _embed(self, text):
        key = hashlib.sha256(text.encode()).hexdigest()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key].copy()
            if self.backend == "lexical":
                # Existing legacy fact/episode columns require vectors. Lexical
                # rows use zeros, and lexical retrieval never compares vectors.
                return [0.0] * EMBEDDING_DIM
            if self.model is None:
                from sentence_transformers import SentenceTransformer
                self.model = SentenceTransformer(self.embedding_model, local_files_only=not self.allow_download, trust_remote_code=False,
                                                 device="cpu")  # keep VRAM for the LLM
            values = [float(v) for v in self.model.encode(text, normalize_embeddings=True)]
            if len(values) != EMBEDDING_DIM or not all(math.isfinite(v) for v in values):
                raise ValueError(f"O banco espera embeddings de {EMBEDDING_DIM} dimensões finitas.")
            self._cache[key] = values
            if len(self._cache) > 128:
                self._cache.popitem(last=False)
            return values.copy()

    def add_fact(self, content, tags=""):
        content = content.strip()
        if not content or len(content) > 20000:
            raise ValueError("Memória vazia ou muito longa.")
        with self.db.session() as s:
            existing = s.scalar(select(MemoryFact).where(MemoryFact.content == content))
            if existing:
                return existing.id
            fact = MemoryFact(content=content, tags=tags[:255], embedding=self._embed(content))
            s.add(fact); s.commit()
            return fact.id

    def add_episode(self, task, summary, success):
        with self.db.session() as s:
            item = MemoryEpisode(task=task, summary=summary, success=success, embedding=self._embed(task + "\n" + summary))
            s.add(item); s.commit()
            return item.id

    def _retrieve(self, model, query):
        if not query.strip():
            return []
        with self.db.session() as s:
            if s.scalar(select(model.id).limit(1)) is None:
                return []  # no model import/download for empty memories
            if self.backend == "semantic":
                emb = self._embed(query)
                if self.db.engine.dialect.name == "postgresql":
                    distance = model.embedding.cosine_distance(emb)
                    return list(s.scalars(select(model).where(distance <= 1-self.min_similarity).order_by(distance).limit(self.top_k)))
            else:
                emb = None
            rows = s.scalars(select(model).order_by(model.id.desc()).limit(2000)).all()
            def score(row):
                return cosine(emb, row.embedding) if emb is not None else lexical_score(query, getattr(row, 'content', '') + getattr(row, 'task', '') + getattr(row, 'summary', ''))
            scored = [(score(row), row) for row in rows]
            return [row for score_value, row in sorted(scored, key=lambda pair: pair[0], reverse=True)[:self.top_k] if score_value >= self.min_similarity]

    def retrieve_facts(self, query):
        return [r.content for r in self._retrieve(MemoryFact, query)]

    def retrieve_similar_episodes(self, query):
        return [{"task": r.task, "summary": r.summary, "success": r.success} for r in self._retrieve(MemoryEpisode, query)]

    def status(self):
        return {"backend": self.backend, "model": self.embedding_model, "loaded": self.model is not None,
                "allow_download": self.allow_download, "min_similarity": self.min_similarity}
