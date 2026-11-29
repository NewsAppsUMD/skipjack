# Forecast against the unofficial result: design

Date: 2026-11-29

## Goal

The 2026 general election's unofficial count is complete. Add a comparison of the turnout
forecast with what happened, to the knitted report (`docs/turnout-model-2026.html` and `.md`)
and to the site's `/turnout/forecast/` page.

## Constraints

- The forecast is the one committed on November 3. `01_build_inputs.R` and `04_forecast.R` read
  the daily snapshots from `skipjack.db`, so running `make turnout-model` now would rebuild the
  forecast with post-election mail data. The comparison reads the forecast CSVs as committed and
  never rewrites one.
- The site only shows what a model run wrote. The comparison is therefore computed once, in R,
  and written as CSVs that both the report and `forecast.py` read.
- The actual counts are unofficial. Every output carries the as-of date of the count it used,
  and the prose says unofficial until the board certifies.
- `skipjack.db` must hold the latest snapshot: run `make build-db` first.

## Scope

In: statewide and county ballots and rates; the two inputs the forecast itself projected (final
mail ballots, election-day same-day registration).

Out: the party mix, and the mode split beyond the mail projection. The board has not published
election-day ballots by party; the party mix can be added from the official turnout report.

## `scripts/turnout_model/05_compare.R`

Reads from `data/turnout_model/gg26/`: `forecast_statewide.csv`, `forecast_county.csv`,
`mode_split.csv`, `same_day_registration.csv`. Reads from `skipjack.db`, GG26 only:
`election-night` county `cards-cast` and `eligible` at the latest `as_of`; `sent-returned`
county `received` and `accepted` (category ALL, party ALL) at the latest `as_of`; `same-day`
county `new-election-day` at the latest `as_of`.

Writes, each with provenance (actual as-of dates, the forecast's run date, `unofficial: true`):

- `comparison_statewide.csv`, one row per scenario (low, central, high): forecast ballots, q05,
  q95, forecast rate on active; actual ballots, the board's eligible count, actual rate; error
  in ballots (forecast minus actual), in percent of actual and in points of rate;
  `within_interval`. Plus columns repeated on each row: `within_headline_range` and `position`,
  (actual - low mean) / (high mean - low mean), with `position_central` beside it.
- `comparison_county.csv`, one row per county: the forecast's active, the board's eligible,
  low/central/high ballots and central rate, actual ballots and rate, error in ballots, percent
  and points, `within_low_high` (actual between low's q05 and high's q95), the county's GG22 and
  GG18 actual rates, and the error in points of each used as a naive forecast. The `Maryland`
  row is the statewide total, as `county = Maryland` is in every other model file. The county
  error summary (the unweighted mean absolute error in points for central and for the two naive
  baselines, and the count of counties inside low-high) is on `comparison_statewide.csv`,
  repeated on each row.
- `comparison_inputs.csv`, one row per county plus `Maryland`: projected mail (`mode_split.csv`
  `mail`), mail received and accepted, error; projected election-day same-day registrants and
  the actual count, error.

Invariants, by `stopifnot`: 24 counties in every source; county actuals sum to the statewide
actual; the forecast's provenance run date is before 2026-11-04; no forecast file is written.

## Make and docs

`make turnout-compare` runs 05 and knits the report. The `turnout-model` comment in the
Makefile and the model README say not to rerun it after election day, and the README documents
05 and its outputs.

## Report

`report.Rmd` gains "How the forecast did" after "The forecast in one table", evaluated only when
`comparison_statewide.csv` exists: a statewide table, a county table sorted by absolute miss in
points, the projected inputs, and prose generated from the CSVs. The `.md` summary gains a
paragraph under the same condition.

## Site

`forecast.build_forecast` returns `comparison` (`None` when `comparison_statewide.csv` is
absent): statewide rows, flags and position; counties with errors; the county error summary;
the inputs; the as-of date. The forecast template shows the section first when present. The new
CSVs appear in the downloads list, which already globs the directory.

## Testing

Python test-first: `tests/test_forecast.py` for `comparison` present and absent, and the page
test for the section's rendering. R checks its invariants at run time; the knit is the report's
test.
