import os
import time
from typing import Any
import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="IF Transport DozoR Proxy")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

BASE_URL = os.getenv(
    "DOZOR_BASE_URL",
    "https://city.dozor.tech/ua/iv-frankivsk/data",
)
VEHICLES_URL = os.getenv("DOZOR_VEHICLES_URL", "")
CACHE_TTL = float(os.getenv("CACHE_TTL", "5"))
STALE_TTL = float(os.getenv("STALE_TTL", "60"))

_cache: dict[str, dict[str, Any]] = {}

HEADERS = {
    "User-Agent": os.getenv(
        "DOZOR_USER_AGENT",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    ),
    "Referer": "https://city.dozor.tech/ua/iv-frankivsk/city",
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "XMLHttpRequest",
}


def _parse_color(olc: str | None) -> str:
    if not olc:
        return "#38bdf8"
    parts = [p.strip() for p in olc.split(",")]
    if len(parts) >= 3:
        try:
            r, g, b = int(parts[0]), int(parts[1]), int(parts[2])
            return f"#{r:02x}{g:02x}{b:02x}"
        except ValueError:
            pass
    return "#38bdf8"


def adapt_dozor(raw: dict[str, Any], vehicles_raw: Any = None) -> dict[str, Any]:
    items = raw.get("data") if isinstance(raw, dict) else []
    if not isinstance(items, list):
        items = []

    routes: list[dict[str, Any]] = []
    stops_map: dict[int, dict[str, Any]] = {}

    for item in items:
        route_id = item.get("id")
        code = str(item.get("sNm") or route_id or "")
        names = item.get("nm") or []
        title = names[0] if isinstance(names, list) and names else code
        inf = str(item.get("inf") or "")
        transport_type = "trolleybus" if "2" in inf else "bus"
        color = _parse_color(item.get("oLC"))

        path: list[list[float]] = []
        for ln in item.get("lns") or []:
            pts = ln.get("pts") or []
            for pt in pts:
                if "lat" in pt and "lng" in pt:
                    coord = [float(pt["lat"]), float(pt["lng"])]
                    if not path or path[-1] != coord:
                        path.append(coord)

        stop_ids: list[int] = []
        for zn in item.get("zns") or []:
            zid = zn.get("id")
            if zid is None:
                continue
            zid_int = int(zid)
            stop_ids.append(zid_int)
            if zid_int not in stops_map:
                zn_names = zn.get("nm") or []
                ctr = zn.get("ctr") or zn.get("pt") or {}
                stops_map[zid_int] = {
                    "id": zid_int,
                    "name": zn_names[0] if isinstance(zn_names, list) and zn_names else str(zid_int),
                    "lat": ctr.get("lat"),
                    "lng": ctr.get("lng"),
                    "routes": [code],
                }
            else:
                if code not in stops_map[zid_int]["routes"]:
                    stops_map[zid_int]["routes"].append(code)

        if not path:
            path = [
                [stops_map[s]["lat"], stops_map[s]["lng"]]
                for s in stop_ids
                if s in stops_map and stops_map[s]["lat"] is not None
            ]

        routes.append({
            "id": route_id,
            "code": code,
            "name": title,
            "type": transport_type,
            "color": color,
            "stops": stop_ids,
            "path": path,
        })

    buses: list[dict[str, Any]] = []
    if isinstance(vehicles_raw, dict):
        v_list = vehicles_raw.get("data") or vehicles_raw.get("buses") or []
    elif isinstance(vehicles_raw, list):
        v_list = vehicles_raw
    else:
        v_list = []

    for idx, v in enumerate(v_list):
        if not isinstance(v, dict):
            continue
        lat = v.get("lat") or v.get("y")
        lng = v.get("lng") or v.get("lon") or v.get("x")
        if lat is None or lng is None:
            continue
        buses.append({
            "id": v.get("id") or f"v-{idx}",
            "route": str(v.get("route") or v.get("rId") or v.get("sNm") or ""),
            "lat": float(lat),
            "lng": float(lng),
            "bearing": v.get("bearing") or v.get("dir") or v.get("az") or 0,
        })

    return {
        "hash": raw.get("hash") if isinstance(raw, dict) else None,
        "routes": routes,
        "stops": list(stops_map.values()),
        "buses": buses,
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/transport")
async def get_transport(
    t: int = Query(default=1),
    h: int = Query(default=0),
) -> dict[str, Any]:
    cache_key = f"{t}:{h}"
    now = time.time()
    cached = _cache.get(cache_key)

    if cached and (now - cached["ts"]) < CACHE_TTL:
        return {**cached["payload"], "stale": False, "age_sec": int(now - cached["ts"])}

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(BASE_URL, params={"t": t, "h": h}, headers=HEADERS)
            resp.raise_for_status()
            raw = resp.json()

            vehicles_raw = None
            if VEHICLES_URL:
                v_resp = await client.get(VEHICLES_URL, headers=HEADERS)
                if v_resp.status_code == 200:
                    vehicles_raw = v_resp.json()

        adapted = adapt_dozor(raw, vehicles_raw)
        _cache[cache_key] = {"ts": now, "payload": adapted}
        return {**adapted, "stale": False, "age_sec": 0}

    except Exception as exc:
        if cached and (now - cached["ts"]) <= STALE_TTL:
            return {
                **cached["payload"],
                "stale": True,
                "age_sec": int(now - cached["ts"]),
                "warning": str(exc),
            }
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}")
