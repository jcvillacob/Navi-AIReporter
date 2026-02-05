import asyncio
import os
import random
from typing import Any, Dict

import httpx


class CloudfleetError(RuntimeError):
    pass


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _mock_enabled(api_base: str) -> bool:
    env_value = os.getenv("MOCK_CLOUDFLEET", "")
    if env_value:
        return _truthy(env_value)
    return not api_base


async def send_report(payload: Dict[str, Any]) -> Dict[str, Any]:
    api_base = os.getenv("CLOUDFLEET_API_BASE", "").rstrip("/")
    token = os.getenv("CLOUDFLEET_TOKEN", "")

    if _mock_enabled(api_base):
        latency_ms = int(os.getenv("MOCK_CLOUDFLEET_LATENCY_MS", "200"))
        fail_rate = float(os.getenv("MOCK_CLOUDFLEET_FAIL_RATE", "0"))
        if latency_ms > 0:
            await asyncio.sleep(latency_ms / 1000)
        if fail_rate > 0 and random.random() < fail_rate:
            raise CloudfleetError("Cloudfleet mock failure")
        return {
            "status": "mocked",
            "message": "Cloudfleet mock response",
            "payload": payload,
        }

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    url = f"{api_base}/maintenance/reports"

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(url, json=payload, headers=headers)

    if response.status_code >= 400:
        raise CloudfleetError(f"Cloudfleet error {response.status_code}: {response.text}")

    try:
        return response.json()
    except ValueError:
        return {"status": "ok", "raw": response.text}
