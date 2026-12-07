"""Bounded WGS84 building footprints and height provenance from OSM."""
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.errors import GEOSException
from shapely.geometry import LineString, MultiPolygon, Polygon, box, mapping
from shapely.ops import linemerge
from shapely.prepared import prep

EARTH_RADIUS_M = 6_371_008.8
MAX_BUILDINGS = 4000
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180)]
Latitude = Annotated[float, Field(strict=True, ge=-85, le=85)]


class RadiusArea(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["radius"]
    center: tuple[Longitude, Latitude]
    radius_m: int = Field(default=1000, strict=True, ge=100, le=2000)

    def polygon(self) -> Polygon:
        lon, lat = map(math.radians, self.center)
        dist = self.radius_m / EARTH_RADIUS_M
        points = []
        for i in range(96):
            angle = 2 * math.pi * i / 96
            y = math.asin(math.sin(lat) * math.cos(dist) + math.cos(lat) * math.sin(dist) * math.cos(angle))
            x = lon + math.atan2(math.sin(angle) * math.sin(dist) * math.cos(lat),
                                 math.cos(dist) - math.sin(lat) * math.sin(y))
            points.append((math.degrees(x), math.degrees(y)))
        return Polygon(points)

    @model_validator(mode="after")
    def check_extent(self):
        w, s, e, n = self.polygon().bounds
        if w < -180 or e > 180 or s < -85 or n > 85:
            raise ValueError("请将范围移至日期变更线一侧、南北纬 85° 之间。")
        return self


class BoxArea(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["bbox"]
    bbox: tuple[Longitude, Latitude, Longitude, Latitude]

    @model_validator(mode="after")
    def check_extent(self):
        w, s, e, n = self.bbox
        if w >= e or s >= n:
            raise ValueError("请选择有面积且不跨日期变更线的地理选区。")
        width = math.radians(e - w) * math.cos(math.radians(min(abs(s), abs(n)) if s*n > 0 else 0))
        if max(width, math.radians(n - s)) * EARTH_RADIUS_M > 4000:
            raise ValueError("选区每条边最多 4 公里，请缩小后重新框选。")
        return self

    def polygon(self) -> Polygon:
        return box(*self.bbox)


def overpass_query(area: RadiusArea | BoxArea, *, include_enclosing: bool = True) -> str:
    w, s, e, n = area.polygon().bounds
    lon, lat = area.center if isinstance(area, RadiusArea) else ((w + e) / 2, (s + n) / 2)
    # The indexed bbox tests way segments, including those of relation members.
    # Final intersection uses the actual AOI. The pivot handles full containment.
    spatial = f"({s:.7f},{w:.7f},{n:.7f},{e:.7f})"
    building = '["building"]["building"!="no"]'
    indexed = f'way{building}{spatial};rel["type"="multipolygon"]{building}{spatial};'
    if not include_enclosing:
        return f"[out:json][timeout:20];({indexed});out geom {MAX_BUILDINGS + 1};"
    return (f"[out:json][timeout:20];is_in({lat:.7f},{lon:.7f})->.enclosing;"
            f"nwr(pivot.enclosing)->.parents;"
            f'({indexed}'
            f'way.parents{building};rel.parents["type"="multipolygon"]{building};);'
            f"out geom {MAX_BUILDINGS + 1};")


def _points(raw: list) -> list[tuple[float, float]]:
    points = [(p["lon"], p["lat"]) for p in raw]
    if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in points):
        raise ValueError("Invalid OSM coordinate")
    return points


def _rings(lines: list) -> list[Polygon]:
    if not lines:
        return []
    merged = linemerge(lines)
    parts = [merged] if isinstance(merged, LineString) else list(merged.geoms)
    if not all(line.is_ring for line in parts):
        raise ValueError("Incomplete OSM ring")
    return [Polygon(line.coords) for line in parts]


def _footprint(element: dict):
    if element["type"] == "way":
        points = _points(element["geometry"])
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError("Open building way")
        return Polygon(points)
    segments: dict[str, list] = {"outer": [], "inner": []}
    for member in element["members"]:
        role = member.get("role") or "outer"
        if member["type"] == "way" and role in segments:
            segments[role].append(_points(member["geometry"]))
    shells = _rings(segments["outer"])
    holes: list[list] = [[] for _ in shells]
    for ring in _rings(segments["inner"]):
        parents = [i for i, shell in enumerate(shells) if shell.covers(ring)]
        if not parents:
            raise ValueError("Unassigned courtyard")
        holes[min(parents, key=lambda i: shells[i].area)].append(ring.exterior.coords)
    polygons = [Polygon(shell.exterior.coords, holes[i]) for i, shell in enumerate(shells)]
    return MultiPolygon(polygons)


def height_properties(tags: dict) -> dict:
    raw = str(tags.get("height", "")).strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|ft|')?", raw, re.I)
    if match:
        unit = (match[2] or "m").lower()
        metres = float(match[1]) * (1 if unit == "m" else 0.3048)
        if 0 < metres <= 2000:
            return {"kind": "tagged", "height_m": round(metres, 2), "height_tag": raw}
    levels = str(tags.get("building:levels", "")).strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d+)?", levels) and 0 < float(levels) <= 300:
        return {"kind": "estimated", "height_m": round(float(levels) * 3, 2), "levels": float(levels)}
    return {"kind": "footprint", "height_m": None}


def building_collection(area: RadiusArea | BoxArea, elements: list) -> dict:
    boundary = area.polygon()
    search = prep(boundary)
    features = []
    outer_ways: set[int] = set()
    skipped = 0
    counts = {"tagged": 0, "estimated": 0, "footprint": 0}
    # Relations own their outer ways. Only suppress duplicates after successfully
    # assembling the relation, so a broken relation cannot hide a valid building.
    for element in sorted(elements, key=lambda item: item.get("type") != "relation"):
        try:
            kind, osm_id, tags = element["type"], element["id"], element["tags"]
            if kind not in {"relation", "way"} or not isinstance(osm_id, int) or not isinstance(tags, dict):
                raise ValueError("Invalid OSM building")
            if kind == "way" and osm_id in outer_ways:
                continue
            footprint = _footprint(element)
            if footprint.is_empty or not footprint.is_valid:
                raise ValueError("Invalid building footprint")
            if not search.intersects(footprint):
                continue
            if kind == "relation":
                outer_ways.update(m["ref"] for m in element["members"]
                                  if m["type"] == "way" and m.get("role") in ("outer", "", None))
            props = height_properties(tags)
            props.update(osm_id=f"{kind}/{osm_id}", name=tags.get("name:zh") or tags.get("name") or "")
            counts[props["kind"]] += 1
            features.append({"type": "Feature", "geometry": mapping(footprint), "properties": props})
        except (KeyError, TypeError, ValueError, GEOSException):
            skipped += 1
    return {"buildings": {"type": "FeatureCollection", "features": features}, "boundary": mapping(boundary),
            "counts": counts, "skipped": skipped, "attribution": "© OpenStreetMap contributors",
            "license": "https://opendatacommons.org/licenses/odbl/1-0/"}


def osm06_to_overpass_elements(raw_elements: list[dict]) -> list[dict]:
    """Convert OSM 0.6 /map.json elements (nodes/ways/relations) into Overpass out-geom building items."""
    nodes: dict[int, dict[str, float]] = {}
    ways: dict[int, dict] = {}
    for el in raw_elements:
        kind = el.get("type")
        if kind == "node" and "lon" in el and "lat" in el:
            nodes[el["id"]] = {"lon": el["lon"], "lat": el["lat"]}
        elif kind == "way":
            ways[el["id"]] = el

    converted: list[dict] = []
    for el in raw_elements:
        kind = el.get("type")
        tags = el.get("tags") or {}
        if not tags.get("building") or tags.get("building") == "no":
            continue
        if kind == "way":
            geom = [nodes[nid] for nid in el.get("nodes", ()) if nid in nodes]
            if len(geom) >= 4:
                converted.append({"type": "way", "id": el["id"], "tags": tags, "geometry": geom})
        elif kind == "relation" and tags.get("type") == "multipolygon":
            members = []
            for m in el.get("members", ()):
                if m.get("type") == "way" and m.get("ref") in ways:
                    w_el = ways[m["ref"]]
                    geom = [nodes[nid] for nid in w_el.get("nodes", ()) if nid in nodes]
                    if geom:
                        members.append({
                            "type": "way",
                            "ref": m["ref"],
                            "role": m.get("role") or "outer",
                            "geometry": geom,
                        })
            if members:
                converted.append({"type": "relation", "id": el["id"], "tags": tags, "members": members})
    return converted


async def fetch_osm_buildings(area: RadiusArea | BoxArea, *, timeout: float = 15.0) -> dict:
    """Service-layer OSM building fetcher (prefers OSM 0.6 Map API when configured, falls back to Overpass)."""
    import asyncio
    import httpx
    from app.core.settings import get_settings

    settings = get_settings()
    headers = {"User-Agent": "Agent-RS/1.0 (+https://github.com/lryoooow/Agent-RS)", "Accept": "application/json"}
    osm_map_url = settings.osm_map_api_url.strip()
    if osm_map_url:
        w, s, e, n = area.polygon().bounds
        try:
            async with asyncio.timeout(timeout + 3.0), httpx.AsyncClient(
                timeout=timeout, headers=headers, trust_env=False, follow_redirects=False
            ) as client:
                resp = await client.get(osm_map_url, params={"bbox": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}"})
                resp.raise_for_status()
                raw_elements = resp.json().get("elements") or []
            elements = await asyncio.to_thread(osm06_to_overpass_elements, raw_elements)
            return await asyncio.to_thread(building_collection, area, elements)
        except Exception:
            pass

    query = overpass_query(area, include_enclosing=False)
    async with asyncio.timeout(timeout + 2.0), httpx.AsyncClient(
        timeout=timeout, headers=headers, trust_env=False, follow_redirects=False
    ) as client:
        resp = await client.post(settings.overpass_url.strip(), data={"data": query})
        resp.raise_for_status()
        elements = resp.json().get("elements") or []
    return await asyncio.to_thread(building_collection, area, elements)
