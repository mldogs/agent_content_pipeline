from __future__ import annotations

import base64
from pathlib import Path

import httpx

from src.utils.config import get_env
from src.utils.logging import get_logger

log = get_logger("services.openrouter")

_IMAGES_DIR = Path(__file__).parents[2] / "data" / "images"
_API_URL = "https://openrouter.ai/api/v1/chat/completions"


class OpenRouterClient:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or get_env("OPENROUTER_API_KEY")
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=120,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    async def generate_image(
        self,
        prompt: str,
        model: str = "google/gemini-2.0-flash-exp:free",
        filename: str = "image",
    ) -> Path:
        """Generate an image via OpenRouter and save to disk."""
        _IMAGES_DIR.mkdir(parents=True, exist_ok=True)

        client = await self._get_client()
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": f"Generate an image: {prompt}. Return ONLY the image, no text.",
                }
            ],
        }

        response = await client.post(_API_URL, json=payload)
        response.raise_for_status()
        data = response.json()

        content = data["choices"][0]["message"]["content"]

        # Handle different response formats
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    image_data = part["image_url"]["url"]
                    if image_data.startswith("data:"):
                        header, b64 = image_data.split(",", 1)
                        ext = "png" if "png" in header else "jpg"
                        image_bytes = base64.b64decode(b64)
                        path = _IMAGES_DIR / f"{filename}.{ext}"
                        path.write_bytes(image_bytes)
                        log.info("Saved image: %s", path)
                        return path

        # If content is a base64 string directly
        if isinstance(content, str) and len(content) > 1000:
            try:
                image_bytes = base64.b64decode(content)
                path = _IMAGES_DIR / f"{filename}.png"
                path.write_bytes(image_bytes)
                log.info("Saved image: %s", path)
                return path
            except Exception:
                pass

        raise ValueError(f"Unexpected image response format from {model}")

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
