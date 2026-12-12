"""Both clients speak the same HTTP/JSON contract, including in the single-process launcher."""

import os

import httpx
from fastapi import HTTPException


async def lookup(question: str) -> dict:
    url = os.getenv("BRAIN_URL", "")
    transport = None
    if not url:
        from task1.api import brain

        transport = httpx.ASGITransport(app=brain)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url=url or "http://brain", timeout=90
        ) as client:
            r = await client.post(
                "/query", json={"question": question[:6000], "create_ticket": False}
            )
            r.raise_for_status()
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(
            503, "Knowledge service unavailable. Review manually before continuing."
        ) from exc
