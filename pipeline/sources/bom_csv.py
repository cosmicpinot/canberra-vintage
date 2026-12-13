"""
Read Bureau of Meteorology Climate Data Online daily CSV exports.

Three product codes are used:
    IDCJAC0009  daily rainfall
    IDCJAC0010  daily maximum temperature
    IDCJAC0011  daily minimum temperature

Each file covers one product for one station. Files are committed to data/raw/
rather than downloaded, because the CDO download URL carries a session token
and is not a documented API.

Returns a frame indexed by date with columns tmax, tmin, rain, and a
*_observed boolean for each, so downstream code can tell a real observation
from a filled value.
"""
from __future__ import annotations

import glob
import os
import re

import pandas as pd

PRODUCT_COLUMN = {
    "IDCJAC0009": "rain",
    "IDCJAC0010": "tmax",
    "IDCJAC0011": "tmin",
}
VALUE_COLUMN_INDEX = 5  # the measurement sits in column 6 of every product


def _find(raw_dir: str, product: str, station: str) -> str:
    """Locate one product/station file, tolerating the station number being
    written with or without its leading zero (BoM is inconsistent)."""
    stripped = station.lstrip("0")
    for pattern in (
        f"{product}_{station}_*_Data.csv",
        f"{product}_{stripped}_*_Data.csv",
    ):
        hits = sorted(glob.glob(os.path.join(raw_dir, pattern)))
        if hits:
            return hits[0]
    raise FileNotFoundError(
        f"no {product} file for station {station} in {raw_dir}; "
        f"expected something like {product}_{station}_1800_Data.csv"
    )


def _read_one(path: str) -> pd.Series:
    df = pd.read_csv(path)
    product = re.match(r"(IDCJAC\d+)", os.path.basename(path)).group(1)
    name = PRODUCT_COLUMN[product]
    value = df.columns[VALUE_COLUMN_INDEX]
    df["date"] = pd.to_datetime(
        dict(year=df["Year"], month=df["Month"], day=df["Day"]), errors="coerce"
    )
    df = df.dropna(subset=["date"])

    series = pd.to_numeric(df[value], errors="coerce")
    series.index = df["date"]
    series.name = name

    # Rainfall carries a "period over which rainfall was measured (days)"
    # column. A value booked against one date but accumulated over several
    # days is not a daily observation, so flag it rather than silently using
    # it as one. Only a handful of days are affected (3 in 070351).
    if name == "rain" and "Period over which rainfall was measured (days)" in df.columns:
        period = pd.to_numeric(
            df["Period over which rainfall was measured (days)"], errors="coerce"
        )
        period.index = df["date"]
        series.attrs["multiday"] = period.gt(1).fillna(False)

    return series[~series.index.duplicated(keep="first")].sort_index()


def load_station(raw_dir: str, station: str) -> pd.DataFrame:
    """All three variables for one station, on a gap-free daily index."""
    parts, multiday = {}, None
    for product in PRODUCT_COLUMN:
        s = _read_one(_find(raw_dir, product, station))
        parts[s.name] = s
        if "multiday" in s.attrs:
            multiday = s.attrs["multiday"]

    df = pd.DataFrame(parts)
    df = df.reindex(pd.date_range(df.index.min(), df.index.max(), freq="D"))
    df.index.name = "date"

    for col in ("tmax", "tmin", "rain"):
        if col not in df:
            df[col] = pd.NA
        # Present in the export means observed by the Bureau.
        df[f"{col}_observed"] = df[col].notna()

    if multiday is not None:
        df["rain_multiday"] = multiday.reindex(df.index).fillna(False)
    else:
        df["rain_multiday"] = False

    df["station"] = station
    return df[
        [
            "tmax", "tmin", "rain",
            "tmax_observed", "tmin_observed", "rain_observed",
            "rain_multiday", "station",
        ]
    ]
