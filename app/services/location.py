from math import isfinite
from typing import Optional, Tuple


def valid_coordinates(latitude: Optional[float], longitude: Optional[float]) -> bool:
    if latitude is None or longitude is None:
        return False
    return (
        isfinite(latitude)
        and isfinite(longitude)
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    )


def approximate_coordinates(latitude: float, longitude: float) -> Tuple[float, float]:
    """Return a stable neighbourhood-scale point, never the stored exact point."""
    approximate_latitude = round(latitude, 2)
    approximate_longitude = round(longitude, 2)
    # When stored coordinates are already rounded, shift that component so the
    # public payload still cannot equal either exact coordinate component.
    if approximate_latitude == latitude:
        approximate_latitude += 0.005
    if approximate_longitude == longitude:
        approximate_longitude += 0.005
    return approximate_latitude, approximate_longitude


def is_known_fallback(latitude: Optional[float], longitude: Optional[float], city_center: dict) -> bool:
    """Detect the old app's configured center and its hard-coded Portland fallback."""
    if not valid_coordinates(latitude, longitude):
        return True
    candidates = [(45.5152, -122.6784), (0.0, 0.0)]
    try:
        candidates.append((float(city_center["lat"]), float(city_center["lng"])))
    except (KeyError, TypeError, ValueError):
        pass
    return any(
        abs(latitude - fallback_lat) < 0.000001
        and abs(longitude - fallback_lng) < 0.000001
        for fallback_lat, fallback_lng in candidates
    )
