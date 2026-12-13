# Canberra District Vintage Monitor

Accumulated growing degree days and rainfall for the current vintage at
Canberra Airport, plotted against any vintage back to 1976, rebuilt daily.

A static site. There is no server, no database and no backend process: a
scheduled job rebuilds one JSON file from the raw record, and the page reads it.

```
pipeline/
  config.py              every definitional choice, in one file
  build.py               splice -> gap fill -> degree days -> seasons.json
  sources/bom_csv.py     Bureau Climate Data Online exports (committed)
  sources/silo.py        SILO point-data API (fetched nightly)
data/
  raw/                   the six Bureau CSVs; committed, never regenerated
  silo_070014.csv        SILO record per station; a trailing window is
  silo_070351.csv        refreshed nightly and committed back
site/
  index.html             the whole front end
  data/                  build output, gitignored, copied to the web directory
deploy.sh                build, then publish to the web directory
```

## Two directories, and why

| | What it is | Where |
|---|---|---|
| **Source** | This repository. Code and raw Bureau CSVs. The build writes into `site/data/`. | wherever you unpacked it |
| **Dest** | The directory Apache serves. Receives a copy of `site/`, nothing else. | `~/public_html/WEATHER` |

Nothing is ever built directly into Dest. A build that fails halfway would
otherwise leave a truncated `seasons.json` being served. `deploy.sh` builds in
Source and copies only after the build succeeds.

## Quick start

```bash
pip install -r requirements.txt
python -m pipeline.build --no-silo      # build from the committed BoM CSVs
python -m http.server --directory site  # then open http://localhost:8000
```

`python -m http.server` is a local preview only. It is not part of deploying to
a real web server, which already does that job.

Opening `site/index.html` directly through `file://` will not work: the browser
blocks the `fetch` of the dataset. It has to be served over HTTP.

To include the SILO data sources, set your email address first, because SILO
takes one as its `username` parameter:

```bash
export SILO_USERNAME="you@example.com"
python -m pipeline.build --silo-full    # one-off: pull the whole record
python -m pipeline.build                # thereafter: trailing window only
```

## Definitions

Everything below lives in `pipeline/config.py` and is reported in the "Method"
panel at the bottom of the page. If a number looks wrong, start there.

**Degree days.** The Winkler index with a base of 10 °C:

```
dd = max(0, (Tmax + Tmin) / 2 - 10)
```

counted only within the growing window, **1 September to 30 May inclusive**.
Days outside the window contribute zero, so the accumulation curve is flat
until 1 September and flat again after 30 May. Reference: Amerine, M.A. and
Winkler, A.J. (1944), "Composition and quality of musts and wines of California
grapes", *Hilgardia* 15:493–675.

Note that the conventional Winkler window in the southern hemisphere is
1 October to 30 April. This one is 60 days wider, so these totals are not
strictly comparable with published Winkler figures. The difference is smaller
than it looks: over 1976–2026 the mean is **1678 °C·days** on this window
against **1611** on the conventional one, because September and May sit close
enough to the 10 °C base in Canberra that the extra 60 days add little. Both
put the airport in Winkler Region III.

**Seasons.** A season runs **1 July to 30 June** and is labelled by the calendar
year of its 30 June, matching Australian vintage convention: 1 July 2026 to
30 June 2027 is vintage 2027. Both curves are plotted across the whole season
however early in it the current vintage is.

**The season axis.** Every season is laid on one 366-slot axis keyed by
`(month, day)`, so 15 December is compared against 15 December rather than
against whatever ordinal day it happened to fall on. In a non-leap season the
29 February slot carries the running total forward unchanged.

**Similarity.** Distance is measured on the accumulated value at the chosen
date, which is what "closest year to this year's value on this day" means.
Degree days and millimetres cannot be added, so the 50/50 mode divides each
gap by the across-vintage standard deviation of that quantity *at that same
date* before averaging the two with equal weight.

## Stations, and the splice

| Station | Name | Period | Position |
|---|---|---|---|
| 070014 | Canberra Airport Comparison | 1939-01-01 to 2010-12-01 | −35.30, 149.20, 578 m |
| 070351 | Canberra Airport | 2008-01-01 to present | −35.31, 149.20, 577 m |

Spliced at **2009-01-01**. Not at the start of 070351's record: that station is
roughly three-quarters empty through 2008 (266 of 366 days null for rainfall).
Measured missing days over seasons 1976 onward, by splice date:

| Splice | Missing rainfall days |
|---|---|
| 2008-01-01 | 279 |
| 2010-12-02 | 23 |
| **2009-01-01** | **13** |

### The two sites do not read alike

Over the 2009–2010 overlap, with both stations reporting:

| | n | mean difference | median | sd | r |
|---|---|---|---|---|---|
| Tmax | 798 | **+0.201 °C** | +0.200 | 0.369 | 0.9987 |
| Tmin | 792 | **−0.519 °C** | −0.500 | 0.466 | 0.9969 |
| Rain | 790 | +0.049 mm | 0.000 | 0.725 | 0.9923 |

(070351 minus 070014.) Warmer by day and colder by night is the signature of a
different screen exposure, not noise. The net effect on mean temperature is
−0.159 °C, which over a 272-day window in which 85% of days clear the base is a
step of about **37 degree days per season, 2.2% of the mean**, applied
discontinuously at the splice.

For scale, mean degree days are 1628 over 1976–2008 and 1760 over 2009–2026, a
difference of +132. The artefact runs opposite to that trend and is about 28%
of its size, so correcting it widens the warming rather than narrowing it.

Rainfall is left unadjusted: a +0.049 mm/day difference with a median of zero
is not distinguishable from noise over 790 days.

## Data sources

Selectable on the page. Colour and definitions are identical across them; only
the underlying daily record changes.

| Key | What it is |
|---|---|
| `bom_raw` | Bureau observations, spliced at 2009, unadjusted. The default, and the specification as written. |
| `bom_homogenised` | The same, with pre-splice temperatures shifted onto the 070351 scale by per-calendar-month offsets from the overlap. Removes the step above. |
| `silo_patched` | Both stations via SILO, spliced at the same date, with any day the Bureau did not observe replaced by SILO's interpolation. No missing days at all. |
| `silo_observed` | The same request with every interpolated value discarded, then gap-filled by the rules below. Should track `bom_raw` closely; a divergence means the two disagree about what was observed. |

The last two appear only when `SILO_USERNAME` is set and the fetch succeeds.
The build degrades to the first two rather than failing.

### Why SILO carries both views

SILO point data attaches a **source code to every value**, so one request
serves both the observed and patched views:

| Code | Meaning |
|---|---|
| 0 | Official observation as supplied by the Bureau of Meteorology |
| 1 | Observation from a composite station |
| 13, 15 | Deaccumulated rainfall |
| 23 | Nearby station, data from BoM |
| 25 | Interpolated from daily observations |
| 35 | Interpolated by an anomaly method |
| 75 | Interpolated from long-term averages |

Codes 0 and 1 count as observed (`SILO_OBSERVED_CODES` in `config.py`).

### Why the SILO feed requests two stations

Because asking for one is a trap. A Patched Point request returns a value for
every day you ask for, whether or not the station was operating. Asking SILO
for 070014 across 1975 to today returns 18,794 rows with **only 68.8% carrying
source code 0**: the station closed in December 2010, and every day since is
interpolated. The longest unbroken run of non-observations is **5,857 days**.

So the SILO feed splices 070014 and 070351 at the same date as the Bureau path,
which gives real observations across the whole record and leaves SILO's
interpolation to do what it is for, filling the occasional missing day.

SILO began in 1996 as a Queensland Government and Bureau collaboration and is
now run by the Climate Projections and Services team in Queensland Treasury. It
is downstream of the Bureau's ADAM archive, so it is a convenience layer rather
than a primary source. `sources/` is one module per source behind a single
`fetch` interface, so replacing it is a new module and nothing else.

Method: Jeffrey, S.J., Carter, J.O., Moodie, K.B. and Beswick, A.R. (2001),
"Using spatial interpolation to construct a comprehensive archive of Australian
climate data", *Environmental Modelling and Software* 16(4):309–330,
doi:10.1016/S1364-8152(01)00008-1. Licensed CC BY 4.0.

SILO explicitly advises against its data for climate-change detection, because
instrument and station-relocation effects can swamp the signal. That caveat
does not bear on vintage comparison, but it does bear on reading a warming
trend off these charts.

## Missing days

Over seasons 1976 onward, spliced at 2009: **15 maximum-temperature, 13
minimum-temperature and 13 rainfall days missing out of 18,794**. The longest
consecutive run is one day for Tmax, two for Tmin, three for rain.

- **Temperature** (`GAPFILL_TEMP = "bracket_mean"`): a run of missing days is
  filled with the mean of the values bounding it. A run touching either end of
  the record is left missing rather than extrapolated.
- **Rainfall** (`GAPFILL_RAIN = "zero"`): filled with zero. Averaging across a
  gap invents rain during what are usually dry spells. Set to `"bracket_mean"`
  to use the temperature rule instead; with gaps this short either choice moves
  a season total by a few millimetres.
- **Both rules stop at `MAX_GAPFILL_RUN_DAYS = 7`.** A run longer than that is
  left missing and the accumulation curve stops there. A rule written for a
  three-day gap produces a flat line of invented weather if it is ever handed
  a long one, and a curve that stops is honest where a curve that continues is
  not. No gap in the Bureau record comes close to the limit; it exists to
  catch a data source with a real hole in it, which is exactly what a
  single-station SILO request turns out to be.

Every filled value is flagged in `site/data/daily.csv.gz`, alongside a flag for
whether a value was adjusted by homogenisation.

## Deployment A: your own server with Apache

Unpack the repository anywhere you keep software. Nothing depends on the path:
`deploy.sh` works out where it lives from its own location.

```sh
cd ~/weather/canberra-vintage
chmod +x deploy.sh
./deploy.sh
```

That builds the dataset and copies `site/` into `$HOME/public_html/WEATHER`,
creating it if needed. To publish somewhere else:

```sh
WEATHER_DEST=/some/other/dir ./deploy.sh
```

Then a crontab entry. `MAILTO` matters more than it looks: without it a failed
nightly build is silent, and the site quietly stops updating while still
looking perfectly fine.

```cron
MAILTO=you@example.com
SILO_USERNAME=you@example.com
23 6 * * *  /home/you/weather/canberra-vintage/deploy.sh >> /home/you/log/vintage.log 2>&1
```

06:23 local is after SILO's "to yesterday" cutoff, and off the hour so it is
not competing with everything else that fires at :00.

### If public_html is a symlink

`deploy.sh` runs `readlink -f` on `$HOME/public_html` before copying, for two
reasons. On some hosts rsync will not traverse a symlinked destination and
fails with `Too many levels of symbolic links` even though the path resolves
perfectly for `cd` and `namei`. And resolving at run time means the script
follows the real directory if your web volume is ever migrated, which a
hardcoded path would not.

If Apache returns 403 with nothing obviously wrong on disk, check whether its
config uses `Options SymLinksIfOwnerMatch` rather than `FollowSymLinks`. The
former refuses a symlink whose owner differs from the target's, which is common
for a centrally provisioned `public_html`.

## Deployment B: GitHub Pages

1. Push to a **public** repository (free Actions minutes and free Pages):

   ```bash
   git init -b main && git add . && git commit -m "Canberra District vintage monitor"
   git remote add origin git@github.com:<you>/canberra-vintage.git
   git push -u origin main
   ```

2. Settings → Pages → Source: **GitHub Actions**.
3. Settings → Actions → General → Workflow permissions → **Read and write
   permissions**. New personal repositories default to read-only, and without
   this the job cannot commit the SILO history files. That step is marked
   `continue-on-error`, so a read-only token costs you the versioned history
   but still publishes the site.
4. Settings → Secrets and variables → Actions → new secret `SILO_USERNAME`,
   your email address. The build works without it, minus the SILO sources.
5. Actions → "Rebuild and publish" → Run workflow, ticking **silo_full** once
   to pull the full SILO record. Every later run refreshes a 60-day trailing
   window.

The job runs at 20:00 UTC daily, rebuilds the whole dataset from scratch,
commits `data/silo_*.csv` if they changed, and deploys `site/` to Pages.

Two notes on the schedule. GitHub disables scheduled workflows after 60 days of
repository inactivity and emails the owner first, so you will hear about it
either way; whether the job's own bot commits count as activity is not
something the documentation makes clear. And Actions cron is best effort, so a
run can slip by up to an hour.

There is no recursion risk from the job committing to its own repository, even
though the workflow also triggers on push: a push made with the `GITHUB_TOKEN`
does not start another workflow run.

Both deployments can run at once off the same tree. They do not interact; the
only duplication is two SILO fetches a day.

### Why a full rebuild every night

The trailing window exists because the Bureau revises recent maximum and
minimum temperatures, so appending yesterday alone would freeze provisional
values. Everything downstream of the raw record is then recomputed from
scratch, which at ~32,000 daily rows costs milliseconds and removes the class
of bug where an incremental update drifts from what a full rebuild would give.

## Licence and attribution

Observations: Bureau of Meteorology, Climate Data Online. SILO: Queensland
Government, CC BY 4.0.
