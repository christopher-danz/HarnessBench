"""Builds the distance report from raw measurements."""
from pipeline.units import to_meters


def total_distance(measurements):
    """Sum of measurements [(value, unit), ...] in meters, rounded to 3 decimals."""
    return round(sum(to_meters(v, u) for v, u in measurements), 3)
