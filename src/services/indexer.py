"""Corpus index builder — creates FTS5 + zvec indexes from source documents.

Takes a directory of Markdown/TXT files (or a pre-structured JSONL) and builds
the retriever indexes that CorpusRetriever expects:
  - fts.db          — SQLite FTS5 full-text index
  - zvec_passages/  — zvec HNSW vector store

Ported from jung_bot Phase 0 (manifests) + Phase 1 (index builder).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import sqlite3
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from src.utils.config import get_env
from src.utils.logging import get_logger

log = get_logger("services.indexer")

# ---------------------------------------------------------------------------
# Regex patterns (ported from build_jung_phase0_manifests.py)
# ---------------------------------------------------------------------------
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
HORIZONTAL_RULE_RE = re.compile(r"^\s*([-*_])\1{2,}\s*$")
FRONT_MATTER_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")
_WORK_ID_RE = re.compile(r"[^a-z0-9._-]+")
_MULTI_UNDERSCORE = re.compile(r"_{2,}")


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
@dataclass
class PassageNode:
    """A single indexed passage — the universal unit for FTS and zvec."""

    node_id: str
    node_type: str  # "passage" or "section"
    work_id: str
    path: str  # relative path of source file
    work_title: str = ""
    section_id: str = ""
    section_path: str = ""  # "Chapter > Section" joined string
    text: str = ""
    anchor: str = ""
    text_hash: str = ""
    line_start: int | None = None
    line_end: int | None = None


@dataclass
class BuildResult:
    writer_name: str
    output_dir: str
    total_nodes: int = 0
    fts_passages: int = 0
    zvec_passages: int = 0
    zvec_dim: int = 0
    duration_seconds: float = 0.0
    errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# DocumentParser
# ---------------------------------------------------------------------------
class DocumentParser:
    """Parse .md / .txt / .jsonl files into PassageNode lists."""

    def parse_directory(self, corpus_dir: Path) -> list[PassageNode]:
        """Walk directory, parse each .md/.txt file, return flat list of nodes."""
        corpus_dir = Path(corpus_dir)
        if not corpus_dir.is_dir():
            raise FileNotFoundError(f"Corpus directory not found: {corpus_dir}")

        files = sorted(
            p for p in corpus_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in (".md", ".txt")
        )
        if not files:
            raise ValueError(f"No .md/.txt files found in {corpus_dir}")

        # Collect file records and resolve work_id collisions
        file_records = self._collect_file_records(files, corpus_dir)

        all_nodes: list[PassageNode] = []
        for rec in file_records:
            raw_text = rec["path"].read_text(encoding="utf-8", errors="replace")
            nodes = self._parse_file(
                raw_text=raw_text,
                work_id=rec["work_id"],
                rel_path=rec["rel_path"],
                fallback_title=rec.get("title"),
            )
            all_nodes.extend(nodes)

        log.info("Parsed %d nodes from %d files in %s", len(all_nodes), len(files), corpus_dir)
        return all_nodes

    def parse_jsonl(self, path: Path) -> list[PassageNode]:
        """Load pre-structured passages from JSONL file.

        Each line must have at least {"text": "..."}. Optional fields:
        node_id, work_id, path, work_title, section_path, section_id.
        """
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"JSONL file not found: {path}")

        nodes: list[PassageNode] = []
        work_id = path.stem
        counter = 0

        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                log.warning("Skipping invalid JSON at line %d in %s", line_no, path)
                continue

            text = obj.get("text", "").strip()
            if not text:
                continue

            counter += 1
            nid = obj.get("node_id", f"{work_id}:p{counter:05d}")
            nodes.append(PassageNode(
                node_id=nid,
                node_type=obj.get("node_type", "passage"),
                work_id=obj.get("work_id", work_id),
                path=obj.get("path", str(path.name)),
                work_title=obj.get("work_title", ""),
                section_id=obj.get("section_id", ""),
                section_path=obj.get("section_path", ""),
                text=text,
                anchor=text[:160],
                text_hash=hashlib.sha256(text.encode()).hexdigest(),
            ))

        log.info("Loaded %d nodes from JSONL %s", len(nodes), path)
        return nodes

    # -- internal helpers --

    def _collect_file_records(
        self, files: list[Path], corpus_dir: Path,
    ) -> list[dict]:
        """Build file records with resolved work_ids (handle collisions)."""
        records = []
        for fpath in files:
            rel_path = str(fpath.relative_to(corpus_dir))
            raw_text = fpath.read_text(encoding="utf-8", errors="replace")
            meta, _, _ = self._parse_front_matter(raw_text)
            slug = meta.get("slug", "")
            title = meta.get("title", "")
            base_id = _sanitize_work_id(slug) if slug else _sanitize_work_id(fpath.stem)
            records.append({
                "path": fpath,
                "rel_path": rel_path,
                "stem": fpath.stem.lower(),
                "base_work_id": base_id,
                "title": title,
                "slug": slug,
            })

        # Resolve collisions
        from collections import defaultdict
        groups: dict[str, list[dict]] = defaultdict(list)
        for rec in records:
            groups[rec["base_work_id"]].append(rec)

        for base_id, group in groups.items():
            if len(group) == 1:
                group[0]["work_id"] = base_id
            else:
                # Preferred: file whose stem matches base_id
                preferred = None
                for rec in group:
                    if rec["stem"] == base_id:
                        preferred = rec
                        break
                for rec in group:
                    if rec is preferred:
                        rec["work_id"] = base_id
                    else:
                        suffix = _sanitize_work_id(rec["stem"])
                        rec["work_id"] = f"{base_id}__{suffix}"

        return records

    def _parse_front_matter(self, raw_text: str) -> tuple[dict, str, int]:
        """Extract YAML front matter. Returns (fields, body, body_start_line)."""
        lines = raw_text.split("\n")
        if not lines or lines[0].strip() != "---":
            return {}, raw_text, 0

        end_idx = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end_idx = i
                break

        if end_idx is None:
            return {}, raw_text, 0

        fields: dict[str, str] = {}
        for line in lines[1:end_idx]:
            m = FRONT_MATTER_KEY_RE.match(line)
            if m:
                key, val = m.group(1).lower(), m.group(2).strip()
                # Unquote
                if len(val) >= 2 and val[0] in ('"', "'") and val[-1] == val[0]:
                    val = val[1:-1]
                fields[key] = val

        body = "\n".join(lines[end_idx + 1:])
        return fields, body, end_idx + 1

    def _parse_file(
        self,
        raw_text: str,
        work_id: str,
        rel_path: str,
        fallback_title: str | None = None,
    ) -> list[PassageNode]:
        """Parse a single .md/.txt file into section + passage nodes."""
        meta, body, body_start = self._parse_front_matter(raw_text)
        work_title = meta.get("title", "") or fallback_title or ""
        is_markdown = rel_path.lower().endswith(".md")

        nodes: list[PassageNode] = []
        section_counter = 0
        passage_counter = 0

        # Heading stack: list of (level, title, node_id)
        heading_stack: list[tuple[int, str, str]] = []
        current_section_id = ""

        # Paragraph buffer
        para_buf: list[str] = []
        para_start_line: int | None = None

        def _flush_paragraph():
            nonlocal passage_counter, para_buf, para_start_line
            text = "\n".join(para_buf).strip()
            if not text:
                para_buf.clear()
                para_start_line = None
                return
            passage_counter += 1
            nid = f"{work_id}:p{passage_counter:05d}"
            section_path = " > ".join(t for _, t, _ in heading_stack) if heading_stack else ""
            nodes.append(PassageNode(
                node_id=nid,
                node_type="passage",
                work_id=work_id,
                path=rel_path,
                work_title=work_title,
                section_id=current_section_id,
                section_path=section_path,
                text=text,
                anchor=text[:160],
                text_hash=hashlib.sha256(text.encode()).hexdigest(),
                line_start=para_start_line,
                line_end=body_start + len(para_buf) - 1 if para_start_line is not None else None,
            ))
            para_buf.clear()
            para_start_line = None

        for line_idx, line in enumerate(body.split("\n")):
            abs_line = body_start + line_idx

            # Check for heading (markdown only)
            if is_markdown:
                hm = HEADING_RE.match(line)
                if hm:
                    _flush_paragraph()
                    level = len(hm.group(1))
                    title = hm.group(2).strip()

                    # Pop headings at same or deeper level
                    while heading_stack and heading_stack[-1][0] >= level:
                        heading_stack.pop()

                    section_counter += 1
                    sid = f"{work_id}:s{section_counter:05d}"
                    heading_stack.append((level, title, sid))
                    current_section_id = sid

                    section_path = " > ".join(t for _, t, _ in heading_stack)
                    nodes.append(PassageNode(
                        node_id=sid,
                        node_type="section",
                        work_id=work_id,
                        path=rel_path,
                        work_title=work_title,
                        section_id="",
                        section_path=section_path,
                        text=title,
                        anchor=title[:160],
                        text_hash=hashlib.sha256(title.encode()).hexdigest(),
                        line_start=abs_line,
                        line_end=abs_line,
                    ))
                    continue

                # Horizontal rule
                if HORIZONTAL_RULE_RE.match(line):
                    _flush_paragraph()
                    continue

            # Blank line flushes paragraph
            if not line.strip():
                _flush_paragraph()
                continue

            # Accumulate paragraph
            if para_start_line is None:
                para_start_line = abs_line
            para_buf.append(line)

        # Flush remaining
        _flush_paragraph()
        return nodes


# ---------------------------------------------------------------------------
# EmbeddingService
# ---------------------------------------------------------------------------
class EmbeddingService:
    """Generate embeddings via OpenRouter API or deterministic hash (for tests)."""

    def __init__(
        self,
        backend: str = "api",
        model: str = "openai/text-embedding-3-small",
        api_key: str | None = None,
        batch_size: int = 32,
        hash_dim: int = 256,
        max_retries: int = 6,
        backoff_base: float = 1.5,
    ):
        self.backend = backend
        self.model = model
        self.batch_size = min(batch_size, 256)
        self.hash_dim = hash_dim
        self._api_key = api_key
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._client: httpx.AsyncClient | None = None
        self._dim: int | None = None

    async def probe_dimension(self) -> int:
        """Discover embedding dimension by embedding a test string."""
        if self._dim is not None:
            return self._dim

        if self.backend == "hash":
            self._dim = self.hash_dim
            return self._dim

        vec = await self._embed_single_api("dimension probe")
        self._dim = len(vec)
        log.info("Embedding dimension: %d (model=%s)", self._dim, self.model)
        return self._dim

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Embed a list of texts. Returns vectors in same order as input."""
        if not texts:
            return []

        if self.backend == "hash":
            dim = self._dim or self.hash_dim
            return [self._hash_embedding(t, dim) for t in texts]

        all_vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            vectors = await self._embed_batch_api(batch)
            all_vectors.extend(vectors)

        return all_vectors

    @staticmethod
    def _hash_embedding(text: str, dim: int) -> list[float]:
        """Deterministic hash-based fake embedding (for testing without API)."""
        h = hashlib.sha256(text.encode("utf-8")).digest()
        # Expand hash to fill dim floats
        expanded = h
        while len(expanded) < dim * 4:
            expanded += hashlib.sha256(expanded).digest()
        raw_floats = struct.unpack(f"<{dim}f", expanded[: dim * 4])
        # Normalize to unit length
        norm = sum(x * x for x in raw_floats) ** 0.5
        if norm < 1e-9:
            return [0.0] * dim
        return [x / norm for x in raw_floats]

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=60)
        return self._client

    async def _embed_single_api(self, text: str) -> list[float]:
        """Embed a single text via API."""
        data = await self._post_embeddings({"model": self.model, "input": text})
        return data["data"][0]["embedding"]

    async def _embed_batch_api(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts via API."""
        data = await self._post_embeddings({"model": self.model, "input": texts})
        # Sort by index to guarantee order
        items = sorted(data["data"], key=lambda x: x["index"])
        return [item["embedding"] for item in items]

    async def _post_embeddings(self, payload: dict) -> dict:
        """POST to embeddings endpoint with retry and exponential backoff."""
        api_key = self._api_key or get_env("OPENROUTER_API_KEY")
        url = "https://openrouter.ai/api/v1/embeddings"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        client = await self._get_client()
        last_error: Exception | None = None

        for attempt in range(1, self._max_retries + 2):
            try:
                resp = await client.post(url, json=payload, headers=headers)

                if resp.status_code in (429, 500, 502, 503, 504):
                    if attempt > self._max_retries:
                        resp.raise_for_status()

                    # Check Retry-After header
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after:
                        delay = min(float(retry_after), 60.0)
                    else:
                        delay = min(
                            self._backoff_base * (2 ** (attempt - 1)),
                            30.0,
                        )

                    log.warning(
                        "Embedding API %d (attempt %d/%d), retrying in %.1fs",
                        resp.status_code, attempt, self._max_retries + 1, delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                return resp.json()

            except httpx.HTTPError as e:
                last_error = e
                if attempt > self._max_retries:
                    break
                delay = min(self._backoff_base * (2 ** (attempt - 1)), 30.0)
                log.warning("Embedding request error (attempt %d): %s, retrying in %.1fs", attempt, e, delay)
                await asyncio.sleep(delay)

        raise RuntimeError(f"Embedding API failed after {self._max_retries + 1} attempts: {last_error}")

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None


# ---------------------------------------------------------------------------
# IndexBuilder
# ---------------------------------------------------------------------------
class IndexBuilder:
    """Build FTS5 + zvec indexes from PassageNode lists."""

    def __init__(
        self,
        writer_name: str,
        output_dir: Path | None = None,
        embedding_service: EmbeddingService | None = None,
        overwrite: bool = False,
    ):
        self.writer_name = writer_name
        self.overwrite = overwrite
        self._embedding = embedding_service

        if output_dir is None:
            project_root = Path(__file__).parents[2]
            self.output_dir = project_root / "data" / "retriever" / writer_name
        else:
            self.output_dir = Path(output_dir)

    async def build(
        self,
        nodes: list[PassageNode],
        skip_fts: bool = False,
        skip_zvec: bool = False,
    ) -> BuildResult:
        """Build FTS5 and/or zvec indexes from passage nodes."""
        start = time.monotonic()
        result = BuildResult(
            writer_name=self.writer_name,
            output_dir=str(self.output_dir),
            total_nodes=len(nodes),
        )

        if not nodes:
            result.errors.append("No nodes to index")
            return result

        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Build FTS
        if not skip_fts:
            fts_path = self.output_dir / "fts.db"
            if fts_path.exists():
                if self.overwrite:
                    fts_path.unlink()
                else:
                    result.errors.append(f"FTS index already exists: {fts_path} (use --overwrite)")
                    skip_fts = True

            if not skip_fts:
                result.fts_passages = self._build_fts(nodes, fts_path)
                log.info("FTS index built: %d passages → %s", result.fts_passages, fts_path)

        # Build zvec
        if not skip_zvec:
            zvec_path = self.output_dir / "zvec_passages"
            if zvec_path.exists():
                if self.overwrite:
                    shutil.rmtree(zvec_path)
                else:
                    result.errors.append(f"Zvec index already exists: {zvec_path} (use --overwrite)")
                    skip_zvec = True

            if not skip_zvec:
                count, dim = await self._build_zvec(nodes, zvec_path)
                result.zvec_passages = count
                result.zvec_dim = dim
                log.info("Zvec index built: %d passages (dim=%d) → %s", count, dim, zvec_path)

        result.duration_seconds = time.monotonic() - start

        # Write build manifest
        self._write_manifest(result)

        return result

    def _build_fts(self, nodes: list[PassageNode], db_path: Path) -> int:
        """Build SQLite FTS5 index."""
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")

        # Create schema
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS passages (
                node_id TEXT PRIMARY KEY,
                work_id TEXT NOT NULL,
                path TEXT NOT NULL,
                work_title TEXT,
                section_id TEXT,
                section_path TEXT,
                text TEXT NOT NULL,
                anchor TEXT,
                text_hash TEXT,
                line_start INTEGER,
                line_end INTEGER
            );

            CREATE INDEX IF NOT EXISTS idx_passages_work_id ON passages(work_id);
            CREATE INDEX IF NOT EXISTS idx_passages_section_id ON passages(section_id);

            CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
                node_id UNINDEXED,
                work_id,
                path,
                work_title,
                section_id,
                section_path,
                text,
                tokenize='unicode61 remove_diacritics 2'
            );
        """)

        # Insert passages (only passage-type nodes go into FTS)
        passage_nodes = [n for n in nodes if n.node_type == "passage"]
        batch_size = 2000
        count = 0

        for i in range(0, len(passage_nodes), batch_size):
            batch = passage_nodes[i : i + batch_size]
            with conn:
                for n in batch:
                    conn.execute(
                        """INSERT OR REPLACE INTO passages
                           (node_id, work_id, path, work_title, section_id,
                            section_path, text, anchor, text_hash, line_start, line_end)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (n.node_id, n.work_id, n.path, n.work_title, n.section_id,
                         n.section_path, n.text, n.anchor, n.text_hash,
                         n.line_start, n.line_end),
                    )
                    conn.execute(
                        """INSERT OR REPLACE INTO passages_fts
                           (rowid, node_id, work_id, path, work_title,
                            section_id, section_path, text)
                           VALUES (
                            (SELECT rowid FROM passages WHERE node_id = ?),
                            ?, ?, ?, ?, ?, ?, ?)""",
                        (n.node_id,
                         n.node_id, n.work_id, n.path, n.work_title,
                         n.section_id, n.section_path, n.text),
                    )
                    count += 1

        # Write meta
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                      ("index_version", "content-pipeline-indexer-v1"))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                      ("built_at", now))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                      ("writer_name", self.writer_name))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                      ("passages_count", str(count)))
        conn.commit()
        conn.close()

        return count

    async def _build_zvec(
        self, nodes: list[PassageNode], zvec_path: Path,
    ) -> tuple[int, int]:
        """Build zvec vector index. Returns (count, dimension)."""
        try:
            import zvec as zvec_lib
        except ImportError:
            raise RuntimeError(
                "zvec is required for vector index building. "
                "Install with: pip install 'content-pipeline[retriever]'"
            )

        if self._embedding is None:
            raise RuntimeError("EmbeddingService is required for vector index building")

        # Probe embedding dimension
        dim = await self._embedding.probe_dimension()

        # Create collection schema
        schema = zvec_lib.CollectionSchema(
            name=f"{self.writer_name}_passages",
            fields=[
                zvec_lib.FieldSchema("node_ref", zvec_lib.DataType.STRING,
                                     nullable=True, index_param=zvec_lib.InvertIndexParam()),
                zvec_lib.FieldSchema("text", zvec_lib.DataType.STRING),
                zvec_lib.FieldSchema("work_id", zvec_lib.DataType.STRING,
                                     nullable=True, index_param=zvec_lib.InvertIndexParam()),
                zvec_lib.FieldSchema("path", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("work_title", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("section_path", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("section_id", zvec_lib.DataType.STRING,
                                     nullable=True, index_param=zvec_lib.InvertIndexParam()),
                zvec_lib.FieldSchema("anchor", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("text_hash", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("line_start", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("line_end", zvec_lib.DataType.STRING, nullable=True),
                zvec_lib.FieldSchema("node_type", zvec_lib.DataType.STRING,
                                     nullable=True, index_param=zvec_lib.InvertIndexParam()),
            ],
            vectors=[
                zvec_lib.VectorSchema(
                    "text_embedding",
                    zvec_lib.DataType.VECTOR_FP32,
                    dim,
                    index_param=zvec_lib.HnswIndexParam(metric_type=zvec_lib.MetricType.COSINE),
                )
            ],
        )

        option = zvec_lib.CollectionOption(enable_mmap=True)
        collection = zvec_lib.create(str(zvec_path), schema=schema, option=option)

        # Process in batches
        passage_nodes = [n for n in nodes if n.node_type == "passage"]
        count = 0
        batch_size = self._embedding.batch_size
        flush_every = 10

        for batch_idx in range(0, len(passage_nodes), batch_size):
            batch = passage_nodes[batch_idx : batch_idx + batch_size]

            # Compose embedding text
            embed_texts = [self._compose_embedding_text(n) for n in batch]

            # Get embeddings
            vectors = await self._embedding.embed_batch(embed_texts)

            # Insert documents
            docs = []
            for node, vec in zip(batch, vectors):
                doc_id = "n_" + hashlib.sha1(node.node_id.encode("utf-8")).hexdigest()
                docs.append(zvec_lib.Doc(
                    id=doc_id,
                    vectors={"text_embedding": vec},
                    fields={
                        "node_ref": node.node_id,
                        "text": node.text,
                        "work_id": node.work_id,
                        "path": node.path,
                        "work_title": node.work_title,
                        "section_path": node.section_path,
                        "section_id": node.section_id,
                        "anchor": node.anchor,
                        "text_hash": node.text_hash,
                        "line_start": str(node.line_start) if node.line_start is not None else "",
                        "line_end": str(node.line_end) if node.line_end is not None else "",
                        "node_type": node.node_type,
                    },
                ))
            collection.upsert(docs)
            count += len(docs)

            # Flush periodically
            batch_num = batch_idx // batch_size + 1
            if batch_num % flush_every == 0:
                collection.flush()
                log.info("Zvec progress: %d/%d passages", count, len(passage_nodes))

        collection.flush()
        collection.close()
        return count, dim

    @staticmethod
    def _compose_embedding_text(node: PassageNode) -> str:
        """Compose text for embedding: work_title + section_path + text."""
        parts = [
            node.work_title,
            node.section_path,
            node.text,
        ]
        return "\n".join(p.strip() for p in parts if p and p.strip())

    def _write_manifest(self, result: BuildResult) -> None:
        """Write build_manifest.json to output directory."""
        manifest = {
            "index_version": "content-pipeline-indexer-v1",
            "built_at": datetime.now(timezone.utc).isoformat(),
            "writer_name": result.writer_name,
            "embedding_model": self._embedding.model if self._embedding else "none",
            "embedding_backend": self._embedding.backend if self._embedding else "none",
            "embedding_dim": result.zvec_dim,
            "total_nodes": result.total_nodes,
            "fts_passages": result.fts_passages,
            "zvec_passages": result.zvec_passages,
            "duration_seconds": round(result.duration_seconds, 2),
        }
        manifest_path = self.output_dir / "build_manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _sanitize_work_id(raw: str) -> str:
    """Sanitize a string into a valid work_id: lowercase, alphanumeric + ._-"""
    s = raw.lower().strip()
    s = re.sub(r"\s+", "_", s)
    s = _WORK_ID_RE.sub("", s)
    s = _MULTI_UNDERSCORE.sub("_", s)
    s = s.strip("._-")
    return s or "work"
