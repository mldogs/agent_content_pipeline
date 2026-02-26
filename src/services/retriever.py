"""Corpus retriever service — hybrid FTS5 + vector search.

Ported from jung_bot's Phase 1 retriever. Each writer archetype can have
its own index directory with:
  - fts.db          — SQLite FTS5 full-text index
  - zvec_passages/  — zvec vector store (BGE-M3 or similar embeddings)

If no index exists for a writer, search_works returns empty results gracefully.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx

from src.utils.config import get_env
from src.utils.logging import get_logger

log = get_logger("services.retriever")


class RetrieverResult:
    __slots__ = ("text", "source", "score", "node_ref")

    def __init__(self, text: str, source: str, score: float = 0.0, node_ref: str = ""):
        self.text = text
        self.source = source
        self.score = score
        self.node_ref = node_ref

    def to_dict(self) -> dict:
        return {"text": self.text, "source": self.source, "score": self.score, "node_ref": self.node_ref}


class CorpusRetriever:
    """Hybrid FTS5 + vector retriever over a writer's corpus."""

    def __init__(self, index_dir: str | Path, mode: str = "hybrid_rrf"):
        self.index_dir = Path(index_dir)
        self.mode = mode
        self._fts_conn: sqlite3.Connection | None = None
        self._http: httpx.AsyncClient | None = None

    @property
    def available(self) -> bool:
        """Check if any index exists for this retriever."""
        fts_path = self.index_dir / "fts.db"
        zvec_path = self.index_dir / "zvec_passages"
        return fts_path.exists() or zvec_path.exists()

    def _get_fts_conn(self) -> sqlite3.Connection | None:
        fts_path = self.index_dir / "fts.db"
        if not fts_path.exists():
            return None
        if self._fts_conn is None:
            self._fts_conn = sqlite3.connect(str(fts_path), check_same_thread=False)
            self._fts_conn.row_factory = sqlite3.Row
        return self._fts_conn

    async def search(
        self,
        query: str,
        top_k: int = 3,
        work_scope: list[str] | None = None,
    ) -> list[RetrieverResult]:
        """Search corpus using available methods (FTS, vector, or API)."""
        if not query.strip():
            return []

        # Try API-based retriever first (if running as a service)
        api_url = self._get_api_url()
        if api_url:
            try:
                return await self._search_api(api_url, query, top_k, work_scope)
            except Exception as e:
                log.warning("Retriever API failed, falling back to local: %s", e)

        # Fallback to local FTS search
        results = self._search_fts(query, top_k, work_scope)
        if results:
            return results

        # Try local vector search via zvec
        try:
            return await self._search_vector(query, top_k)
        except Exception as e:
            log.warning("Vector search failed: %s", e)
            return []

    def _get_api_url(self) -> str | None:
        """Check if a retriever API is available."""
        import os
        url = os.environ.get("RETRIEVER_API_URL", "").strip()
        return url if url else None

    async def _search_api(
        self,
        api_url: str,
        query: str,
        top_k: int,
        work_scope: list[str] | None,
    ) -> list[RetrieverResult]:
        """Search via HTTP API (compatible with jung_bot retriever)."""
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=30)

        payload = {
            "query": query,
            "modes": [self.mode],
            "index_dir": str(self.index_dir),
            "top_k": top_k,
            "candidate_multiplier": 4,
            "use_quality_filter": True,
            "expand_neighbors": True,
            "neighbor_strategy": "dynamic",
            "max_context_tokens": 10000,
        }
        if work_scope:
            payload["work_scope"] = work_scope

        resp = await self._http.post(f"{api_url}/api/search", json=payload)
        resp.raise_for_status()
        data = resp.json()

        mode_result = data.get("modes", {}).get(self.mode, {})
        if not mode_result.get("ok"):
            raise ValueError(mode_result.get("error", "retriever mode error"))

        rows = mode_result.get("query", {}).get("results", [])
        results = []
        for r in rows[:top_k]:
            text = r.get("expanded_text") or r.get("excerpt", "")
            source = r.get("work_id", "")
            score = r.get("scores", {}).get("rrf", 0)
            node_ref = r.get("node_ref", "")
            results.append(RetrieverResult(text=text, source=source, score=score, node_ref=node_ref))

        return results

    def _search_fts(
        self,
        query: str,
        top_k: int,
        work_scope: list[str] | None,
    ) -> list[RetrieverResult]:
        """Search using SQLite FTS5 full-text search."""
        conn = self._get_fts_conn()
        if conn is None:
            return []

        # Check which tables exist
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}

        if "passages_fts" not in tables:
            return []

        # Build FTS query — simple match
        fts_query = query.replace('"', '""')

        sql = """
            SELECT p.text, p.work_id, p.node_id AS node_ref,
                   rank AS score
            FROM passages_fts f
            JOIN passages p ON p.rowid = f.rowid
            WHERE passages_fts MATCH ?
        """
        params: list[Any] = [fts_query]

        if work_scope:
            placeholders = ",".join("?" * len(work_scope))
            sql += f" AND p.work_id IN ({placeholders})"
            params.extend(work_scope)

        sql += " ORDER BY rank LIMIT ?"
        params.append(top_k)

        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            # FTS match syntax error — try simpler query
            words = query.split()[:5]
            simple_query = " OR ".join(f'"{w}"' for w in words if w.strip())
            if not simple_query:
                return []
            params[0] = simple_query
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return []

        return [
            RetrieverResult(
                text=row["text"],
                source=row["work_id"],
                score=abs(row["score"]) if row["score"] else 0,
                node_ref=row["node_ref"] or "",
            )
            for row in rows
        ]

    async def _search_vector(self, query: str, top_k: int) -> list[RetrieverResult]:
        """Search using zvec vector store with embeddings via OpenRouter."""
        zvec_path = self.index_dir / "zvec_passages"
        if not zvec_path.exists():
            return []

        try:
            import zvec as zvec_lib
        except ImportError:
            log.debug("zvec not installed, skipping vector search")
            return []

        embedding = await self._get_embedding(query)
        if not embedding:
            return []

        option = zvec_lib.CollectionOption(read_only=True, enable_mmap=True)
        collection = zvec_lib.open(str(zvec_path), option=option)

        # Determine available fields
        fields = getattr(getattr(collection, "schema", None), "fields", None)
        field_names = set()
        if isinstance(fields, dict):
            field_names = set(fields.keys())
        elif isinstance(fields, list):
            for item in fields:
                n = getattr(item, "name", None)
                if isinstance(n, str):
                    field_names.add(n)

        output_fields = [f for f in ["text", "source", "work_id", "node_ref"] if f in field_names]

        results_raw = collection.query(
            vectors=zvec_lib.VectorQuery("text_embedding", vector=embedding),
            topk=top_k,
            output_fields=output_fields,
            include_vector=False,
        )

        results = []
        for r in results_raw:
            text = self._get_field(r, "text") or ""
            source = self._get_field(r, "work_id") or self._get_field(r, "source") or ""
            node_ref = self._get_field(r, "node_ref") or ""
            score = getattr(r, "score", 0) if hasattr(r, "score") else (r.get("score", 0) if isinstance(r, dict) else 0)
            results.append(RetrieverResult(text=text, source=source, score=score, node_ref=node_ref))

        return results

    @staticmethod
    def _get_field(obj: Any, name: str) -> Any:
        if isinstance(obj, dict):
            fields = obj.get("fields")
            if isinstance(fields, dict) and name in fields:
                return fields[name]
            return obj.get(name)
        fields = getattr(obj, "fields", None)
        if isinstance(fields, dict) and name in fields:
            return fields[name]
        return getattr(obj, name, None)

    async def _get_embedding(self, text: str) -> list[float] | None:
        """Get embedding via OpenRouter API."""
        try:
            api_key = get_env("OPENROUTER_API_KEY")
        except ValueError:
            return None

        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=30)

        import os
        model = os.environ.get("EMBEDDING_MODEL", "openai/text-embedding-3-small")

        try:
            resp = await self._http.post(
                "https://openrouter.ai/api/v1/embeddings",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={"model": model, "input": text},
            )
            resp.raise_for_status()
            data = resp.json()
            return data["data"][0]["embedding"]
        except Exception as e:
            log.warning("Embedding request failed: %s", e)
            return None

    async def close(self) -> None:
        if self._fts_conn:
            self._fts_conn.close()
            self._fts_conn = None
        if self._http and not self._http.is_closed:
            await self._http.aclose()
            self._http = None
