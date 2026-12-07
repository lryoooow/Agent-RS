from __future__ import annotations

import csv
from datetime import date
import io
import logging
from pathlib import Path
import re
import time
from typing import Any

import httpx

from app.agent.geocode import forward_geocode
from app.agent.tools.active_fires.schema import ActiveFiresArguments
from app.agent.tools.common import execution_metadata
from app.agent.types import ToolRunResult
from app.core.paths import scenes_root
from app.core.settings import get_settings

logger = logging.getLogger(__name__)
_MAX_API_CSV_BYTES = 5 * 1024 * 1024
_MAX_PUBLIC_CSV_BYTES = 45 * 1024 * 1024
_CACHE_TTL_SECONDS = 900  # 15 分钟本地缓存，避免重复拉取大 CSV
_MAX_MAP_HOTSPOTS = 200

_SURROUNDING_SUFFIX_RE = re.compile(r"(?:及周边|及附近|市周边|城周边|周边|附近|一带|周围|地区)$")

# NASA FIRMS 官方免密钥公开近实时 CSV 区域覆盖表（实测边界 + 留安全余量）
_PUBLIC_REGIONS: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    ("Russia_Asia", (26.5, 9.5, 143.0, 71.0)),
    ("SouthEast_Asia", (88.5, -11.5, 161.0, 30.5)),
    ("Europe", (-21.0, 34.5, 34.5, 68.5)),
    ("USA_contiguous_and_Hawaii", (-155.0, 17.8, -65.0, 49.8)),
    ("Australia_NewZealand", (112.0, -47.0, 179.0, -10.0)),
    ("South_America", (-82.0, -56.0, -34.0, 13.0)),
    ("Northern_and_Central_Africa", (-18.0, 0.0, 52.0, 37.5)),
    ("Southern_Africa", (11.0, -35.0, 51.0, 0.0)),
    ("Canada", (-141.0, 41.7, -52.0, 83.0)),
)

# sensor 参数 → (NASA 公开目录, 文件前缀, 规范传感器名)
_PUBLIC_SENSOR_FEEDS: dict[str, tuple[str, str, str]] = {
    "VIIRS_NOAA20_NRT": ("noaa-20-viirs-c2", "J1_VIIRS_C2", "VIIRS_NOAA20_NRT"),
    "VIIRS_NOAA21_NRT": ("noaa-21-viirs-c2", "J2_VIIRS_C2", "VIIRS_NOAA21_NRT"),
    "VIIRS_SNPP_NRT": ("suomi-npp-viirs-c2", "SUOMI_VIIRS_C2", "VIIRS_SNPP_NRT"),
    "MODIS_NRT": ("modis-c6.1", "MODIS_C6_1", "MODIS_NRT"),
}


def _is_high_confidence(raw: str | None) -> bool:
    val = (raw or "").strip().lower()
    if val in ("h", "high"):
        return True
    try:
        return float(val) >= 80.0
    except ValueError:
        return False


def _parse_iso_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _select_public_region(bbox: tuple[float, float, float, float]) -> str:
    w, s, e, n = bbox
    for region, (rw, rs, re_, rn) in _PUBLIC_REGIONS:
        if w >= rw and e <= re_ and s >= rs and n <= rn:
            return region
    return "Global"


def _select_public_window(days: int) -> str:
    if days <= 1:
        return "24h"
    if days == 2:
        return "48h"
    return "7d"


def _normalize_place_query(place: str) -> tuple[str, bool]:
    raw = place.strip()
    cleaned = _SURROUNDING_SUFFIX_RE.sub("", raw).strip()
    if cleaned and cleaned != raw:
        return cleaned, True
    return raw, False


def parse_firms_csv(
    csv_text: str,
    *,
    min_frp_mw: float = 0.0,
    bbox: tuple[float, float, float, float] | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text))
    matched: list[tuple[date | None, dict[str, Any]]] = []
    feed_max_date: date | None = None
    bw = bs = be = bn = 0.0
    if bbox is not None:
        bw, bs, be, bn = bbox

    for row in reader:
        acq_date_str = (row.get("acq_date") or "").strip()
        row_date = _parse_iso_date(acq_date_str) if acq_date_str else None
        if row_date is not None and (feed_max_date is None or row_date > feed_max_date):
            feed_max_date = row_date

        try:
            lat = float(row.get("latitude") or "")
            lon = float(row.get("longitude") or "")
        except ValueError:
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        if bbox is not None and not (bw <= lon <= be and bs <= lat <= bn):
            continue
        try:
            frp = float(row.get("frp") or 0.0)
        except ValueError:
            frp = 0.0
        if frp < min_frp_mw:
            continue

        conf = (row.get("confidence") or "").strip()
        acq_time = (row.get("acq_time") or "").strip().zfill(4)
        ts = f"{acq_date_str} {acq_time[:2]}:{acq_time[2:]}Z" if acq_date_str else ""
        matched.append((
            row_date,
            {
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "frp_mw": round(frp, 2),
                "confidence": conf,
                "acq_utc": ts,
                "daynight": (row.get("daynight") or "").strip(),
            },
        ))

    # 当公开 CSV 固定为 7d 而用户只要 3~6 天时，按源数据自身最新观测日截断（不受本机时钟偏差影响）
    hotspots: list[dict[str, Any]] = []
    high_conf = 0
    frp_values: list[float] = []
    latest_ts = ""
    for row_date, item in matched:
        if days is not None and feed_max_date is not None and row_date is not None:
            if (feed_max_date - row_date).days >= days:
                continue
        if _is_high_confidence(item["confidence"]):
            high_conf += 1
        if item["acq_utc"] > latest_ts:
            latest_ts = item["acq_utc"]
        frp_values.append(item["frp_mw"])
        hotspots.append(item)

    hotspots.sort(key=lambda item: item["frp_mw"], reverse=True)
    cluster_bbox: list[float] | None = None
    if hotspots:
        lons = [h["lon"] for h in hotspots]
        lats = [h["lat"] for h in hotspots]
        cluster_bbox = [min(lons), min(lats), max(lons), max(lats)]

    return {
        "total_hotspots": len(hotspots),
        "high_confidence_count": high_conf,
        "max_frp_mw": round(max(frp_values), 2) if frp_values else 0.0,
        "mean_frp_mw": round(sum(frp_values) / len(frp_values), 2) if frp_values else 0.0,
        "latest_detection_utc": latest_ts,
        "cluster_bbox": cluster_bbox,
        "top_hotspots": hotspots[:10],
        "hotspots": hotspots[:_MAX_MAP_HOTSPOTS],
    }


def active_fires_available() -> bool:
    """NASA FIRMS 官方提供免密钥公开近实时 CSV 流，本工具开箱即用。"""
    return True


def _cache_dir() -> Path:
    return scenes_root() / "_firms_cache"


def _read_fresh_cache(cache_path: Path) -> str | None:
    if _CACHE_TTL_SECONDS <= 0:
        return None
    try:
        st = cache_path.stat()
        if st.st_size > 0 and (time.time() - st.st_mtime) < _CACHE_TTL_SECONDS:
            return cache_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return None


def _write_cache(cache_path: Path, text: str) -> None:
    if _CACHE_TTL_SECONDS <= 0 or not text:
        return
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(cache_path)
    except OSError:
        logger.debug("Ignoring FIRMS cache write failure for %s", cache_path)


async def _download_csv(url: str, *, max_bytes: int, timeout: float = 30.0) -> tuple[int, str]:
    async with httpx.AsyncClient(timeout=timeout, trust_env=True, follow_redirects=True) as client:
        async with client.stream("GET", url) as response:
            if response.status_code != 200:
                return response.status_code, ""
            raw = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(raw) + len(chunk) > max_bytes:
                    break
                raw.extend(chunk)
    return 200, raw.decode("utf-8", errors="replace")


async def _fetch_public_firms_csv(
    base: str,
    sensor: str,
    bbox: tuple[float, float, float, float],
    days: int,
) -> tuple[str, str, str]:
    """拉取 NASA FIRMS 官方免密钥公开近实时 CSV，返回 (csv_text, effective_sensor, data_source_label)。"""
    window = _select_public_window(days)
    region = _select_public_region(bbox)
    primary = _PUBLIC_SENSOR_FEEDS.get(sensor, _PUBLIC_SENSOR_FEEDS["VIIRS_NOAA20_NRT"])

    # 优先区域文件 + 首选传感器；若 SNPP 公开流为空或区域拉取失败，自动回退 NOAA-20 / Global
    attempts: list[tuple[str, str, str, str]] = [(primary[0], primary[1], primary[2], region)]
    if primary[2] == "VIIRS_SNPP_NRT":
        n20 = _PUBLIC_SENSOR_FEEDS["VIIRS_NOAA20_NRT"]
        attempts.append((n20[0], n20[1], n20[2], region))
    if region != "Global":
        attempts.append((primary[0], primary[1], primary[2], "Global"))
        if primary[2] == "VIIRS_SNPP_NRT":
            n20 = _PUBLIC_SENSOR_FEEDS["VIIRS_NOAA20_NRT"]
            attempts.append((n20[0], n20[1], n20[2], "Global"))

    last_exc: Exception | None = None
    for folder, prefix, eff_sensor, reg in attempts:
        filename = f"{prefix}_{reg}_{window}.csv"
        cache_path = _cache_dir() / filename
        cached = _read_fresh_cache(cache_path)
        if cached and "\n" in cached:
            source_label = f"NASA FIRMS 官方公开近实时火点数据（{prefix} · {reg} · {window}，免密钥）"
            return cached, eff_sensor, source_label

        url = f"{base}/data/active_fire/{folder}/csv/{filename}"
        try:
            status, text = await _download_csv(url, max_bytes=_MAX_PUBLIC_CSV_BYTES, timeout=30.0)
        except (httpx.TimeoutException, TimeoutError, httpx.HTTPError) as exc:
            last_exc = exc
            logger.warning("NASA FIRMS public feed failed for %s: %s", filename, type(exc).__name__)
            continue

        if status == 200 and text.strip() and "latitude" in text[:256].lower():
            _write_cache(cache_path, text)
            source_label = f"NASA FIRMS 官方公开近实时火点数据（{prefix} · {reg} · {window}，免密钥）"
            return text, eff_sensor, source_label

    if last_exc is not None:
        raise last_exc
    raise httpx.HTTPError("NASA FIRMS public feed returned empty response")


async def _resolve_place_bbox(place: str) -> tuple[tuple[float, float, float, float], str] | None:
    cleaned, is_surrounding = _normalize_place_query(place)
    geo = await forward_geocode(cleaned)
    if geo is None and cleaned != place.strip():
        geo = await forward_geocode(place.strip())
    if geo is None:
        return None

    center = geo.get("center") if isinstance(geo, dict) else (getattr(geo, "lon", 0.0), getattr(geo, "lat", 0.0))
    lon, lat = float(center[0]), float(center[1])

    raw_bbox = geo.get("bbox") if isinstance(geo, dict) else getattr(geo, "bbox", None)
    parsed_bbox: tuple[float, float, float, float] | None = None
    if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 2 and all(isinstance(p, (list, tuple)) and len(p) == 2 for p in raw_bbox):
        parsed_bbox = (float(raw_bbox[0][0]), float(raw_bbox[0][1]), float(raw_bbox[1][0]), float(raw_bbox[1][1]))
    elif isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
        parsed_bbox = tuple(float(v) for v in raw_bbox)  # type: ignore[assignment]

    if parsed_bbox is not None:
        w, s, e, n = parsed_bbox
        span_lon = e - w
        span_lat = n - s
        if span_lon > 10.0 or span_lat > 10.0:
            cx, cy = (w + e) / 2.0, (s + n) / 2.0
            bbox = (max(-180.0, cx - 2.0), max(-90.0, cy - 2.0), min(180.0, cx + 2.0), min(90.0, cy + 2.0))
        elif span_lon < 0.4 or span_lat < 0.4:
            # 防止“北京周边”等词落到极小 POI/地块导致火点检索框只有几百米
            pad_lon = 1.2 if is_surrounding else 0.8
            pad_lat = 1.1 if is_surrounding else 0.8
            bbox = (
                max(-180.0, lon - pad_lon),
                max(-90.0, lat - pad_lat),
                min(180.0, lon + pad_lon),
                min(90.0, lat + pad_lat),
            )
        elif is_surrounding:
            bbox = (
                max(-180.0, w - 0.3),
                max(-90.0, s - 0.3),
                min(180.0, e + 0.3),
                min(90.0, n + 0.3),
            )
        else:
            bbox = (w, s, e, n)
    else:
        pad_lon = 1.2 if is_surrounding else 0.8
        pad_lat = 1.1 if is_surrounding else 0.8
        bbox = (
            max(-180.0, lon - pad_lon),
            max(-90.0, lat - pad_lat),
            min(180.0, lon + pad_lon),
            min(90.0, lat + pad_lat),
        )

    display_name = (
        (geo.get("display_name") or geo.get("label"))
        if isinstance(geo, dict)
        else getattr(geo, "display_name", None)
    )
    if is_surrounding:
        label = place.strip()
    else:
        label = str(display_name or cleaned or place)
    return bbox, label


async def run_active_fires(args: ActiveFiresArguments) -> ToolRunResult:
    settings = get_settings()
    map_key = settings.nasa_firms_map_key.strip()

    bbox = args.bbox
    label = args.place or "指定范围"
    if bbox is None and args.place:
        resolved = await _resolve_place_bbox(args.place)
        if resolved is None:
            return ToolRunResult(
                tool_context=f"无法解析地名“{args.place}”，请提供更明确的地名或经纬度 bbox。",
                error="geocode_failed",
                metadata=execution_metadata("failed", error_code="geocode_failed"),
            )
        bbox, label = resolved

    assert bbox is not None
    w, s, e, n = bbox
    base = settings.nasa_firms_base_url.rstrip("/")

    csv_text = ""
    effective_sensor = args.sensor
    data_source = ""
    used_public_feed = False
    used_key_fallback = False

    if map_key:
        url = f"{base}/api/area/csv/{map_key}/{args.sensor}/{w:.4f},{s:.4f},{e:.4f},{n:.4f}/{args.days}"
        try:
            status, body = await _download_csv(url, max_bytes=_MAX_API_CSV_BYTES, timeout=20.0)
            if status == 200 and body.strip() and "invalid" not in body[:128].lower():
                csv_text = body
                data_source = f"NASA FIRMS Area API（{args.sensor}）"
            elif status in (401, 403):
                logger.warning("NASA FIRMS API key rejected (status=%s); falling back to public CSV feed.", status)
                used_key_fallback = True
            else:
                logger.warning("NASA FIRMS Area API returned status=%s; falling back to public CSV feed.", status)
                used_key_fallback = True
        except (httpx.TimeoutException, TimeoutError, httpx.HTTPError) as exc:
            logger.warning("NASA FIRMS Area API failed (%s); falling back to public CSV feed.", type(exc).__name__)
            used_key_fallback = True

    if not csv_text:
        try:
            csv_text, effective_sensor, data_source = await _fetch_public_firms_csv(base, args.sensor, bbox, args.days)
            used_public_feed = True
        except (httpx.TimeoutException, TimeoutError):
            return ToolRunResult(
                tool_context="NASA FIRMS 查询超时，请稍后重试或缩小检索范围。",
                error="upstream_timeout",
                metadata=execution_metadata("failed", error_code="upstream_timeout"),
            )
        except httpx.HTTPError:
            logger.warning("NASA FIRMS public feed HTTP error for sensor=%s", args.sensor)
            return ToolRunResult(
                tool_context="暂时无法连接 NASA FIRMS 火点服务，请检查网络后重试。",
                error="upstream_unavailable",
                metadata=execution_metadata("failed", error_code="upstream_unavailable"),
            )

    summary = parse_firms_csv(
        csv_text,
        min_frp_mw=args.min_frp_mw,
        bbox=bbox if used_public_feed else None,
        days=min(args.days, 7) if used_public_feed else None,
    )
    target_box = summary["cluster_bbox"] or [w, s, e, n]
    cx = (target_box[0] + target_box[2]) / 2.0
    cy = (target_box[1] + target_box[3]) / 2.0
    map_target: dict[str, Any] = {
        "center": [round(cx, 5), round(cy, 5)],
        "bbox": [[round(target_box[0], 5), round(target_box[1], 5)], [round(target_box[2], 5), round(target_box[3], 5)]],
        "label": f"{label} 火点监测区",
    }

    notes: list[str] = []
    if used_key_fallback:
        notes.append("NASA_FIRMS_MAP_KEY 暂不可用，已自动切换至 NASA FIRMS 官方免密钥公开近实时火点数据")
    if used_public_feed and args.days > 7:
        notes.append("公开免密钥近实时流覆盖近 7 天窗口；如需 8–10 天回溯可在后端配置 NASA_FIRMS_MAP_KEY")
    if effective_sensor != args.sensor:
        notes.append(f"原选传感器 {args.sensor} 公开流暂无数据，已自动切换为 {effective_sensor}")

    geospatial_result = {
        "type": "active_fires",
        "sensor": effective_sensor,
        "days": min(args.days, 7) if used_public_feed else args.days,
        "place_label": label,
        "data_source": data_source,
        "query_bbox": [round(w, 4), round(s, 4), round(e, 4), round(n, 4)],
        "map_target": map_target,
        **summary,
    }
    if summary["total_hotspots"] == 0:
        context = (
            f"{data_source}在 {label}（范围 [{w:.2f}, {s:.2f}, {e:.2f}, {n:.2f}]）"
            f"近 {geospatial_result['days']} 天内未监测到满足条件的活跃火点/热异常。"
        )
    else:
        top_lines = "\n".join(
            f"  - ({h['lon']}, {h['lat']}) FRP={h['frp_mw']} MW, 置信度={h['confidence'] or '-'}, 时间={h['acq_utc']}"
            for h in summary["top_hotspots"][:8]
        )
        context = (
            f"{data_source}在 {label}（范围 [{w:.2f}, {s:.2f}, {e:.2f}, {n:.2f}]）"
            f"近 {geospatial_result['days']} 天监测到活跃热异常（含野火、工业热源或农林焚烧）：\n"
            f"- 火点总数：{summary['total_hotspots']} 个（高置信度：{summary['high_confidence_count']} 个）\n"
            f"- 最高辐射功率：{summary['max_frp_mw']} MW（均值：{summary['mean_frp_mw']} MW）\n"
            f"- 最新探测时间：{summary['latest_detection_utc'] or '未知'}\n"
            f"- 重点火点（按 FRP 排序前 {min(8, len(summary['top_hotspots']))}）：\n{top_lines}\n"
            "提示：如需评估火点周边受影响建筑与设施，可直接将上述重点火点坐标列表传给 "
            "spatial_overlay_assets(hotspots=[...], buffer_radius_m=500)，无需上传卫星影像。"
        )
    if notes:
        context += "\n说明：" + "；".join(notes) + "。"

    return ToolRunResult(
        tool_context=context,
        geospatial_result=geospatial_result,
        metadata={**execution_metadata("remote_api"), "map_target": map_target},
    )
