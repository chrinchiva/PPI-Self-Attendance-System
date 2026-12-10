"""Geofence helpers (Haversine)."""
from dataclasses import dataclass
from math import radians, sin, cos, asin, sqrt

EARTH_R = 6371000.0


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    dphi, dl = p2 - p1, radians(lng2 - lng1)
    a = sin(dphi / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * EARTH_R * asin(sqrt(a))


@dataclass
class GeoResult:
    inside: bool
    distance_m: float
    campus_id: int | None
    campus_name: str | None
    radius_m: float | None


def check_geofence(lat: float, lng: float, campuses) -> GeoResult:
    """Return nearest active campus and whether the point is within its radius."""
    best = None
    for c in campuses:
        if not getattr(c, "active", True):
            continue
        d = haversine_m(lat, lng, c.lat, c.lng)
        if best is None or d < best[0]:
            best = (d, c)
    if best is None:
        return GeoResult(False, float("inf"), None, None, None)
    d, c = best
    return GeoResult(d <= c.radius_m, round(d, 1), c.id, c.name, c.radius_m)
