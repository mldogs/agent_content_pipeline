#!/usr/bin/env python3
"""Build corpus retriever index for a writer archetype.

Usage:
    # From a directory of .md/.txt files
    python scripts/build_index.py --writer musk --corpus-dir ./corpus/musk/

    # From a pre-structured JSONL file
    python scripts/build_index.py --writer musk --input-jsonl ./passages.jsonl

    # Test mode (no API calls, deterministic hash embeddings)
    python scripts/build_index.py --writer musk --corpus-dir ./corpus/musk/ --embedding-backend hash

    # Overwrite existing index
    python scripts/build_index.py --writer musk --corpus-dir ./corpus/musk/ --overwrite
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Ensure project root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.indexer import DocumentParser, EmbeddingService, IndexBuilder
from src.utils.logging import get_logger

log = get_logger("scripts.build_index")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Build corpus retriever index (FTS5 + zvec) for a writer archetype.",
    )
    p.add_argument("--writer", required=True, help="Writer archetype name (e.g. jung, musk)")

    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--corpus-dir", type=Path, help="Directory of .md/.txt source files")
    source.add_argument("--input-jsonl", type=Path, help="Pre-structured JSONL file")

    p.add_argument("--output-dir", type=Path, default=None,
                    help="Output directory (default: data/retriever/<writer>/)")
    p.add_argument("--embedding-backend", choices=["api", "hash"], default="api",
                    help="Embedding backend: 'api' (OpenRouter) or 'hash' (local, for tests)")
    p.add_argument("--embedding-model", default="openai/text-embedding-3-small",
                    help="Embedding model name (default: openai/text-embedding-3-small)")
    p.add_argument("--batch-size", type=int, default=32,
                    help="Embedding batch size (default: 32)")
    p.add_argument("--hash-dim", type=int, default=256,
                    help="Hash embedding dimension (default: 256, only for --embedding-backend hash)")
    p.add_argument("--overwrite", action="store_true",
                    help="Overwrite existing index if present")
    p.add_argument("--skip-fts", action="store_true", help="Skip FTS5 index build")
    p.add_argument("--skip-zvec", action="store_true", help="Skip zvec vector index build")

    return p.parse_args()


async def main() -> None:
    args = parse_args()

    # 1. Parse documents
    parser = DocumentParser()
    if args.corpus_dir:
        nodes = parser.parse_directory(args.corpus_dir)
    else:
        nodes = parser.parse_jsonl(args.input_jsonl)

    log.info("Parsed %d nodes from source", len(nodes))
    passages = [n for n in nodes if n.node_type == "passage"]
    sections = [n for n in nodes if n.node_type == "section"]
    log.info("  passages: %d, sections: %d", len(passages), len(sections))

    # 2. Setup embedding service
    embedding_svc = EmbeddingService(
        backend=args.embedding_backend,
        model=args.embedding_model,
        batch_size=args.batch_size,
        hash_dim=args.hash_dim,
    )

    # 3. Build index
    builder = IndexBuilder(
        writer_name=args.writer,
        output_dir=args.output_dir,
        embedding_service=embedding_svc,
        overwrite=args.overwrite,
    )

    result = await builder.build(
        nodes,
        skip_fts=args.skip_fts,
        skip_zvec=args.skip_zvec,
    )

    # 4. Report
    log.info("Build complete in %.1fs", result.duration_seconds)
    log.info("  FTS passages: %d", result.fts_passages)
    log.info("  Zvec passages: %d (dim=%d)", result.zvec_passages, result.zvec_dim)
    log.info("  Output: %s", result.output_dir)

    if result.errors:
        for err in result.errors:
            log.warning("  Warning: %s", err)

    await embedding_svc.close()


if __name__ == "__main__":
    asyncio.run(main())
