"""Incremental, permission-scoped retrieval of local text documents."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path
from threading import Lock
from sqlalchemy import delete, select
from atlas.memory.models import DocumentChunk
from atlas.memory.rag import cosine, lexical_score

EXTENSIONS = {'.txt', '.md', '.rst', '.py', '.js', '.ts', '.tsx', '.jsx', '.html', '.css', '.json', '.yaml', '.yml', '.toml', '.csv', '.sql', '.sh'}
EXCLUDED_DIRS = {'.git', '.venv', 'venv', 'node_modules', '.backups', '__pycache__', '.ssh', '.aws', '.gnupg'}


def chunks(text, size=1600, overlap=200):
    start = 0
    while start < len(text):
        end = min(start+size, len(text))
        yield text.count('\n', 0, start)+1, text[start:end]
        if end == len(text): break
        start = end-overlap


class DocumentIndex:
    def __init__(self, memory, access, max_files=200, max_file_bytes=2_000_000):
        self.memory, self.access = memory, access
        self.max_files, self.max_file_bytes = max_files, max_file_bytes
        self._lock = Lock()

    def index(self, path='.'):
        with self._lock:
            return self._index(path)

    def _index(self, path):
        root = self.access.root
        target = self.access.resolve(path)
        if not target.exists(): raise ValueError('Caminho inexistente.')
        files = []
        truncated = False
        if target.is_file():
            files = [target]
        else:
            for directory, dirs, names in os.walk(target, followlinks=False):
                dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in EXCLUDED_DIRS and not (Path(directory)/d).is_symlink())
                for name in sorted(names):
                    file = Path(directory)/name
                    if self._eligible(file): files.append(file)
                    if len(files) >= self.max_files:
                        truncated = True; break
                if truncated: break
        indexed = unchanged = 0
        skipped, errors = [], []
        for file in files:
            try:
                file = self.access.resolve(str(file))
                if not self._eligible(file) or file.stat().st_size > self.max_file_bytes:
                    skipped.append(str(file.relative_to(root))); continue
                text = file.read_text(encoding='utf-8')
                if '\x00' in text: continue
                digest = hashlib.sha256(text.encode()).hexdigest()
                source = str(file.relative_to(root))
                with self.memory.db.session() as s:
                    old = s.scalar(select(DocumentChunk).where(DocumentChunk.root==str(root), DocumentChunk.source==source).limit(1))
                    profile = self.memory.embedding_model if self.memory.backend == 'semantic' else 'lexical'
                    if old and old.content_hash == digest and old.embedding_model == profile:
                        unchanged += 1; continue
                    records = []
                    for n, (line, content) in enumerate(chunks(text)):
                        embedding = self.memory._embed(content) if self.memory.backend == 'semantic' else None
                        records.append(DocumentChunk(root=str(root), source=source, content_hash=digest,
                            chunk_index=n, line_start=line, content=content, embedding=embedding, embedding_model=profile))
                    s.execute(delete(DocumentChunk).where(DocumentChunk.root==str(root), DocumentChunk.source==source))
                    s.add_all(records); s.commit()
                    indexed += 1
            except (OSError, UnicodeError, ValueError, RuntimeError, ImportError) as exc:
                errors.append({'source': str(file), 'error': str(exc)})
        # Remove missing files from this active root; never touch documents in another grant.
        with self.memory.db.session() as s:
            sources = s.scalars(select(DocumentChunk.source).where(DocumentChunk.root==str(root)).distinct()).all()
            for source in sources:
                try: present = self.access.resolve(source).is_file()
                except PermissionError: present = False
                if not present: s.execute(delete(DocumentChunk).where(DocumentChunk.root==str(root), DocumentChunk.source==source))
            s.commit()
        return {'ok': not errors, 'indexed': indexed, 'unchanged': unchanged, 'skipped': skipped,
                'errors': errors, 'truncated': truncated, 'backend': self.memory.backend}

    @staticmethod
    def _eligible(path):
        return not path.is_symlink() and not path.name.startswith('.') and path.suffix.lower() in EXTENSIONS and not any(part in EXCLUDED_DIRS for part in path.parts) and not any(part in path.name.lower() for part in ('secret', 'credential', 'private_key'))

    def search(self, query):
        if not query.strip(): return []
        root = str(self.access.root)
        with self.memory.db.session() as s:
            rows = s.scalars(select(DocumentChunk).where(DocumentChunk.root==root).limit(10000)).all()
        if not rows: return []
        embedding = self.memory._embed(query) if self.memory.backend == 'semantic' else None
        scored = []
        current_hashes = {}
        for row in rows:
            # Check current permission and existence before exposing stored contents.
            try:
                file = self.access.resolve(row.source)
                if not file.is_file() or file.stat().st_size > self.max_file_bytes: continue
                if row.source not in current_hashes:
                    current_hashes[row.source] = hashlib.sha256(file.read_bytes()).hexdigest()
                if current_hashes[row.source] != row.content_hash: continue
            except OSError: continue
            lexical = lexical_score(query, row.content)
            semantic = cosine(embedding, row.embedding) if embedding and row.embedding is not None and row.embedding_model == self.memory.embedding_model else 0
            score = max(lexical, semantic)
            if score >= self.memory.min_similarity:
                scored.append({'source': row.source, 'line': row.line_start, 'content': row.content, 'score': round(score, 4)})
        return sorted(scored, key=lambda r:r['score'], reverse=True)[:self.memory.top_k]

    def stats(self):
        from sqlalchemy import func
        with self.memory.db.session() as s:
            return {'root': str(self.access.root), 'chunks': s.scalar(select(func.count()).select_from(DocumentChunk).where(DocumentChunk.root==str(self.access.root)))}
