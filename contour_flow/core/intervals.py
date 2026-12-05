# SPDX-License-Identifier: GPL-2.0-or-later
"""Contour interval calculation.

Pure Python, no ``qgis`` import, so it can be unit-tested anywhere.

Contour levels are the multiples of the interval (offset 0), matching what
``gdal_contour -i <interval>`` produces: with an interval of 2.5 the levels
are ..., 97.5, 100, 102.5, ...
"""

import math

#: Mantissas used for "nice" automatic intervals (x 10^n).
NICE_MANTISSAS = (1, 2, 2.5, 5)

#: Upper limit on contour levels, to stop accidental huge outputs.
MAX_CONTOUR_LEVELS = 1000

#: Interval modes.
INTERVAL_AUTO = "auto"
INTERVAL_FIXED = "fixed"

_EPS = 1e-9


def level_count(vmin, vmax, interval):
    """Number of contour levels (multiples of ``interval``) within [vmin, vmax]."""
    if not interval > 0:
        raise ValueError("Interval must be positive.")
    first = math.ceil(vmin / interval - _EPS)
    last = math.floor(vmax / interval + _EPS)
    return max(0, last - first + 1)


def nice_interval(vmin, vmax, target_count):
    """Pick a 1/2/2.5/5 x 10^n interval giving about ``target_count`` levels.

    Ties are resolved in favour of the larger interval (fewer lines).
    """
    if target_count < 1:
        raise ValueError("Target contour count must be at least 1.")
    span = vmax - vmin
    if not (math.isfinite(span) and span > 0):
        raise ValueError("Value range must be finite and greater than zero.")
    exponent = math.floor(math.log10(span / target_count))
    candidates = [
        float(f"{mantissa}e{power}")
        for power in range(exponent - 1, exponent + 2)
        for mantissa in NICE_MANTISSAS
    ]
    return min(
        candidates,
        key=lambda step: (abs(level_count(vmin, vmax, step) - target_count), -step),
    )


#: Automatic major frequency per interval mantissa, so majors land on 1, 10, 100... multiples:
#: 1 -> every 5 (5), 2 -> every 5 (10), 2.5 -> every 4 (10), 5 -> every 2 (10).
AUTO_MAJOR_EVERY = {1.0: 5, 2.0: 5, 2.5: 4, 5.0: 2}


def auto_major_every(interval):
    """Major-contour frequency that puts major contours on round numbers."""
    if not interval > 0:
        raise ValueError("Interval must be positive.")
    mantissa = interval / 10 ** math.floor(math.log10(interval) + 1e-12)
    for key, every in AUTO_MAJOR_EVERY.items():
        if abs(mantissa - key) < 1e-9:
            return every
    return 5


def is_major_level(value, interval, major_every):
    """True if ``value`` is every ``major_every``-th multiple of ``interval``.

    Example: interval 0.25, major every 4 -> 100.0, 101.0, ... are major.
    """
    if not interval > 0 or major_every < 1:
        raise ValueError("Interval must be positive and major_every at least 1.")
    return round(value / interval) % major_every == 0


#: Smallest interval GDAL contouring handles reliably. Measured on QGIS
#: 3.44.15 / GDAL 3.13: 2e-6 and above are correct, 1.5e-6 gives wrong
#: counts and 5e-7 gives no lines at all. A margin of 5 is kept.
MIN_INTERVAL = 1e-5
#: Interpolated surfaces are Float32 (QGIS's interpolation output). An interval
#: must span at least this many Float32 steps of the largest value.
FLOAT32_STEPS = 8
FLOAT32_EPSILON = 2.0 ** -23


def precision_problem(vmin, vmax, interval, float32=True):
    """Return why ``interval`` is below what the processing resolves, or ``None``."""
    largest = max(abs(vmin), abs(vmax))
    floor = MIN_INTERVAL
    if float32 and largest > 0:
        floor = max(floor, FLOAT32_STEPS * FLOAT32_EPSILON * 2.0 ** math.floor(math.log2(largest)))
    if interval >= floor:
        return None
    reason = (f"values up to {largest:.6g} are stored as 32-bit floats" if floor > MIN_INTERVAL
              else "GDAL contouring is unreliable below that")
    return (
        f"The contour interval {interval:.3g} is below what the processing resolves reliably "
        f"(at least {floor:.3g}; {reason}). Use a larger interval, or rescale the values (for example other units)."
    )


def interval_problem(vmin, vmax, interval):
    """Return why ``interval`` is unusable for the value range, or ``None``."""
    if not (math.isfinite(interval) and interval > 0):
        return "The contour interval must be a positive number."
    count = level_count(vmin, vmax, interval)
    if count == 0:
        return (
            f"An interval of {interval:g} gives no contour levels between "
            f"{vmin:g} and {vmax:g}. Use a smaller interval."
        )
    if count > MAX_CONTOUR_LEVELS:
        return (
            f"An interval of {interval:g} would create {count} contour levels "
            f"(limit {MAX_CONTOUR_LEVELS}). Use a larger interval."
        )
    return None


def resolve_interval(mode, vmin, vmax, target_count=10, fixed_interval=None):
    """Return ``(interval, problem)`` for the chosen mode.

    ``problem`` is ``None`` when the interval is usable, otherwise a sentence.
    """
    if mode == INTERVAL_AUTO:
        interval = nice_interval(vmin, vmax, target_count)
    elif mode == INTERVAL_FIXED:
        interval = fixed_interval
        if interval is None:
            return None, "Enter a fixed contour interval."
    else:
        raise ValueError(f"Unknown interval mode: {mode!r}")
    return interval, interval_problem(vmin, vmax, interval)
