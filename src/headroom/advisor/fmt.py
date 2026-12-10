"""The one place numbers become text, so a template can only quote a number it was given."""

from __future__ import annotations


def num(n: int | float) -> str:
    """A whole number with thousands separators: 1,234,567."""
    return f"{round(n):,}"


def approx(n: int | float) -> str:
    """Two significant figures with "about" when rounding changed the value; small values exact."""
    n = round(n)
    if abs(n) < 1000:
        return num(n)
    digits = len(str(abs(n)))
    rounded = round(n, -(digits - 2))
    return num(rounded) if rounded == n else f"about {num(rounded)}"
