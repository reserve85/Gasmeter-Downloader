"""Daily/weekly/monthly consumption buckets, YoY pairing, previous-year trend continuation + year projection.

All functions are pure: they accept plain lists and return plain data. Logging
is the responsibility of the application layer.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from app.domain.conversion import energy_kwh, factor_for_day, point_value
from app.domain.entities import (
    Aggregation,
    ConsumptionPoint,
    DataSeries,
    GasParameterInterval,
    KpiSummary,
    MeterPoint,
    Source,
    Trendline,
    ViewUnit,
)

_QUANTUM = Decimal("0.001")


def _q(value: Decimal) -> Decimal:
    return value.quantize(_QUANTUM, rounding=ROUND_HALF_EVEN)


def consumption_series(
    readings: list,
    start: date,
    end: date,
    unit: ViewUnit,
    intervals: list[GasParameterInterval],
) -> list[ConsumptionPoint]:
    """Daily Δ adjusted_value, converted per day to the requested unit.

    ``readings`` must include the day before ``start`` (the boundary the first
    day consumes). If a day (or its predecessor) is missing, the day is omitted.
    Negative differences (meter resets / manual corrections) are kept as-is.
    """
    by_day = {r.day: r for r in readings}
    points: list[ConsumptionPoint] = []
    day = start
    while day <= end:
        cur = by_day.get(day)
        prev = by_day.get(day - timedelta(days=1))
        if cur is None or prev is None:
            day += timedelta(days=1)
            continue
        delta = _q(cur.adjusted_value - prev.adjusted_value)
        cal, z = factor_for_day(intervals, day)
        points.append(
            ConsumptionPoint(
                day=day,
                volume_m3=delta,
                energy_kwh=energy_kwh(delta, cal, z),
            )
        )
        day += timedelta(days=1)
    return points


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _month_start(day: date) -> date:
    return day.replace(day=1)


def aggregate(points: list[ConsumptionPoint], agg: Aggregation) -> list[ConsumptionPoint]:
    """Group consecutive days into ISO-week or calendar-month buckets (summed)."""
    if agg == Aggregation.DAILY:
        return sorted(points, key=lambda p: p.day)
    anchor_fn = _week_start if agg == Aggregation.WEEKLY else _month_start
    buckets: dict[date, list[ConsumptionPoint]] = {}
    for p in points:
        buckets.setdefault(anchor_fn(p.day), []).append(p)
    result: list[ConsumptionPoint] = []
    for anchor in sorted(buckets):
        group = buckets[anchor]
        volume = sum((p.volume_m3 for p in group), Decimal("0"))
        energy = sum((p.energy_kwh for p in group), Decimal("0"))
        result.append(ConsumptionPoint(day=anchor, volume_m3=_q(volume), energy_kwh=_q(energy)))
    return result


def aggregate_all(points: list[ConsumptionPoint]) -> dict[Aggregation, list[ConsumptionPoint]]:
    """Precompute DAILY, WEEKLY and MONTHLY buckets in one pass (instant UI switching)."""
    return {
        Aggregation.DAILY: aggregate(points, Aggregation.DAILY),
        Aggregation.WEEKLY: aggregate(points, Aggregation.WEEKLY),
        Aggregation.MONTHLY: aggregate(points, Aggregation.MONTHLY),
    }
def _prev_anchor(anchor: date, agg: Aggregation) -> date | None:
    if agg == Aggregation.DAILY:
        try:
            return anchor.replace(year=anchor.year - 1)
        except ValueError:  # Feb 29 -> Feb 28
            return anchor.replace(year=anchor.year - 1, day=28)
    if agg == Aggregation.MONTHLY:
        try:
            return anchor.replace(year=anchor.year - 1)
        except ValueError:
            return anchor.replace(year=anchor.year - 1, day=28)
    # WEEKLY: same ISO week number in the previous ISO year
    iso_year, iso_week, _ = anchor.isocalendar()
    try:
        return date.fromisocalendar(iso_year - 1, iso_week, 1)
    except ValueError:
        return None  # ISO week 53 does not exist in the previous year


def previous_year_buckets(
    current: list[ConsumptionPoint],
    prev_buckets: list[ConsumptionPoint],
    agg: Aggregation,
) -> list[ConsumptionPoint] | None:
    """Pair current buckets with the same buckets one year earlier.

    ``prev_buckets`` must already contain the previous year's buckets for the
    same aggregation (in the same unit). Returns None when there is no
    previous-year data at all.
    """
    if not prev_buckets:
        return None
    prev_by_anchor = {p.day: p for p in prev_buckets}
    paired: list[ConsumptionPoint] = []
    for bucket in current:
        target = _prev_anchor(bucket.day, agg)
        if target is None or target not in prev_by_anchor:
            continue
        paired.append(prev_by_anchor[target])
    return paired or None


def compute_kpis(
    daily: list[ConsumptionPoint],
    readings: list,
    unit: ViewUnit,
    intervals: list[GasParameterInterval],
) -> KpiSummary:
    """Total / average / max day / interpolated count / latest meter value."""
    unit_values = [point_value(p, unit) for p in daily]
    total = sum(unit_values, Decimal("0"))
    average = _q(total / Decimal(len(unit_values))) if unit_values else Decimal("0")
    max_day: ConsumptionPoint | None = None
    if daily:
        max_day = max(daily, key=lambda p: point_value(p, unit))
    days = {r.day for r in daily}
    interpolated = sum(1 for r in readings if r.day in days and r.source == Source.INTERPOLATED)
    latest_meter: Decimal | None = None
    if readings:
        latest = max(readings, key=lambda r: r.day)
        cal, z = factor_for_day(intervals, latest.day)
        if unit == ViewUnit.KWH:
            latest_meter = energy_kwh(latest.adjusted_value, cal, z)
        else:
            latest_meter = latest.adjusted_value
    return KpiSummary(
        total_energy=_q(total),
        average_per_day=average,
        max_day=max_day,
        interpolated_days_in_range=interpolated,
        latest_meter_value=latest_meter,
    )


def build_meter_series(
    readings: list,
    start: date,
    end: date,
    unit: ViewUnit,
    intervals: list[GasParameterInterval],
) -> list[MeterPoint]:
    """Cumulative meter line (adjusted values) in the selected unit, sorted."""
    in_range = sorted((r for r in readings if start <= r.day <= end), key=lambda r: r.day)
    series: list[MeterPoint] = []
    for r in in_range:
        cal, z = factor_for_day(intervals, r.day)
        display = r.adjusted_value if unit == ViewUnit.M3 else energy_kwh(r.adjusted_value, cal, z)
        series.append(
            MeterPoint(
                day=r.day,
                adjusted_value=r.adjusted_value,
                display_value=display,
                source=r.source,
            )
        )
    return series


def build_trendline(
    daily: list[ConsumptionPoint],
    prev_daily: list[ConsumptionPoint] | None,
    end: date,
    unit: ViewUnit,
) -> Trendline | None:
    """Previous-year continuation for the days AFTER the last measurement.

    The returned series contains ONLY the days after the current data ends
    (up to ``end``); each day's value is the previous year's consumption for
    the same calendar day. It is drawn as a separate red overlay that starts
    where the current line stops ("added, not merged"). Days without
    previous-year data are skipped; ``None`` when there is nothing to
    continue with.
    """
    if not daily:
        return None
    last_day = max(p.day for p in daily)
    if last_day >= end:
        return None
    prev_by_day = {p.day: p for p in (prev_daily or [])}
    series: list[ConsumptionPoint] = []
    day = last_day + timedelta(days=1)
    while day <= end:
        prev = prev_by_day.get(_year_shift(day, -1))
        if prev is not None:
            series.append(
                ConsumptionPoint(day=day, volume_m3=prev.volume_m3, energy_kwh=prev.energy_kwh)
            )
        day += timedelta(days=1)
    if not series:
        return None
    return Trendline(
        series=DataSeries(name="previous_year_trend", unit=unit, points=series),
    )


def _year_shift(day: date, years: int) -> date:
    """Shift a date by whole years; Feb 29 safely maps to Feb 28."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def year_projection(
    daily: list[ConsumptionPoint],
    today: date,
    unit: ViewUnit,
    projection_year: int,
    use_previous_year: bool = False,
    previous_daily: list[ConsumptionPoint] | None = None,
) -> tuple[Decimal, Decimal, str]:
    """Year consumption plus a full-year estimate (incl. the projected remainder).

    Consumption is summed from Jan 1 of ``projection_year`` up to
    ``min(today, Dec 31)``. The remainder is extrapolated as follows:

    - ``basis="current-year"`` — current consumption divided by the number of
      elapsed data days, multiplied by the days of the year
      (``consumed + average × remaining_days``);
    - ``basis="previous-year"`` — every remaining day is filled with the
      previous year's consumption for the same day-of-year when such data
      exists; remaining days without previous-year data use that year's
      average over the same elapsed window ("Project via previous year").

    Returns ``(year_consumed, year_projection, basis)``; an empty or future
    window yields ``(0, Decimal("0"), "")``.
    """
    year_start = date(projection_year, 1, 1)
    year_end = date(projection_year, 12, 31)
    if today < year_start:
        return Decimal("0"), Decimal("0"), ""

    elapsed_end = min(today, year_end)
    in_window = [p for p in daily if year_start <= p.day <= elapsed_end]
    consumed = sum((point_value(p, unit) for p in in_window), Decimal("0"))
    if not in_window:
        return consumed, Decimal("0"), ""

    remaining_days = max(0, (year_end - elapsed_end).days)

    if use_previous_year and previous_daily:
        # Use the previous year's *actual* daily consumption for each missing
        # day of the current year; days without previous-year data fall back
        # to the previous year's average over the same elapsed window.
        prev_by_day = {p.day: point_value(p, unit) for p in previous_daily}
        prev_start = _year_shift(year_start, -1)
        prev_end = _year_shift(elapsed_end, -1)
        prev_window = [p for p in previous_daily if prev_start <= p.day <= prev_end]
        prev_avg = (
            sum((point_value(p, unit) for p in prev_window), Decimal("0"))
            / Decimal(len(prev_window))
            if prev_window
            else None
        )

        remainder = Decimal("0")
        missing_days = 0
        day = elapsed_end + timedelta(days=1)
        while day <= year_end:
            prev_value = prev_by_day.get(_year_shift(day, -1))
            if prev_value is not None:
                remainder += prev_value
            else:
                missing_days += 1
            day += timedelta(days=1)

        if prev_avg is not None:
            remainder += prev_avg * Decimal(missing_days)
            return _q(consumed), _q(consumed + remainder), "previous-year"
        if remainder:
            return _q(consumed), _q(consumed + remainder), "previous-year"

    avg = consumed / Decimal(len(in_window))
    remainder = _q(avg * Decimal(remaining_days))
    return _q(consumed), _q(consumed + remainder), "current-year"
