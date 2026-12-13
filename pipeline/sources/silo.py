"""
Fetch daily climate data from SILO (Queensland Treasury, Long Paddock).

SILO is a Patched Point service: station observations supplied by the Bureau,
with interpolated estimates substituted wherever an observation is missing, so
the returned record has no gaps. Each value carries a source code saying how
it was obtained, which is what lets one request serve both the "Bureau
observed" and "SILO patched" views of the site.

    0  official observation as supplied by the Bureau of Meteorology
    1  observation from a composite station
    13 deaccumulated rainfall using a nearby station
    15 deaccumulated rainfall using interpolated data
    23 nearby station, data from BoM
    25 interpolated from daily observations
    26 synthetic pan evaporation
    35 interpolated using an anomaly interpolation method
    75 interpolated from long-term averages

Reference: Jeffrey, S.J., Carter, J.O., Moodie, K.B. and Beswick, A.R. (2001)
"Using spatial interpolation to construct a comprehensive archive of Australian
climate data", Environmental Modelling and Software 16(4):309-330.
doi:10.1016/S1364-8152(01)00008-1

The service needs an email address as the `username` parameter. It travels in
the query string, which is SILO's design, not a choice made here. Keep it in an
environment variable so it never lands in the repository.
"""
from __future__ import annotations

import io
import logging
import os
import urllib.parse
import urllib.request

import pandas as pd

from .. import config

log = logging.getLogger(__name__)

TIMEOUT_S = 120
USER_AGENT = "canberra-vintage-monitor/1.0 (+https://github.com/)"

# alldata column labels we care about, mapped to our names.
_ALLDATA_MAP = {"T.Max": "tmax", "T.Min": "tmin", "Rain": "rain"}
_ALLDATA_SOURCE = {"T.Max": "Smx", "T.Min": "Smn", "Rain": "Srn"}


class SiloError(RuntimeError):
    pass


def _username() -> str:
    user = os.environ.get("SILO_USERNAME", "").strip()
    if not user:
        raise SiloError(
            "SILO_USERNAME is not set. SILO requires an email address as its "
            "`username` parameter. Set it as a repository secret and export it "
            "in the workflow."
        )
    return user


def _get(station: str, start: str, finish: str, fmt: str, comment: str | None) -> str:
    params = {
        "station": str(int(station)),  # SILO wants the number without padding
        "start": start,
        "finish": finish,
        "format": fmt,
        "username": _username(),
    }
    if comment:
        params["comment"] = comment
    url = f"{config.SILO_URL}?{urllib.parse.urlencode(params)}"
    log.info("SILO request: station=%s %s..%s format=%s", station, start, finish, fmt)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        if resp.status != 200:
            raise SiloError(f"SILO returned HTTP {resp.status}")
        body = resp.read().decode("utf8", "replace")
    if len(body) < 200:
        raise SiloError(f"SILO response too short to be data: {body[:200]!r}")
    return body


def _parse_alldata(body: str) -> pd.DataFrame:
    """Space-delimited fixed product. The header block is prose of variable
    length, so the column label line is located by content rather than by a
    line count, and data rows are recognised by an 8-digit leading date."""
    lines = body.splitlines()
    header_at = None
    for i, line in enumerate(lines):
        if "T.Max" in line and "Srn" in line:
            header_at = i
            break
    if header_at is None:
        raise SiloError("could not find the alldata column label line")

    names = lines[header_at].replace('"', "").split()
    rows = []
    for line in lines[header_at + 1:]:
        toks = line.replace('"', "").split()
        if not toks or len(toks[0]) != 8 or not toks[0].isdigit():
            continue
        if toks[0] == "17701231":  # dummy row SILO puts in the header block
            continue
        if len(toks) != len(names):
            continue
        rows.append(toks)
    if not rows:
        raise SiloError("alldata response contained no parseable data rows")

    df = pd.DataFrame(rows, columns=names)
    out = pd.DataFrame(index=pd.to_datetime(df["Date"], format="%Y%m%d"))
    out.index.name = "date"
    for label, col in _ALLDATA_MAP.items():
        if label not in df.columns:
            raise SiloError(f"alldata response is missing column {label!r}")
        out[col] = pd.to_numeric(df[label].values, errors="coerce")
        src = pd.to_numeric(df[_ALLDATA_SOURCE[label]].values, errors="coerce")
        out[f"{col}_source"] = src
    return out


def _parse_csv(body: str) -> pd.DataFrame:
    """Fallback. The csv product's exact column names are not documented, so
    columns are matched by substring and each variable's `_source` partner is
    picked up if present."""
    df = pd.read_csv(io.StringIO(body))
    cols = {c.lower(): c for c in df.columns}

    date_col = next(
        (cols[k] for k in cols if k in ("date", "date2", "yyyy-mm-dd")), None
    )
    if date_col is None:
        raise SiloError(f"no date column in csv response; got {list(df.columns)}")

    def pick(*needles):
        for k, original in cols.items():
            if "source" in k:
                continue
            if any(n in k for n in needles):
                return original
        return None

    wanted = {
        "tmax": pick("max_temp", "t.max", "tmax"),
        "tmin": pick("min_temp", "t.min", "tmin"),
        "rain": pick("daily_rain", "rain"),
    }
    missing = [k for k, v in wanted.items() if v is None]
    if missing:
        raise SiloError(f"csv response lacks {missing}; got {list(df.columns)}")

    out = pd.DataFrame(index=pd.to_datetime(df[date_col], errors="coerce"))
    out.index.name = "date"
    for name, col in wanted.items():
        out[name] = pd.to_numeric(df[col], errors="coerce")
        src_col = next(
            (cols[k] for k in cols if "source" in k and col.lower().split("_")[0] in k),
            None,
        )
        out[f"{name}_source"] = (
            pd.to_numeric(df[src_col], errors="coerce") if src_col else pd.NA
        )
    return out[out.index.notna()]


def fetch(station: str, start: str, finish: str) -> pd.DataFrame:
    """Daily tmax, tmin and rain with source codes, indexed by date.

    `start` and `finish` are YYYYMMDD. Tries the documented fixed-width
    product first, then the customisable csv product, and reports both
    failures together rather than guessing.
    """
    errors = []
    for fmt, comment, parser in (
        ("alldata", None, _parse_alldata),
        ("csv", "RXN", _parse_csv),
    ):
        try:
            body = _get(station, start, finish, fmt, comment)
        except Exception as exc:  # network, HTTP, empty body
            errors.append(f"{fmt}: fetch failed: {exc}")
            continue
        try:
            df = parser(body)
        except Exception as exc:
            head = "\n".join(body.splitlines()[:40])
            errors.append(f"{fmt}: parse failed: {exc}\nfirst 40 lines:\n{head}")
            continue
        df = df[~df.index.duplicated(keep="first")].sort_index()
        log.info("SILO %s: %d rows %s..%s", fmt, len(df),
                 df.index.min().date(), df.index.max().date())
        for col in ("tmax", "tmin", "rain"):
            df[f"{col}_observed"] = df[f"{col}_source"].isin(
                list(config.SILO_OBSERVED_CODES)
            )
        df["station"] = station
        return df
    raise SiloError("every SILO format failed:\n\n" + "\n\n".join(errors))
