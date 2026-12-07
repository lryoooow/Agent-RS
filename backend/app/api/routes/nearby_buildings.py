"""Read-only workbench map data. The cache contains public OSM geometry only."""
import asyncio
from collections import OrderedDict, deque
import json
from time import monotonic
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Body, HTTPException, Response
from fastapi.responses import JSONResponse

from app.api.errors import api_error
from app.auth import peek_current_user_id
from app.core.settings import get_settings
from app.services.nearby_buildings import (
    BoxArea,
    MAX_BUILDINGS,
    RadiusArea,
    building_collection,
    osm06_to_overpass_elements,
    overpass_query,
)
from app.services.overture_buildings import OvertureUnavailableError, fetch_overture_buildings

router = APIRouter(prefix="/map", tags=["map"])
Area = RadiusArea | BoxArea
CacheKey = Area
_cache: OrderedDict[CacheKey, tuple[float, bytes]] = OrderedDict()
_pending: dict[tuple[CacheKey, bool, bool], asyncio.Task[bytes]] = {}
_waiters: dict[tuple[CacheKey, bool, bool], int] = {}
_user_inflight: dict[str, int] = {}
_user_windows: dict[str, deque[float]] = {}
_MAX_BYTES = 10 * 1024 * 1024
_MAX_CACHE_ENTRIES = 32
_MAX_GLOBAL_PENDING = 6
_MAX_USER_INFLIGHT = 3
_USER_RATE_LIMIT = 20
_USER_RATE_WINDOW_SECONDS = 60.0
_FRESH_SECONDS = 600
_STALE_SECONDS = 86_400


def _cache_key(area: Area) -> CacheKey:
    if isinstance(area, RadiusArea):
        return RadiusArea(
            mode="radius",
            center=(round(area.center[0], 4), round(area.center[1], 4)),
            radius_m=area.radius_m,
        )
    w, s, e, n = (round(coord, 4) for coord in area.bbox)
    if w < e and s < n:
        try:
            return BoxArea(mode="bbox", bbox=(w, s, e, n))
        except ValueError:
            pass
    return area


def _check_user_rate_limit(user_id: str) -> None:
    now = monotonic()
    window = _user_windows.setdefault(user_id, deque())
    cutoff = now - _USER_RATE_WINDOW_SECONDS
    while window and window[0] <= cutoff:
        window.popleft()
    if len(window) >= _USER_RATE_LIMIT:
        raise api_error(429, "BUILDING_DATA_BUSY", "建筑查询过于频繁，请稍后重试。")
    window.append(now)


def _convert(area: Area, raw: bytearray, include_enclosing: bool) -> bytes:
    try:
        payload = json.loads(raw)
        elements = payload["elements"]
        if not isinstance(elements, list) or not all(isinstance(e, dict) for e in elements):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise api_error(502, "BUILDING_DATA_INVALID", "建筑数据源返回了无效数据，请稍后重试。") from None
    if payload.get("remark"):
        error = api_error(503, "BUILDING_DATA_INCOMPLETE", "数据源未完成查询，请缩小范围或稍后重试。")
        remark = str(payload["remark"]).lower()
        if "timed out" in remark or "timeout" in remark:
            error.detail["reason"] = "timeout"
        raise error
    if len(elements) > MAX_BUILDINGS:
        raise api_error(413, "BUILDING_AREA_DENSE", "范围内建筑过多，请缩小半径或重新框选。")
    result = building_collection(area, elements)
    if not include_enclosing:
        result["coverage"] = "bbox_only"
    return JSONResponse(result).body


def _overpass_endpoints() -> list[str]:
    settings = get_settings()
    primary = settings.overpass_url.strip()
    extras = [u.strip() for u in settings.overpass_fallback_urls.split(",") if u.strip()]
    urls: list[str] = []
    for u in [primary, *extras]:
        if u and u not in urls:
            urls.append(u)
    return urls


async def _fetch_single(url: str, area: Area, *, include_enclosing: bool, per_attempt_timeout: float) -> bytes:
    headers = {"User-Agent": "Agent-RS/1.0 (+https://github.com/lryoooow/Agent-RS)", "Accept": "application/json"}
    async with asyncio.timeout(per_attempt_timeout + 2.0), httpx.AsyncClient(
        timeout=per_attempt_timeout, headers=headers, trust_env=False, follow_redirects=False
    ) as client:
        query = overpass_query(area, include_enclosing=include_enclosing)
        async with client.stream("POST", url, data={"data": query}) as response:
            if response.status_code in (406, 429):
                raise api_error(429, "BUILDING_DATA_BUSY", "建筑数据源正在限流，请稍后重试。")
            if response.status_code in (408, 504):
                raise api_error(504, "BUILDING_DATA_TIMEOUT", "建筑数据查询超时，请稍后重试。")
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(raw) + len(chunk) > _MAX_BYTES:
                    raise api_error(413, "BUILDING_AREA_DENSE", "建筑数据量过大，请缩小查询范围。")
                raw.extend(chunk)
    return await asyncio.to_thread(_convert, area, raw, include_enclosing)


async def _fetch(
    area: Area,
    *,
    include_enclosing: bool,
    use_fallbacks: bool = True,
    per_attempt_timeout: float | None = None,
) -> bytes:
    endpoints = _overpass_endpoints()
    if not use_fallbacks:
        endpoints = endpoints[:1]
    last_exc: HTTPException | None = None
    per_timeout = per_attempt_timeout if per_attempt_timeout is not None else (12.0 if len(endpoints) > 1 else 25.0)
    for idx, url in enumerate(endpoints):
        try:
            return await _fetch_single(url, area, include_enclosing=include_enclosing, per_attempt_timeout=per_timeout)
        except HTTPException as exc:
            if exc.status_code == 413 or (idx == 0 and exc.status_code in (403, 429) and not use_fallbacks):
                raise
            if exc.status_code == 413 or (idx == 0 and exc.status_code == 403):
                raise
            last_exc = exc
            if idx + 1 < len(endpoints) and exc.status_code in (429, 502, 503, 504):
                continue
            raise
        except (TimeoutError, httpx.TimeoutException):
            last_exc = api_error(504, "BUILDING_DATA_TIMEOUT", "建筑数据查询超时，请稍后重试。")
            if idx + 1 < len(endpoints):
                continue
            raise last_exc from None
        except httpx.HTTPError:
            last_exc = api_error(502, "BUILDING_DATA_UNAVAILABLE", "暂时无法连接建筑数据源，请稍后重试。")
            if idx + 1 < len(endpoints):
                continue
            raise last_exc from None
    assert last_exc is not None
    raise last_exc


async def _fetch_osm06_tile(
    client: httpx.AsyncClient, base_url: str, bbox: tuple[float, float, float, float]
) -> list[dict]:
    w, s, e, n = bbox
    resp = await client.get(base_url, params={"bbox": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}"})
    if resp.status_code == 400:
        raise ValueError("OSM06_TILE_TOO_LARGE")
    if resp.status_code == 429:
        raise api_error(429, "BUILDING_DATA_BUSY", "建筑数据源正在限流，请稍后重试。")
    resp.raise_for_status()
    if len(resp.content) > _MAX_BYTES * 2:
        raise api_error(413, "BUILDING_AREA_DENSE", "建筑数据量过大，请缩小查询范围。")
    payload = resp.json()
    elements = payload.get("elements")
    if not isinstance(elements, list):
        raise api_error(502, "BUILDING_DATA_INVALID", "建筑数据源返回了无效数据，请稍后重试。")
    return elements


def _convert_osm06(area: Area, raw_elements: list[dict]) -> bytes:
    elements = osm06_to_overpass_elements(raw_elements)
    if len(elements) > MAX_BUILDINGS:
        raise api_error(413, "BUILDING_AREA_DENSE", "范围内建筑过多，请缩小半径或重新框选。")
    result = building_collection(area, elements)
    return JSONResponse(result).body


async def _fetch_osm06(area: Area, base_url: str, *, timeout: float = 15.0) -> bytes:
    w, s, e, n = area.polygon().bounds
    headers = {"User-Agent": "Agent-RS/1.0 (+https://github.com/lryoooow/Agent-RS)", "Accept": "application/json"}
    async with asyncio.timeout(timeout + 3.0), httpx.AsyncClient(
        timeout=timeout, headers=headers, trust_env=False, follow_redirects=False
    ) as client:
        try:
            raw_elements = await _fetch_osm06_tile(client, base_url, (w, s, e, n))
        except ValueError:
            # Dense 1500-2000m urban areas may exceed OSM 0.6's 50k-node single-request cap: split into 2x2 tiles.
            mx, my = (w + e) / 2, (s + n) / 2
            tiles = [(w, s, mx, my), (mx, s, e, my), (w, my, mx, n), (mx, my, e, n)]
            batches = await asyncio.gather(*(_fetch_osm06_tile(client, base_url, tile) for tile in tiles))
            seen: set[tuple[str, int]] = set()
            raw_elements = []
            for batch in batches:
                for el in batch:
                    ekey = (str(el.get("type", "")), int(el.get("id", 0)))
                    if ekey not in seen:
                        seen.add(ekey)
                        raw_elements.append(el)
    return await asyncio.to_thread(_convert_osm06, area, raw_elements)


async def _load(area: Area, cache_key: CacheKey, allow_partial: bool, *, fast_only: bool = False) -> bytes:
    osm_map_api_url = get_settings().osm_map_api_url.strip()
    if fast_only:
        if osm_map_api_url:
            try:
                body = await _fetch_osm06(area, osm_map_api_url, timeout=15.0)
                _cache[cache_key] = (monotonic(), body)
                _cache.move_to_end(cache_key)
                if len(_cache) > _MAX_CACHE_ENTRIES:
                    _cache.popitem(last=False)
                return body
            except (HTTPException, TimeoutError, httpx.HTTPError, ValueError):
                pass
        return await _fetch(area, include_enclosing=False, use_fallbacks=True)
    try:
        # When allow_partial=True, cap the heavy is_in pivot query to the primary mirror so slow
        # responses drop quickly to OSM 0.6 / fast bbox query instead of taking 60+ seconds.
        if allow_partial and (len(_overpass_endpoints()) > 1 or osm_map_api_url):
            cap = 6.0 if osm_map_api_url else 12.0
            body = await _fetch(area, include_enclosing=True, use_fallbacks=False, per_attempt_timeout=cap)
        else:
            body = await _fetch(area, include_enclosing=True, use_fallbacks=True)
    except HTTPException as exc:
        timed_out = exc.status_code == 504 or (
            exc.status_code == 503 and isinstance(exc.detail, dict) and exc.detail.get("reason") == "timeout"
        )
        transient = timed_out or exc.status_code in (429, 502, 503)
        if allow_partial and osm_map_api_url and transient:
            try:
                body = await _fetch_osm06(area, osm_map_api_url, timeout=15.0)
                _cache[cache_key] = (monotonic(), body)
                _cache.move_to_end(cache_key)
                if len(_cache) > _MAX_CACHE_ENTRIES:
                    _cache.popitem(last=False)
                return body
            except (HTTPException, TimeoutError, httpx.HTTPError, ValueError):
                pass
        if not allow_partial or not timed_out:
            raise
        cached = _cache.get(cache_key)
        if cached and monotonic() - cached[0] < _STALE_SECONDS:
            raise  # Let the caller return the last complete result with its age.
        # A partial result must never satisfy a subsequent full query.
        return await _fetch(area, include_enclosing=False, use_fallbacks=True)
    _cache[cache_key] = (monotonic(), body)
    _cache.move_to_end(cache_key)
    if len(_cache) > _MAX_CACHE_ENTRIES:
        _cache.popitem(last=False)
    return body


@router.post("/buildings", response_class=Response)
async def nearby_buildings(
    area: Annotated[Area, Body(discriminator="mode")],
    allow_partial: bool = False,
    source: Literal["auto", "osm", "overture"] = "auto",
    fast: bool = False,
) -> Response:
    if source == "overture":
        try:
            payload = await fetch_overture_buildings(area)
            return JSONResponse(payload)
        except OvertureUnavailableError as exc:
            raise api_error(503, "OVERTURE_UNAVAILABLE", str(exc)) from None
    cache_key = _cache_key(area)
    cached = _cache.get(cache_key)
    if cached and monotonic() - cached[0] < _FRESH_SECONDS:
        _cache.move_to_end(cache_key)
        return Response(cached[1], media_type="application/json")
    user_id = peek_current_user_id()
    key = (cache_key, allow_partial, fast)
    task = _pending.get(key)
    if task is None:
        if user_id:
            _check_user_rate_limit(user_id)
            if _user_inflight.get(user_id, 0) >= _MAX_USER_INFLIGHT:
                raise api_error(429, "BUILDING_DATA_BUSY", "您有建筑查询正在进行中，请稍候再试。")
        if len(_pending) >= _MAX_GLOBAL_PENDING:
            raise api_error(429, "BUILDING_DATA_BUSY", "当前建筑查询较多，请稍后重试。")
        task = _pending[key] = asyncio.create_task(_load(area, cache_key, allow_partial, fast_only=fast))
        _waiters[key] = 0

        def finished(done: asyncio.Task) -> None:
            _pending.pop(key, None)
            _waiters.pop(key, None)
            if not done.cancelled():
                done.exception()  # All viewers may have closed the map.

        task.add_done_callback(finished)
    _waiters[key] = _waiters.get(key, 0) + 1
    if user_id:
        _user_inflight[user_id] = _user_inflight.get(user_id, 0) + 1
    try:
        return Response(await asyncio.shield(task), media_type="application/json")
    except asyncio.CancelledError:
        remaining = _waiters.get(key, 1) - 1
        if remaining <= 0 and not task.done():
            task.cancel()
        raise
    except HTTPException as exc:
        cached = _cache.get(cache_key)
        age = monotonic() - cached[0] if cached else _STALE_SECONDS
        if cached and age < _STALE_SECONDS and exc.status_code in (429, 502, 503, 504):
            # Only reuse the same public area, and always tell the viewer its age.
            payload = await asyncio.to_thread(json.loads, cached[1])
            return JSONResponse({**payload, "cache_age_minutes": int(age // 60)})
        if (
            source == "auto"
            and get_settings().overture_fallback_enabled
            and exc.status_code in (429, 502, 503, 504)
        ):
            try:
                fallback_payload = await fetch_overture_buildings(area)
                return JSONResponse(fallback_payload)
            except (OvertureUnavailableError, TimeoutError):
                pass
        raise
    finally:
        remaining_waiters = _waiters.get(key, 1) - 1
        if remaining_waiters <= 0:
            _waiters.pop(key, None)
        else:
            _waiters[key] = remaining_waiters
        if user_id:
            remaining_user = _user_inflight.get(user_id, 1) - 1
            if remaining_user <= 0:
                _user_inflight.pop(user_id, None)
            else:
                _user_inflight[user_id] = remaining_user
