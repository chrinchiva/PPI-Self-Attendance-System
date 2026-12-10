from app.services.geo import haversine_m, check_geofence
from app.models import Campus


def test_zero_distance():
    assert haversine_m(11.5, 104.9, 11.5, 104.9) == 0


def test_known_distance_about_111m_per_0001_lat():
    d = haversine_m(11.0, 104.0, 11.001, 104.0)
    assert 110 < d < 112


def test_inside_and_outside():
    c = [Campus(id=1, name="A", lat=11.5564, lng=104.9282, radius_m=150, active=True)]
    assert check_geofence(11.5565, 104.9282, c).inside
    r = check_geofence(11.5600, 104.9282, c)  # ~400 m
    assert not r.inside and r.distance_m > 300


def test_multi_campus_picks_nearest_and_ignores_inactive():
    c = [Campus(id=1, name="A", lat=11.0, lng=104.0, radius_m=100, active=False),
         Campus(id=2, name="B", lat=11.5, lng=104.9, radius_m=100, active=True)]
    r = check_geofence(11.0, 104.0, c)
    assert not r.inside and r.campus_id == 2
