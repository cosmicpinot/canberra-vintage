# Canberra District Vintage Monitor — project notes

Working notes for Brian Schmidt (Maipenrai Vineyard, Murrumbateman) and Claude.
Read this before changing anything.

- **Repo** `github.com/cosmicpinot/canberra-vintage`
- **Live site** `https://cosmicpinot.github.io/canberra-vintage/`
- **Local clone** `~/ASTRPYTHON/weather/canberra-vintage`
- **Deploy** GitHub Actions `Rebuild and publish` → GitHub Pages, on push, on
  schedule, and on manual dispatch.

---

## Start of every session: confirm what is actually deployed

The deployment is only ever changed through this conversation. If that stops
being true, **the live site is the authority, not any local copy.**

1. **Check the clone is current before editing a single line.**
   ```
   git fetch && git log -1 --oneline && git log -1 --oneline origin/main
   git rev-list --count HEAD..origin/main      # must be 0
   ```
   On 2026-12-20 a container clone sitting **13 commits behind** was edited and
   nearly shipped. The patch would have silently reverted the placeholder trim,
   the schedule fix and a `KeyError` fix. The tell was a diffstat four times
   larger than the edit. **Always compare the diffstat against the size of the
   change you meant to make.**

2. **Read the deployed state, not a local build.**
   ```
   https://cosmicpinot.github.io/canberra-vintage/data/seasons.json
   → meta.generated_utc, meta.series.silo_patched.last_data_date
   ```

3. `site/data/seasons.json` and `site/data/daily.csv.gz` are **gitignored build
   outputs**. They are not in the repo. Rebuild with `python -m pipeline.build`,
   which needs `SILO_USERNAME` set or it falls back to the committed history.

---

## Locked definitions

Every one of these was decided deliberately. Do not change without asking.

| Thing | Value | Why |
|---|---|---|
| Degree days | Winkler, `max(0, (Tmax+Tmin)/2 − 10)` | Amerine & Winkler (1944), *Hilgardia* 15:493–675 |
| Growing window | 1 Sep – 30 May inclusive | Brian's definition; value carries flat after 30 May |
| Season | 1 Jul – 30 Jun, labelled by the **June** year | 1 Jul 2026–30 Jun 2027 = vintage 2027 |
| First season | 1976 | First vintage of interest |
| Stations | 070014 → 070351, spliced **2009-01-01** | 070351 is ~73% empty in 2008; 13 missing days at 2009-01-01 vs 279 at 2008-01-01 |
| Gap fill | Mean of the bracketing days, runs **≤ 7 days** only | Longer gaps stay missing |
| Climatology | Trailing **30** complete seasons | Record warms +5.26 DD/yr; a full-record band puts ~half of recent vintages outside it |
| Sigma softening | `sd + 1.0` in track distances | Keeps early September, where sd is a fraction of a degree day, from dominating |
| Axes | DD 0–2000, rain 0–1000, clipping allowed | Fixed so the chart does not rescale under the reader |

**Station step, measured over the 2009–2010 overlap:** Tmax **+0.201 °C**,
Tmin **−0.519 °C**, net mean-temperature effect −0.159 °C ≈ **37 DD/season**, or
about 2.2%. It runs *opposite* to the warming trend, so the homogenised series
matters.

---

## Data sources

**SILO is the only live source.** The BoM CSVs in `data/raw/` are a static
export and never refresh; their series are labelled "(static export)" and freeze
at their download date.

- SILO serves **station 070014 only**. 070351 is not in the Patched Point
  Dataset ("Invalid station number"). Verified against real 070351 observations
  from 2011 on: Tmax within 0.155 °C (r 0.9996), Tmin within 0.136 °C (r 0.9963),
  season DD within **0.38%**.
- The SILO email lives **only** in the `SILO_USERNAME` repository secret.
  `pipeline/sources/silo.py` logs the station and date range but **never the
  request URL**, so it cannot leak into Actions logs. Keep it that way.
- **SILO publishes its newest day as a long-term-average placeholder**
  (`tmax_source == 75`) and revises it later. One observed case: 13 Dec 2026 was
  published as 25.9 °C and revised to **38.2 °C** the next day, a 12.3 °C
  revision worth ~6 DD. `trim_trailing_lta()` drops those trailing rows, so the
  site always sits **one day behind SILO's nominal latest date**. This is correct
  behaviour, not staleness.

---

## GitHub Actions scheduling

Scheduled runs **did not fire at all** for the first two days. Causes ruled out:
workflow on the default branch (yes), auto-disabled for inactivity (repo was two
days old), fork suppression (not a fork), bad cron (valid five-field).

**What fixed it:** one manual `workflow_dispatch`. This is a documented
registration gap for cron in brand-new repositories. Runs then began, but fire
**hours away from their slot** — observed 02:47 UTC firing at 08:57 UTC. Treat
the schedule as "about daily", never as a clock.

Current schedule: `23 19 * * *` and `47 2 * * *`. Deliberately off the hour;
GitHub drops queued scheduled runs under load and the top of the hour is the
worst time.

Fallback if it degrades: trigger from `mysteron.anu.edu.au`, whose cron is
reliable. `deploy.sh` is already written and path-independent.

---

## Similar-vintage ranking

Five buttons in two groups.

- **Closest today** (DD, Rain): absolute gap in the accumulated value at the
  selected date alone.
- **Closest by track** (DD, Rain, Both): standardised Euclidean distance between
  the two accumulation curves over every slot to that date,
  `Σ [(past − current) / (sd + 1)]²`. **Both** divides each sum by its median
  across vintages before adding.

**This is not a χ² and carries no significance.** Consecutive points on an
accumulation curve have lag-1 correlation of **0.90 (DD) and 0.92 (rain)**, so
103 slots carry roughly **5 independent pieces of information**. It ranks; it
does not test. Never attach a p-value.

Median normalising improves the balance but does not equalise it: Spearman of
Both against DD is **0.82**, against rain **0.39**. Dividing by each sum's
interquartile range instead of its median would get closer to equal. Not done.

---

## Behaviours that look like bugs and are not

- **The site is a day behind SILO.** The placeholder trim. See above.
- **Before 1 September, degree-day rankings show a message, not a list.** No
  vintage has accrued a degree day, so all scores tie and the ranking would be an
  arbitrary list in year order. The page detects the tie and says so.
- **"Closest by track" can top-pick a year that looks wrong today.** 1982 led on
  2026-12-19 while sitting 124 DD below the current vintage, because its whole
  path matched. That is what track similarity is for.
- **Scheduled runs produce no commit when SILO's data has not changed.** The
  deploy still runs. Judge by `meta.generated_utc`, not the commit log.

---

## Settled — do not "fix"

- **Two baselines on one page, deliberately.** The stat tiles report against the
  full 51-year mean; the chart band is the 1997–2026 normal. The tile answers
  "against the whole record", the band answers "against the current climate".
  Decided 2026-12-19. Leave it.

## Open items

- Interquartile instead of median normalising for **Both**.
- A mean line inside the band, as well as the shaded range.
- Per-site elevation correction, and adding Maipenrai / Murrumbateman / Wamboin
  as their own sites.

## Reference: district comparison, 2027 season to 13 Dec 2026

Raw SILO grid, then lapse-corrected to sea level at 0.65 °C/100 m applied to
mean temperature *before* the base-10 cut. Ranking robust across 5.0–6.5 °C/km.
One-off analysis, **not part of the site**.

| Site | Elevation (SRTM 30 m) | Raw DD | Lapse-corrected |
|---|---|---|---|
| Brindabella Hills | 535 m | 623 | 589 |
| Clonakilla | 609 m | 561 | 568 |
| Canberra Airport | 576 m | 557 | 557 (observed) |
| Lerida Estate | 704 m | 538 | 532 |
| Maipenrai | 756 m | 472 | 496 |
| Lark Hill | 846 m | 486 | 445 |

SILO's grid-cell elevations are cell means and differ from the point values:
Lark Hill 773 vs 846 m, Brindabella 484 vs 535 m, Maipenrai 796 vs 756 m. Use
SRTM point elevations, which reproduce Canberra Airport to 1 m.
