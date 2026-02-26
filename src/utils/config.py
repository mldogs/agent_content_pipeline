from __future__ import annotations

import json
import os
from pathlib import Path
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()

_CONFIG_DIR = Path(__file__).parents[2] / "config"


def _resolve_env_vars(obj: dict | list | str) -> dict | list | str:
    """Replace ${VAR} placeholders with environment variable values."""
    if isinstance(obj, str):
        if obj.startswith("${") and obj.endswith("}"):
            return os.getenv(obj[2:-1], obj)
        return obj
    if isinstance(obj, dict):
        return {k: _resolve_env_vars(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_resolve_env_vars(i) for i in obj]
    return obj


def load_json_config(relative_path: str) -> dict:
    path = _CONFIG_DIR / relative_path
    with open(path) as f:
        data = json.load(f)
    return _resolve_env_vars(data)


def load_agent_config(agent_name: str) -> dict:
    return load_json_config(f"agents/{agent_name}.json")


def load_writer_config(archetype: str) -> dict:
    return load_json_config(f"agents/writers/{archetype}.json")


@lru_cache
def get_pipeline_config() -> dict:
    return load_json_config("pipeline.json")


@lru_cache
def get_channel_config() -> dict:
    return load_json_config("channel.json")


def get_sources_config() -> dict:
    return load_json_config("sources.json")


def get_env(key: str, default: str | None = None) -> str:
    value = os.getenv(key, default)
    if value is None:
        raise ValueError(f"Environment variable {key} is required")
    return value
