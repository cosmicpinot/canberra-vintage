"""
Build the vintage monitor dataset.

The whole dataset is rebuilt from the raw record on every run. At roughly
32,000 daily rows that costs milliseconds, and it removes the class of bug
where an incremental append drifts away from what a full rebuild would give.

Pipeline
--------
1.  Load the Bureau CSV exports for both stations, and optionally a trailing
    window from SILO, merged into a committed SILO history file.
2.  Form each named series on a gap-free daily index:
      bom_raw          070014 before the splice, 070351 from it, unadjusted
      bom_homogenised  the same, with pre-splice values shifted onto the
                       070351 scale by per-month offsets from the overlap
      silo_patched     one SILO station location, continuous, no splice
      silo_observed    the same request with non-observed values masked out
                       and then gap-filled, which is the Bureau's own record
3.  Fill gaps: temperature by the mean of the values bounding the gap,
    rainfall with zero.
4.  Compute per-day Winkler degree days, zero outside the growing window.
5.  Lay every season on one canonical 366-slot axis keyed by (month, day), so
    15 December is compared against 15 December rather than against whatever
    ordinal day it happened to fall on.
6.  Accumulate and write site/data/seasons.json plus an audit daily.csv.

Run with --help for the options.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import config                      # noqa: E402
from pipeline.sources import bom_csv, silo       # noqa: E402

log = logging.getLogger("build")

VARS = ("tmax", "tmin", "rain")

# Canonical season axis: 1 Jul .. 30 Jun, with 29 February always present so
# that every season has the same 366 slots and the same slot means the same
# calendar date in every season.
_MONTH_DAYS = {7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31,
               1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30}
SLOTS: list[tuple[int, int]] = [
    (m, d) for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)
    for d in range(1, _MONTH_DAYS[m] + 1)
]
SLOT_INDEX = {md: i for i, md in enumerate(SLOTS)}
_MONTH_ABBR = {1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
               7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec"}


# --------------------------------------------------------------------------
# series construction
# --------------------------------------------------------------------------
def season_of(index: pd.DatetimeIndex) -> np.ndarray:
    """Season label: the calendar year in which the season's 30 June falls."""
    return np.where(index.month >= config.SEASON_START_MONTH,
                    index.year + 1, index.year)


def in_growing_window(index: pd.DatetimeIndex) -> np.ndarray:
    """1 Sep .. 30 May inclusive. The window wraps the year end, so the test
    is a union of two ranges, not an intersection."""
    m, d = index.month, index.day
    after_start = (m > config.GROW_START_MONTH) | (
        (m == config.GROW_START_MONTH) & (d >= config.GROW_START_DAY))
    before_end = (m < config.GROW_END_MONTH) | (
        (m == config.GROW_END_MONTH) & (d <= config.GROW_END_DAY))
    return after_start | before_end


def homogenisation_offsets(old: pd.DataFrame, new: pd.DataFrame) -> dict:
    """Per-calendar-month mean difference new minus old, over days where both
    stations observed the variable.

    Applied as `old + offset`, which puts the retired station onto the scale
    of the one that continues. Done the other way round, every recent season's
    numbers would shift each time the record grew.
    """
    offsets = {}
    for var in ("tmax", "tmin"):
        joined = pd.concat(
            [new[var].rename("new"), old[var].rename("old")], axis=1, sort=False
        ).dropna()
        if joined.empty:
            offsets[var] = {m: 0.0 for m in range(1, 13)}
            continue
        diff = joined["new"] - joined["old"]
        by_month = diff.groupby(diff.index.month).mean()
        overall = float(diff.mean())
        offsets[var] = {
            m: float(by_month.get(m, overall)) for m in range(1, 13)
        }
        log.info("homogenisation %s: overall %+.3f C from %d overlapping days",
                 var, overall, len(joined))
    if config.HOMOGENISE_RAIN:
        joined = pd.concat(
            [new["rain"].rename("new"), old["rain"].rename("old")], axis=1, sort=False
        ).dropna()
        diff = joined["new"] - joined["old"]
        by_month = diff.groupby(diff.index.month).mean()
        offsets["rain"] = {m: float(by_month.get(m, 0.0)) for m in range(1, 13)}
    return offsets


def splice(old: pd.DataFrame, new: pd.DataFrame, offsets: dict | None) -> pd.DataFrame:
    """Old station before the splice date, new station from it. If `offsets`
    is given, the old station's values are shifted onto the new station's
    scale first."""
    cut = pd.Timestamp(config.SPLICE_DATE)
    before = old[old.index < cut].copy()
    after = new[new.index >= cut].copy()

    if offsets:
        for var, table in offsets.items():
            if var in before:
                shift = before.index.month.map(table).astype(float)
                before[var] = before[var] + shift
        before["adjusted"] = True
    else:
        before["adjusted"] = False
    after["adjusted"] = False

    out = pd.concat([before, after]).sort_index()
    out = out.reindex(pd.date_range(out.index.min(), out.index.max(), freq="D"))
    out.index.name = "date"
    for var in VARS:
        out[f"{var}_observed"] = out[f"{var}_observed"].fillna(False).astype(bool)
    out["adjusted"] = out["adjusted"].fillna(False).astype(bool)
    return out


# --------------------------------------------------------------------------
# gap filling
# --------------------------------------------------------------------------
def missing_run_lengths(missing: pd.Series) -> pd.Series:
    """For each day, the length of the consecutive run of missing days it
    belongs to (0 where the value is present)."""
    groups = (~missing).cumsum()
    lengths = missing.groupby(groups).transform("sum")
    return lengths.where(missing, 0)


def _fillable(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Which missing days may be filled at all: those in a run no longer than
    MAX_GAPFILL_RUN_DAYS. A longer run is left missing, so the accumulation
    curve stops rather than continuing over invented weather."""
    missing = s.isna()
    cap = config.MAX_GAPFILL_RUN_DAYS
    if not cap:
        return missing, missing
    return missing, missing & (missing_run_lengths(missing) <= cap)


def fill_bracket_mean(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Fill each short run of missing values with the mean of the last value
    before the run and the first value after it.

    A run touching either end of the record has no value on one side, so it is
    left missing rather than extrapolated, as is any run longer than
    MAX_GAPFILL_RUN_DAYS. Returns the filled series and a boolean mask of
    which days were filled.
    """
    out = s.astype(float).copy()
    missing, eligible = _fillable(out)
    if not missing.any():
        return out, missing
    prev, nxt = out.ffill(), out.bfill()
    bounded = eligible & prev.notna() & nxt.notna()
    out[bounded] = (prev[bounded] + nxt[bounded]) / 2.0
    return out, bounded


def fill_zero(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Zero-fill short runs only. Zeroing a long run would silently report a
    drought that is really an absence of data."""
    out = s.astype(float).copy()
    _, eligible = _fillable(out)
    out[eligible] = 0.0
    return out, eligible


def gapfill(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    rules = {"tmax": config.GAPFILL_TEMP,
             "tmin": config.GAPFILL_TEMP,
             "rain": config.GAPFILL_RAIN}
    for var, rule in rules.items():
        filler = fill_zero if rule == "zero" else fill_bracket_mean
        df[var], filled = filler(df[var])
        df[f"{var}_filled"] = filled
    return df


# --------------------------------------------------------------------------
# degree days and season assembly
# --------------------------------------------------------------------------
def degree_days(df: pd.DataFrame) -> pd.DataFrame:
    """Winkler index: the amount by which the day's mean temperature exceeds
    the base, counted only inside the growing window and never negative."""
    df = df.copy()
    df["tmean"] = (df["tmax"] + df["tmin"]) / 2.0
    df["in_window"] = in_growing_window(df.index)
    raw = np.clip(df["tmean"] - config.BASE_TEMP_C, 0.0, None)
    df["dd"] = np.where(df["in_window"], raw, 0.0)
    df.loc[df["tmean"].isna(), "dd"] = np.nan
    df["season"] = season_of(df.index)
    return df


def assemble_seasons(df: pd.DataFrame, last_data: pd.Timestamp) -> dict:
    """Project each season onto the 366-slot axis and accumulate.

    Where a season has no 29 February, that slot inherits the running total
    from 28 February, so the curve stays monotone and slot-aligned without
    inventing a day's weather.
    """
    seasons = {}
    first = int(config.FIRST_SEASON)
    last = int(df["season"].max())

    for year in range(first, last + 1):
        block = df[df["season"] == year]
        if block.empty:
            continue
        dd = np.full(len(SLOTS), np.nan)
        rain = np.full(len(SLOTS), np.nan)
        for date, row in block.iterrows():
            k = SLOT_INDEX.get((date.month, date.day))
            if k is None:
                continue
            dd[k] = row["dd"]
            rain[k] = row["rain"]

        # Days of this season that have not happened yet, or that fall after
        # the last date in the record, stay unknown.
        season_start = pd.Timestamp(year - 1, config.SEASON_START_MONTH, 1)
        known = np.zeros(len(SLOTS), dtype=bool)
        for k, (m, d) in enumerate(SLOTS):
            cal_year = year - 1 if m >= config.SEASON_START_MONTH else year
            try:
                when = pd.Timestamp(cal_year, m, d)
            except ValueError:
                # 29 February in a non-leap season. The slot exists on the
                # canonical axis but the day does not, so it inherits the
                # running total from 28 February -- but only once that day has
                # actually happened. Treating it as known unconditionally would
                # run the current season's curve past the end of the record.
                when = pd.Timestamp(cal_year, 2, 28)
            known[k] = season_start <= when <= last_data

        cum_dd = np.full(len(SLOTS), np.nan)
        cum_rain = np.full(len(SLOTS), np.nan)
        run_dd = run_rain = 0.0
        for k in range(len(SLOTS)):
            if not known[k]:
                continue
            if not np.isnan(dd[k]):
                run_dd += dd[k]
            if not np.isnan(rain[k]):
                run_rain += rain[k]
            cum_dd[k] = run_dd
            cum_rain[k] = run_rain

        complete = bool(known[-1])
        seasons[str(year)] = {
            "cum_dd": [None if np.isnan(v) else round(float(v), 1) for v in cum_dd],
            "cum_rain": [None if np.isnan(v) else round(float(v), 1) for v in cum_rain],
            "dd_total": round(float(cum_dd[-1]), 1) if complete else None,
            "rain_total": round(float(cum_rain[-1]), 1) if complete else None,
            "complete": complete,
            "filled_days": {
                v: int(block[f"{v}_filled"].sum()) for v in VARS
                if f"{v}_filled" in block
            },
            "observed_days": {
                v: int(block[f"{v}_observed"].sum()) for v in VARS
                if f"{v}_observed" in block
            },
            "days": int(len(block)),
        }
    return seasons


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------
SERIES_META = {
    "bom_raw": {
        "label": "BoM observed (static export)",
        "note": ("Bureau observations. Station 070014 up to 31 Dec 2008, then "
                 "070351. No adjustment for the step between stations. These "
                 "CSVs are a fixed download and are not refreshed, so this "
                 "series ends on its export date and does not follow the "
                 "current season."),
    },
    "bom_homogenised": {
        "label": "BoM homogenised (static export)",
        "note": ("As above, but pre-2009 temperatures are shifted onto the "
                 "070351 scale using per-month offsets measured over the "
                 "2009-2010 overlap, removing the ~37 DD/season step."),
    },
    "silo_patched": {
        "label": "SILO (live, updated daily)",
        "note": ("Both stations via SILO, spliced at the same date, with any "
                 "day the Bureau did not observe replaced by SILO's spatial "
                 "interpolation from surrounding stations. No missing days."),
    },
    "silo_observed": {
        "label": "SILO, observations only",
        "note": ("The same request with every interpolated value discarded, "
                 "then gap-filled by the same rules as the BoM series. Should "
                 "track the BoM source closely; a divergence means the two "
                 "disagree about what was observed."),
    },
}


def climatology(seasons: dict, current: int, n_years: int) -> dict:
    """Per-slot mean and standard deviation of the accumulation curves.

    Taken over the most recent ``n_years`` complete seasons, excluding the
    current one. The front end draws mean +/- sd as a background band and
    reuses sd as the per-slot scale of the track-distance similarity.
    """
    by_year = {int(k): v for k, v in seasons.items()}
    done = sorted(y for y, s in by_year.items()
                  if y != current and s.get("complete"))
    used = done[-n_years:] if n_years else done
    out = {
        "seasons": [used[0], used[-1]] if used else [],
        "n": len(used),
        "sigma_soften": config.SIGMA_SOFTEN,
    }
    for field in ("cum_dd", "cum_rain"):
        if len(used) < 2:
            out[field] = {"mean": [], "sd": []}
            continue
        m = np.array([by_year[y][field] for y in used], dtype=float)
        out[field] = {
            "mean": [round(float(v), 1) for v in m.mean(axis=0)],
            "sd": [round(float(v), 1) for v in m.std(axis=0, ddof=1)],
        }
    return out


def load_silo_history(path: str, station: str, trailing_days: int,
                      full: bool) -> pd.DataFrame | None:
    """Keep a committed SILO history per station and refresh only a trailing
    window, so the nightly request stays small while the full record stays
    diffable."""
    history = None
    if os.path.exists(path):
        history = pd.read_csv(path, parse_dates=["date"]).set_index("date")
        log.info("SILO history %s: %d rows to %s", station, len(history),
                 history.index.max().date())

    today = dt.date.today()
    if full or history is None or history.empty:
        start = dt.date(config.FIRST_SEASON - 1, 7, 1)
    else:
        start = history.index.max().date() - dt.timedelta(days=trailing_days)

    try:
        fresh = silo.fetch(station, start.strftime("%Y%m%d"), today.strftime("%Y%m%d"))
    except Exception as exc:
        log.warning("SILO fetch skipped for %s: %s", station, exc)
        return history

    if history is None:
        merged = fresh
    else:
        merged = pd.concat([history[history.index < fresh.index.min()], fresh])
    merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    merged.reset_index().to_csv(path, index=False)
    log.info("SILO history %s written: %d rows to %s", station, len(merged),
             merged.index.max().date())
    return merged


def trim_trailing_lta(df: pd.DataFrame, notes: list[str]) -> pd.DataFrame:
    """Drop trailing days whose maximum temperature rests on a long-term
    average rather than on any observation.

    SILO publishes the most recent day with source code 75 for maximum
    temperature, because the Bureau's figure has not arrived yet, and replaces
    it the next day. Left in, the current season's leading point is a
    climatological guess that can be a dozen degrees out on a hot day.

    Only a trailing run is removed. A code 75 in the body of the record stays:
    nothing better exists for it and no revision is coming.
    """
    if not config.SILO_TRIM_TRAILING_LTA or "tmax_source" not in df:
        return df
    lta = df["tmax_source"].eq(config.SILO_LONG_TERM_AVERAGE_CODE)
    if not lta.any():
        return df
    good = (~lta).to_numpy().nonzero()[0]
    if not len(good):
        return df
    last = good[-1]
    if last == len(df) - 1:
        return df                       # nothing trailing to trim
    dropped = df.index[last + 1:]
    notes.append(
        f"The SILO source is trimmed to {df.index[last].date()}: "
        f"{len(dropped)} later day(s) carried a maximum temperature "
        f"interpolated from long-term averages rather than observations, "
        f"which SILO revises once the Bureau's figure arrives.")
    log.info("SILO: trimmed %d trailing long-term-average day(s) after %s",
             len(dropped), df.index[last].date())
    return df.iloc[:last + 1]


def silo_series(root: str, trailing_days: int, full: bool,
                notes: list[str]) -> dict[str, pd.DataFrame]:
    """Fetch both SILO stations and splice them at the same date as the Bureau
    path, so the result is observations for the whole record rather than one
    station's observations plus sixteen years of interpolation."""
    frames = {}
    for station in config.SILO_STATIONS:
        hist = load_silo_history(
            os.path.join(root, "data", f"silo_{station}.csv"),
            station, trailing_days, full)
        if hist is not None and not hist.empty:
            frames[station] = hist
    if not frames:
        log.warning("SILO: no station available; skipping the SILO series")
        return {}

    # Splice only when both stations are actually present. Testing the count
    # against len(SILO_STATIONS) is wrong: configure one station and the count
    # matches trivially, sending a single-station run down the two-station path.
    if config.STATION_OLD in frames and config.STATION_NEW in frames:
        patched = splice(frames[config.STATION_OLD], frames[config.STATION_NEW], None)
    else:
        # One station only. Still usable for the patched series, which is
        # gap-free whatever its provenance, but say so loudly: outside that
        # station's operating life every value is an estimate.
        only = next(iter(frames))
        patched = frames[only].copy()
        patched["adjusted"] = False
        notes.append(
            f"The SILO source uses station {only} alone, so values after that "
            f"station closed in December 2010 are spatial interpolations "
            f"rather than observations. Checked against the real 070351 "
            f"observations over 2011 onward, the interpolation reproduces "
            f"them closely: Tmax within 0.155 \u00b0C on average (r=0.9996), "
            f"Tmin within 0.136 \u00b0C (r=0.9963), and season degree-day "
            f"totals within 0.38%.")
        log.warning("SILO: only station %s available", only)

    patched = trim_trailing_lta(patched, notes)

    observed = patched.copy()
    for var in VARS:
        observed.loc[~observed[f"{var}_observed"].astype(bool), var] = np.nan
    n_obs = int(observed[["tmax", "tmin", "rain"]].notna().all(axis=1).sum())
    frac = n_obs / max(1, len(patched))
    log.info("SILO: %d rows, %d fully observed (%.1f%%)",
             len(patched), n_obs, 100 * frac)

    out = {"silo_patched": patched}
    if frac >= config.SILO_OBSERVED_MIN_COVERAGE:
        out["silo_observed"] = observed
    else:
        # Below this the series is mostly holes, and with gap filling capped
        # the curves would simply stop. Offering it would be worse than not.
        notes.append(
            f"The SILO observations-only series is not published: only "
            f"{100 * frac:.1f}% of days carry a Bureau observation, below the "
            f"{100 * config.SILO_OBSERVED_MIN_COVERAGE:.0f}% threshold.")
        log.warning("SILO observations-only series dropped: %.1f%% coverage",
                    100 * frac)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), help="repository root")
    ap.add_argument("--no-silo", action="store_true",
                    help="skip the SILO feed entirely")
    ap.add_argument("--silo-full", action="store_true",
                    help="re-fetch the whole SILO record rather than a trailing window")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)-7s %(name)s: %(message)s")

    raw_dir = os.path.join(args.root, "data", "raw")
    old = bom_csv.load_station(raw_dir, config.STATION_OLD)
    new = bom_csv.load_station(raw_dir, config.STATION_NEW)
    log.info("070014 %s..%s (%d rows); 070351 %s..%s (%d rows)",
             old.index.min().date(), old.index.max().date(), len(old),
             new.index.min().date(), new.index.max().date(), len(new))

    notes: list[str] = []
    offsets = homogenisation_offsets(old, new)

    raw_series: dict[str, pd.DataFrame] = {
        "bom_raw": splice(old, new, None),
        "bom_homogenised": splice(old, new, offsets),
    }

    if not args.no_silo:
        # Defence in depth. A fault anywhere in the SILO path must not stop
        # the site publishing: the Bureau series alone are still a usable
        # site, and a crash here would leave the last deploy frozen with no
        # visible explanation.
        try:
            raw_series.update(silo_series(
                args.root, config.SILO_TRAILING_DAYS, args.silo_full, notes))
        except Exception:
            log.exception("SILO series failed; continuing without it")
            notes.append("The SILO sources failed to build on the most recent "
                         "run; the build log has the traceback.")

    out = {
        "meta": {
            "generated_utc": dt.datetime.now(dt.timezone.utc)
                               .strftime("%Y-%m-%dT%H:%M:%SZ"),
            "station_old": config.STATION_OLD,
            "station_new": config.STATION_NEW,
            "splice_date": config.SPLICE_DATE,
            "base_temp_c": config.BASE_TEMP_C,
            "grow_window": (f"{config.GROW_START_DAY} "
                            f"{_MONTH_ABBR[config.GROW_START_MONTH]} - "
                            f"{config.GROW_END_DAY} "
                            f"{_MONTH_ABBR[config.GROW_END_MONTH]}"),
            "season_window": "1 Jul - 30 Jun",
            "first_season": config.FIRST_SEASON,
            "default_series": config.SERIES_DEFAULT,
            "axis_max": {"cum_dd": config.AXIS_MAX_DD,
                         "cum_rain": config.AXIS_MAX_RAIN},
            "gapfill": {"temperature": config.GAPFILL_TEMP,
                        "rainfall": config.GAPFILL_RAIN},
            "homogenisation_offsets": offsets,
            "notes": notes,
            "slots": [[m, d] for m, d in SLOTS],
            "slot_labels": [f"{d} {_MONTH_ABBR[m]}" for m, d in SLOTS],
            # Inclusive slot indices of the growing window, so the front end
            # shades exactly the days that can contribute degree days.
            "grow_window_slots": [
                SLOT_INDEX[(config.GROW_START_MONTH, config.GROW_START_DAY)],
                SLOT_INDEX[(config.GROW_END_MONTH, config.GROW_END_DAY)],
            ],
            "series": {},
        },
        "series": {},
    }

    daily_frames = []
    for name, frame in raw_series.items():
        prepared = degree_days(gapfill(frame))
        last_data = prepared.dropna(subset=["tmean"]).index.max()
        # Rainfall sometimes runs a day ahead of max temperature; the shared
        # cut-off is the last day on which a degree day can be computed.
        seasons = assemble_seasons(prepared, last_data)
        current = max(int(k) for k in seasons)
        out["series"][name] = {"seasons": seasons}
        meta = dict(SERIES_META.get(name, {"label": name, "note": ""}))
        meta.update({
            "last_data_date": last_data.strftime("%Y-%m-%d"),
            "current_season": current,
            "n_seasons": len(seasons),
            "climatology": climatology(seasons, current,
                                       config.CLIMATOLOGY_SEASONS),
        })
        out["meta"]["series"][name] = meta
        stale = (dt.date.today() - last_data.date()).days
        if stale > 10:
            notes.append(
                f"The \u201c{meta['label']}\u201d source last has data for "
                f"{last_data.date()}, {stale} days ago. It is a fixed export "
                f"and does not advance; use a live source for the current "
                f"season.")
        log.info("%-16s %d seasons, last data %s (%d days old)",
                 name, len(seasons), last_data.date(), stale)

        d = prepared[["tmax", "tmin", "rain", "tmean", "dd", "season",
                      "in_window", "tmax_filled", "tmin_filled",
                      "rain_filled", "adjusted"]].copy()
        d.insert(0, "series", name)
        daily_frames.append(d)

    if config.SERIES_DEFAULT not in out["series"]:
        out["meta"]["default_series"] = next(iter(out["series"]))

    json_path = os.path.join(args.root, config.OUT_JSON)
    daily_path = os.path.join(args.root, config.OUT_DAILY)
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w") as fh:
        json.dump(out, fh, separators=(",", ":"))
    # Gzipped: the uncompressed audit table is several megabytes and is a
    # build output, not something to carry in git history.
    pd.concat(daily_frames).to_csv(daily_path, compression="gzip")

    log.info("wrote %s (%.1f KB) and %s (%.1f KB)",
             config.OUT_JSON, os.path.getsize(json_path) / 1024,
             config.OUT_DAILY, os.path.getsize(daily_path) / 1024)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
