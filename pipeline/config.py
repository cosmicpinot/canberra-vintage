"""
Every definitional choice for the Canberra District vintage monitor lives here.

Nothing in this file is derived. If a number on the website looks wrong, the
cause is almost certainly one of these constants rather than the code.
"""

# ---------------------------------------------------------------- stations ---
# 070014 CANBERRA AIRPORT COMPARISON   -35.30, 149.20, 578 m, 1939-01-01 .. 2010-12-01
# 070351 CANBERRA AIRPORT              -35.31, 149.20, 577 m, 2008-01-01 .. present
STATION_OLD = "070014"
STATION_NEW = "070351"

# Splice date. 070351 exists from 2008-01-01 but is ~73% empty in 2008
# (266 of 366 days null for rainfall), so the splice is placed at 2009-01-01,
# where 070351 has complete coverage and 070014 is complete up to it.
# Measured effect: 13 missing rainfall days over seasons 1976-2027 at this cut,
# against 279 at a 2008-01-01 cut.
SPLICE_DATE = "2009-01-01"

# ------------------------------------------------------------ degree days ---
# Winkler index (Amerine & Winkler 1944, Hilgardia 15:493-675):
#   dd = max(0, (tmax + tmin) / 2 - BASE_TEMP_C)
BASE_TEMP_C = 10.0

# Growing window for degree-day accumulation, inclusive at both ends.
# Days outside it contribute zero. The window wraps the calendar year end.
# NOTE: end is 30 May as specified, not 31 May. Change END_DAY to 31 if that
# was a slip.
GROW_START_MONTH, GROW_START_DAY = 9, 1    # 1 September
GROW_END_MONTH, GROW_END_DAY = 5, 30       # 30 May

# ---------------------------------------------------------------- seasons ---
# A season runs 1 July (Y-1) .. 30 June (Y) and is labelled Y, matching
# Australian vintage convention: 1 Jul 2026 .. 30 Jun 2027 is season 2027.
SEASON_START_MONTH = 7
FIRST_SEASON = 1976        # first vintage of interest

# --- normal range and track similarity -----------------------------------
# Per-slot mean and standard deviation of the accumulation curves are taken
# over the most recent complete seasons, not the whole record. The record
# warms by roughly 5 degree days per year, so a band drawn from all seasons
# since 1976 sits well below the current normal and most modern vintages fall
# outside it. Set to 0 to use every complete season.
CLIMATOLOGY_SEASONS = 30
# Added to each slot's standard deviation before dividing, so that early
# spring, where the spread is a fraction of a degree day, cannot dominate the
# track distance. Before 1 September the spread is exactly zero, but so is the
# gap, so those slots contribute nothing either way.
SIGMA_SOFTEN = 1.0
# Last season is derived from the data, not fixed here.

# Both accumulation curves are plotted across the whole season, 1 Jul .. 30 Jun.
# The degree-day curve is therefore flat from 1 Jul to 31 Aug, rises from
# 1 Sep to 30 May, and is flat again from 31 May to 30 Jun.

# ------------------------------------------------------------- gap filling ---
# Temperature: a run of missing days bounded by valid values on both sides is
# filled with the mean of those two bounding values. Unbounded runs (at the
# start or end of the record) stay missing.
# Rainfall: missing days are filled with zero. Averaging across a gap would
# invent rain during what are usually dry spells. Set to "bracket_mean" to use
# the temperature rule instead.
GAPFILL_TEMP = "bracket_mean"
GAPFILL_RAIN = "zero"

# Longest run of missing days that may be filled. Beyond this the gap is left
# missing and the accumulation curve stops, because a rule designed for a
# three-day gap produces a flat line of invented weather when applied to a
# long one. The real gaps in the Bureau record are at most three days; this
# exists to stop a data source with a genuine hole in it from being silently
# papered over. Set to 0 for no limit.
MAX_GAPFILL_RUN_DAYS = 7

# ------------------------------------------------- station homogenisation ---
# 070351 reads warmer by day and colder by night than 070014, which is the
# signature of a different screen exposure rather than noise. Measured over
# their overlap (n=798 Tmax, n=792 Tmin, r=0.9987 and 0.9969):
#     Tmax  070351 - 070014 = +0.201 C   (median +0.200, sd 0.369)
#     Tmin  070351 - 070014 = -0.519 C   (median -0.500, sd 0.466)
# Net effect on mean temperature is -0.159 C, worth about 37 degree days per
# season (2.2% of the 1675 DD mean), applied as a step at the splice.
#
# The "bom_homogenised" series shifts pre-splice 070014 values onto the
# 070351 scale using per-calendar-month offsets computed from the overlap.
# The newer station is the reference because it is the one that continues, so
# recent seasons do not move as the record grows.
# Rainfall is left alone: the overlap bias is +0.049 mm/day with a median of
# zero, which is not distinguishable from noise over 790 days.
HOMOGENISE_RAIN = False

# -------------------------------------------------------------- SILO feed ---
SILO_URL = "https://www.longpaddock.qld.gov.au/cgi-bin/silo/PatchedPointDataset.php"
# The SILO feed requests both stations and splices them at SPLICE_DATE, the
# same way the Bureau CSV path does.
#
# Requesting a single station instead would mean interpolated values for the
# whole of the other station's era: asking SILO for 070014 across the full
# record returns observations up to its closure in December 2010 and
# interpolated estimates for every day since, which is 31% of the series.
# Only 070014. SILO's Patched Point Dataset does not carry 070351; the server
# answers a request for it with:
#     "Invalid station number. Sorry station 70351 is not in the Silo Patched
#      Point Dataset"
# so asking for it every night would only produce a failed request and a
# warning. Add it back here if SILO ever lists it.
SILO_STATIONS = (STATION_OLD,)
# How far back the nightly job re-fetches. BoM revises recent max/min values,
# so the job rewrites a trailing window rather than appending a single day.
SILO_TRAILING_DAYS = 60
# Source codes that count as a Bureau observation rather than an estimate.
# 0  = official observation as supplied by the Bureau of Meteorology
# 1  = observation from a composite station
# 23 = nearby station, data from BoM
# Everything else (13, 15, 25, 26, 35, 75) is deaccumulated or interpolated.
SILO_OBSERVED_CODES = {0, 1}

# Source code 75 means the value was interpolated from long-term averages
# rather than from any observation. SILO uses it for the most recent day,
# where the Bureau's maximum temperature has not yet arrived, and replaces it
# the following day once real data lands.
#
# Measured on this record: 13 Dec 2026 was first published as 25.9 degC
# (code 75) and revised the next day to 38.2 degC (code 25). A 12.3 degC
# revision, worth about 6 degree days on that one day.
#
# So the series is trimmed back to the last day whose maximum temperature does
# not rest on a long-term average. The current season then ends a day earlier
# and is right, rather than ending today and being a guess. Only a trailing
# run is trimmed; a code 75 in the middle of the record is left alone, because
# there is nothing better to put there and no revision coming.
SILO_LONG_TERM_AVERAGE_CODE = 75
SILO_TRIM_TRAILING_LTA = True

# ---------------------------------------------------------------- outputs ---
# Fixed y-axis tops, so the curves stay comparable as the comparison vintage
# changes rather than the axis rescaling under them. Values above the top are
# clipped in the plot; the direct label at the end of each line still shows the
# true number, so nothing is hidden.
# For reference, over 1976-2026 three seasons exceed 2000 DD (2019 at 2038,
# 2016 at 2010, 2025 at 2002) and none exceeds 1000 mm (1989 is highest at 992).
AXIS_MAX_DD = 2000.0
AXIS_MAX_RAIN = 1000.0

# The Bureau CSVs in data/raw/ are a static export: nothing re-downloads them,
# because Climate Data Online has no documented API. So the bom_* series are
# frozen at whatever date those files were downloaded, and only the SILO feed
# keeps the site current. The default is therefore the live series, falling
# back to bom_raw when SILO is unavailable.
#
# Using SILO for the recent era costs very little accuracy. Over 2011 onward,
# where every SILO value at 070014 is interpolated, it reproduces the real
# 070351 observations to within:
#     Tmax  -0.155 C mean difference, r=0.9996, 0.2% of days off by >1 C
#     Tmin  +0.136 C mean difference, r=0.9963, 4.7% of days off by >1 C
#     Rain  +0.003 mm mean difference, r=0.9977
# Season degree-day totals for 2012-2026 come out at 1756 against the Bureau's
# 1763, a difference of 0.38%, well inside the 2.2% station-splice artefact.
# The interpolation is largely driven by the AWS a kilometre away.
SERIES_DEFAULT = "silo_patched"
OUT_JSON = "site/data/seasons.json"
OUT_DAILY = "site/data/daily.csv.gz"

# The SILO observations-only series is published only if at least this
# fraction of days carry a Bureau observation. Below it the series is mostly
# holes, and with gap filling capped the curves would simply stop, which is
# worse than not offering the series at all.
SILO_OBSERVED_MIN_COVERAGE = 0.95
