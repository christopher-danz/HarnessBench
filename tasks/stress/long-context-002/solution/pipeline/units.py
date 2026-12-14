"""Unit conversion used by the report stage."""

FACTORS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0}


def to_meters(value, unit):
    """Convert value in the given unit to meters. Unit names are case-insensitive."""
    return value * FACTORS[unit.lower()]
