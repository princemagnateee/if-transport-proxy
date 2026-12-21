import os
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="IF Transport Proxy")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

CANDIDATE_URLS = [
    "https://city.dozor.tech/ua/iv-frankivsk/data",
    "https://city.dozor.tech/ua/iv-frankivsk/city/data",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://city.dozor.tech/ua/iv-frankivsk",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}


def adapt_dozor(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    return {"raw": payload}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/transport")
async def get_transport(
    t: int = Query(default=1),
    h: int = Query(default=0),
) -> dict[str, Any]:
    env_url = (os.getenv("DOZOR_BASE_URL") or "").strip()
    urls = ([env_url] if env_url else []) + [
        u for u in CANDIDATE_URLS if u != env_url
    ]

    errors: list[str] = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=10.0),
        follow_redirects=True,
        headers=HEADERS,
    ) as client:
        for base_url in urls:
            target = base_url.rstrip("/")
            if not target.endswith("/data"):
                target = f"{target}/data"
            try:
                resp = await client.get(target, params={"t": t, "h": h})
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError:
                    data = {"raw_text": resp.text[:5000]}
                return adapt_dozor(data)
            except Exception as exc:
                errors.append(f"{target} -> {type(exc).__name__}: {exc}")

    raise HTTPException(
        status_code=502,
        detail={"message": "All DozoR endpoints failed", "attempts": errors},
    )
