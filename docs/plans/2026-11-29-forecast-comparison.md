# Forecast Comparison Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Compare the November 3 turnout forecast with the unofficial 2026 general result, in the knitted report and on the site's `/turnout/forecast/` page.

**Architecture:** A new R script, `05_compare.R`, reads the committed forecast CSVs and the unofficial GG26 counts in `skipjack.db` and writes three comparison CSVs with provenance. `report.Rmd` and `src/skipjack/web/forecast.py` both read those CSVs; neither recomputes anything. Design: `docs/plans/2026-11-29-forecast-comparison-design.md`.

**Tech Stack:** R (dplyr, tidyr, readr, jsonlite, DBI/RSQLite via renv in `scripts/turnout_model`), R Markdown, Python 3 (FastAPI, Jinja2, pytest via `uv run`).

**Ground rules for every task**

- Work on `main`. Commit messages are lowercase prose sentences ("turnout model: compare the forecast with the unofficial result"), ending with the line `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.
- Never run `make turnout-model`, `01_build_inputs.R` or `04_forecast.R`: they read post-election snapshots and would overwrite the forecast. `git status` must never show a changed `forecast_*.csv`, `mode_split.csv`, `level_rule*.csv`, `early_vote_check.csv`, `same_day_registration.csv` or `indices.csv`.
- `src/skipjack/web/routes/home.py` and `src/skipjack/web/summary.py` have uncommitted formatter changes that are not part of this work. Do not stage them (`git add` named files only).
- `skipjack.db` already holds the November 29 snapshot. Expected figures: 2,290,671 ballots cast of 4,293,322 eligible (53.35%); central forecast 2,330,865; mail received 509,777 (as of 2026-11-22) against 560,543 projected; 17,334 election-day same-day registrants against 17,835.9 projected.
- One deviation from the design doc: the county error summary (mean absolute errors, count of counties inside the range) lives in `comparison_statewide.csv` as repeated columns, and the `Maryland` row of `comparison_county.csv` holds the statewide totals, as `county = Maryland` does in every other model file.

---

### Task 1: `05_compare.R`, its outputs, the make target and the docs

**Files:**
- Create: `scripts/turnout_model/05_compare.R`
- Create (by running it): `data/turnout_model/gg26/comparison_{statewide,county,inputs}.csv` and their `_provenance.json`
- Modify: `Makefile` (`.PHONY` line; new target after `turnout-model`)
- Modify: `scripts/turnout_model/README.md`, `README.md`, `docs/plans/2026-11-29-forecast-comparison-design.md` (the deviation above)

**Step 1: Write the script**

```r
# Compare the GG26 forecast with the board's unofficial count.
#
#   Rscript scripts/turnout_model/05_compare.R     (from the repo root, after make build-db)
#
# Reads the forecast as committed (forecast_statewide.csv, forecast_county.csv, mode_split.csv,
# same_day_registration.csv) and the latest unofficial GG26 counts in skipjack.db, and writes
# comparison_statewide.csv, comparison_county.csv and comparison_inputs.csv to
# data/turnout_model/gg26, each with provenance. It writes no forecast file. Errors are forecast
# minus actual. Forecast rates divide by the forecast's projected active registration; actual
# rates divide by the board's eligible count on its election-night report.

source("scripts/turnout_model/R/bootstrap.R")

OUT_DIR <- "data/turnout_model/gg26"
STATE <- "Maryland"
ELECTION_DAY <- as.Date("2026-11-03")
GENERATED_BY <- "scripts/turnout_model/05_compare.R"
SCENARIOS <- c("low", "central", "high")

read_out <- function(name) {
  readr::read_csv(file.path(OUT_DIR, name), show_col_types = FALSE, progress = FALSE)
}

# The latest county rows (category ALL, party ALL) of some measures in one GG26 turnout family.
latest_county <- function(con, family, measures) {
  sql <- sprintf("
    SELECT county, measure, value, as_of, source_id FROM turnout_counts
    WHERE election = 'GG26' AND family = '%1$s' AND geography = 'county'
      AND category = 'ALL' AND party = 'ALL' AND measure IN (%2$s)
      AND as_of = (SELECT MAX(as_of) FROM turnout_counts
                   WHERE election = 'GG26' AND family = '%1$s' AND geography = 'county')",
    family, paste0("'", measures, "'", collapse = ", "))
  d <- db_query(con, sql)
  check_counties(d$county, paste("GG26", family))
  stopifnot(nrow(d) == 24 * length(measures), length(unique(d$as_of)) == 1)
  d
}

wide <- function(d) {
  d |> select(county, measure, value) |> pivot_wider(names_from = measure, values_from = value)
}

# One column of forecast_county.csv for one scenario, renamed.
county_col <- function(fc, scenario, col, name) {
  d <- fc[fc$scenario == scenario, c("county", col)]
  check_counties(d$county, paste("forecast_county.csv", scenario))
  stats::setNames(d, c("county", name))
}

main <- function() {
  con <- db_connect()
  on.exit(DBI::dbDisconnect(con))

  p_sw <- jsonlite::fromJSON(file.path(OUT_DIR, "forecast_statewide_provenance.json"),
                             simplifyVector = FALSE)
  forecast_run <- as.Date(substr(p_sw$run_date, 1, 10))
  checks <- check(forecast_run <= ELECTION_DAY, "forecast_run_on_or_before_election_day",
                  paste("forecast_statewide.csv was run", forecast_run))

  # --- actuals ---------------------------------------------------------------------------
  en <- latest_county(con, "election-night",
                      c("cards-cast", "eligible", "precincts-reported", "precincts-total"))
  mail <- latest_county(con, "sent-returned", c("received", "accepted"))
  sd <- latest_county(con, "same-day", "new-election-day")
  status <- db_query(con, "
    SELECT county, ev, en, mib1, prov, mib2 FROM results_unofficial_status
    WHERE election = 'GG26' AND snapshot = (SELECT MAX(snapshot) FROM results_unofficial_status
                                            WHERE election = 'GG26')")
  incomplete <- sort(status$county[rowSums(status[, c("ev", "en", "mib1", "prov", "mib2")] != "complete") > 0])

  act <- wide(en) |>
    transmute(county, actual_ballots = `cards-cast`, actual_eligible = eligible,
              precincts_reported = `precincts-reported`, precincts_total = `precincts-total`)
  checks <- c(checks,
              check(act$precincts_reported == act$precincts_total, "every_precinct_reported"),
              check(act$actual_ballots > 0 & act$actual_ballots < act$actual_eligible,
                    "actual_ballots_between_zero_and_eligible"))
  a_b <- sum(act$actual_ballots)
  a_e <- sum(act$actual_eligible)
  a_r <- a_b / a_e
  as_of <- unique(en$as_of)

  # --- statewide -------------------------------------------------------------------------
  sw <- read_out("forecast_statewide.csv")
  sv <- function(s, m, stat = "mean") {
    v <- sw[[stat]][sw$scenario == s & sw$measure == m]
    if (length(v) != 1) stop("forecast_statewide.csv has no single row for ", s, " / ", m)
    v
  }
  col <- function(m, stat = "mean") unname(vapply(SCENARIOS, function(s) sv(s, m, stat), numeric(1)))
  lo <- sv("low", "ballots")
  hi <- sv("high", "ballots")
  statewide <- tibble::tibble(
    scenario = SCENARIOS,
    forecast_ballots = col("ballots"),
    forecast_q05 = col("ballots", "q05"),
    forecast_q95 = col("ballots", "q95"),
    forecast_rate_active = col("rate_active"),
    actual_ballots = a_b,
    actual_eligible = a_e,
    actual_rate = round(a_r, 6)
  ) |>
    mutate(
      error_ballots = forecast_ballots - actual_ballots,
      error_pct = round(100 * error_ballots / actual_ballots, 3),
      error_pts = round(100 * (forecast_rate_active - a_r), 3),
      within_interval = actual_ballots >= forecast_q05 & actual_ballots <= forecast_q95,
      within_headline_range = a_b >= sv("headline_range", "ballots", "q05") &
        a_b <= sv("headline_range", "ballots", "q95"),
      position = round((a_b - lo) / (hi - lo), 4),
      position_central = round((sv("central", "ballots") - lo) / (hi - lo), 4)
    )

  # --- counties --------------------------------------------------------------------------
  fc <- read_out("forecast_county.csv")
  county <- county_col(fc, "central", "active", "active_forecast") |>
    inner_join(county_col(fc, "low", "ballots_mean", "ballots_low"), by = "county") |>
    inner_join(county_col(fc, "central", "ballots_mean", "ballots_central"), by = "county") |>
    inner_join(county_col(fc, "high", "ballots_mean", "ballots_high"), by = "county") |>
    inner_join(county_col(fc, "low", "ballots_q05", "range_low"), by = "county") |>
    inner_join(county_col(fc, "high", "ballots_q95", "range_high"), by = "county") |>
    inner_join(county_col(fc, "central", "rate_active_mean", "rate_central"), by = "county") |>
    inner_join(county_col(fc, "actual_GG22", "rate_active_mean", "rate_gg22"), by = "county") |>
    inner_join(county_col(fc, "actual_GG18", "rate_active_mean", "rate_gg18"), by = "county") |>
    inner_join(select(act, county, actual_ballots, actual_eligible), by = "county") |>
    mutate(
      actual_rate = actual_ballots / actual_eligible,
      error_ballots = ballots_central - actual_ballots,
      error_pct = round(100 * error_ballots / actual_ballots, 3),
      error_pts = round(100 * (rate_central - actual_rate), 3),
      error_pts_gg22 = round(100 * (rate_gg22 - actual_rate), 3),
      error_pts_gg18 = round(100 * (rate_gg18 - actual_rate), 3),
      within_low_high = actual_ballots >= range_low & actual_ballots <= range_high,
      actual_rate = round(actual_rate, 6)
    ) |>
    arrange(county)
  stopifnot(nrow(county) == 24, !anyNA(county))
  checks <- c(checks, check(sum(county$actual_ballots) == a_b, "county_actuals_sum_to_statewide"))

  statewide <- statewide |>
    mutate(
      county_mae_pts = round(mean(abs(county$error_pts)), 3),
      county_mae_pts_gg22 = round(mean(abs(county$error_pts_gg22)), 3),
      county_mae_pts_gg18 = round(mean(abs(county$error_pts_gg18)), 3),
      counties_within_low_high = sum(county$within_low_high),
      actual_as_of = as_of
    )

  cen <- statewide[statewide$scenario == "central", ]
  state_row <- tibble::tibble(
    county = STATE,
    active_forecast = sum(county$active_forecast),
    ballots_low = lo, ballots_central = cen$forecast_ballots, ballots_high = hi,
    range_low = sv("headline_range", "ballots", "q05"),
    range_high = sv("headline_range", "ballots", "q95"),
    rate_central = cen$forecast_rate_active,
    rate_gg22 = sv("actual_GG22", "rate_active"), rate_gg18 = sv("actual_GG18", "rate_active"),
    actual_ballots = a_b, actual_eligible = a_e, actual_rate = round(a_r, 6),
    error_ballots = cen$error_ballots, error_pct = cen$error_pct, error_pts = cen$error_pts,
    error_pts_gg22 = round(100 * (sv("actual_GG22", "rate_active") - a_r), 3),
    error_pts_gg18 = round(100 * (sv("actual_GG18", "rate_active") - a_r), 3),
    within_low_high = cen$within_headline_range
  )
  county_out <- bind_rows(county, state_row[names(county)]) |> mutate(actual_as_of = as_of)

  # --- the inputs the forecast projected ---------------------------------------------------
  ms <- read_out("mode_split.csv") |>
    select(county, mail_projected = mail, mail_received_at_forecast = mail_received)
  sdr <- read_out("same_day_registration.csv") |>
    select(county, sdr_ed_projected = new26_ed_projected)
  mail_w <- wide(mail) |> rename(mail_received = received, mail_accepted = accepted)
  sd_w <- wide(sd) |> rename(sdr_ed_actual = `new-election-day`)
  act_in <- inner_join(mail_w, sd_w, by = "county")
  act_in <- bind_rows(act_in, tibble::tibble(
    county = STATE, mail_received = sum(act_in$mail_received),
    mail_accepted = sum(act_in$mail_accepted), sdr_ed_actual = sum(act_in$sdr_ed_actual)))
  inputs <- ms |>
    inner_join(sdr, by = "county") |>
    inner_join(act_in, by = "county") |>
    mutate(
      mail_error = mail_projected - mail_received,
      mail_error_pct = round(100 * mail_error / mail_received, 3),
      sdr_ed_error = round(sdr_ed_projected - sdr_ed_actual, 1),
      mail_as_of = unique(mail$as_of),
      same_day_as_of = unique(sd$as_of)
    ) |>
    select(county, mail_projected, mail_received_at_forecast, mail_received, mail_accepted,
           mail_error, mail_error_pct, sdr_ed_projected, sdr_ed_actual, sdr_ed_error,
           mail_as_of, same_day_as_of)
  inputs <- inputs[order(inputs$county == STATE, inputs$county), ]
  stopifnot(nrow(inputs) == 25, !anyNA(inputs))
  checks <- c(checks,
              check(inputs$mail_received >= inputs$mail_received_at_forecast,
                    "mail_received_not_below_the_forecast_day_count"),
              check(sum(inputs$sdr_ed_actual[inputs$county != STATE]) > 0,
                    "election_day_same_day_registrants_present"))

  # --- write -----------------------------------------------------------------------------
  extra <- list(
    unofficial = TRUE,
    forecast_run_date = p_sw$run_date,
    actual_as_of = list(election_night = as_of, sent_returned = unique(mail$as_of),
                        same_day = unique(sd$as_of)),
    canvass_incomplete = as.list(incomplete),
    error_definition = "forecast minus actual; error_pts in percentage points of the turnout rate, error_pct in percent of the actual count",
    denominators = "forecast rates divide by the forecast's projected active registration; actual rates divide by the board's eligible count on its election-night report"
  )
  srcs <- list(
    "data/turnout_model/gg26/forecast_statewide.csv, forecast_county.csv, mode_split.csv, same_day_registration.csv (as committed; not rewritten)",
    "skipjack.db turnout_counts, election GG26, county rows at each family's latest as_of: election-night (cards-cast, eligible), sent-returned (received, accepted), same-day (new-election-day)",
    "skipjack.db results_unofficial_status, latest GG26 snapshot (canvass_incomplete)"
  )
  out <- function(df, name, description, ids) {
    path <- file.path(OUT_DIR, name)
    write_input_csv(df, path)
    write_provenance(path, description, srcs, GENERATED_BY, source_ids = ids, checks = checks,
                     notes = "The actual counts are the board's unofficial figures and change until certification; rerun 05_compare.R after make build-db.",
                     extra = extra)
  }
  out(statewide, "comparison_statewide.csv",
      "The low, central and high forecasts of statewide ballots cast against the unofficial count: errors, whether the count fell inside each scenario's 90% interval and the headline range, its position between the low and high means (0 = low, 1 = high), and the counties' mean absolute error in points for the central forecast and for each county's 2022 and 2018 rate.",
      ids_of(en))
  out(county_out, "comparison_county.csv",
      "Each county's central forecast against the unofficial count, with the low and high forecasts, the county's 2022 and 2018 rates as naive forecasts, and within_low_high (the count between low's 5th and high's 95th percentile). county = Maryland is the statewide total.",
      ids_of(en))
  out(inputs, "comparison_inputs.csv",
      "The two inputs the forecast projected, against what happened: final mail ballots (mode_split.csv mail) against ballots received and accepted, and election-day same-day new registrants. county = Maryland is the statewide total.",
      ids_of(mail, sd))

  message(sprintf("actual %s of %s eligible (%.2f%%), as of %s", format(a_b, big.mark = ","),
                  format(a_e, big.mark = ","), 100 * a_r, as_of))
  message(sprintf("central %s: error %+d ballots (%+.2f%%), %+.2f points; position %.2f (central %.2f)",
                  format(cen$forecast_ballots, big.mark = ","), as.integer(cen$error_ballots),
                  cen$error_pct, cen$error_pts, cen$position, cen$position_central))
  message(sprintf("county MAE %.2f points (2022 rates %.2f, 2018 rates %.2f); %d of 24 inside low-high",
                  cen$county_mae_pts, cen$county_mae_pts_gg22, cen$county_mae_pts_gg18,
                  cen$counties_within_low_high))
  if (length(incomplete)) message("canvass not complete in: ", paste(incomplete, collapse = ", "))
}

main()
```

**Step 2: Run it**

Run: `Rscript scripts/turnout_model/05_compare.R`
Expected: three `message` lines beginning `actual 2,290,671 of 4,293,322 eligible (53.35%), as of 2026-11-29`, then `central 2,330,865: error +40194 ballots (+1.75%)`, and no error. If a check fails, read the message and fix the script, not the data. If `mode_split.csv`'s or `same_day_registration.csv`'s column names differ from the script's, read the CSV header and adjust.

**Step 3: Verify the outputs**

Run: `head -3 data/turnout_model/gg26/comparison_*.csv && git status --short`
Expected: three CSVs with the columns above; `comparison_county.csv` and `comparison_inputs.csv` each have 25 data rows ending in `Maryland`; `git status` shows only the six new files (plus the two unrelated modified Python files). Logicals print as `TRUE`/`FALSE`. Run the script a second time and confirm `git diff --stat` on the CSVs is empty apart from `run_date` in the JSON (determinism).

**Step 4: Make target**

In `Makefile`, add `turnout-compare` to `.PHONY`, add to the comment above `turnout-model` the line `# Do not run after election day: 01 and 04 read the daily snapshots and would overwrite the forecast. Use make turnout-compare.`, and after the `turnout-model` recipe add:

```make
# The GG26 forecast against the board's unofficial (later certified) count, then the report again;
# run make build-db first. Leaves the forecast files alone. Usage: make turnout-compare
turnout-compare:
	@if [ ! -x "$(PANDOC_DIR)/pandoc" ] && ! command -v pandoc >/dev/null 2>&1; then \
		echo "turnout-compare: pandoc not found in PANDOC_DIR ($(PANDOC_DIR)) or on PATH; run make turnout-compare PANDOC_DIR=/dir/with/pandoc" >&2; \
		exit 1; \
	fi
	Rscript scripts/turnout_model/05_compare.R
	RSTUDIO_PANDOC="$(PANDOC_DIR)" Rscript -e 'source("scripts/turnout_model/R/bootstrap.R"); rmarkdown::render("scripts/turnout_model/report.Rmd", output_dir = "docs", output_file = "turnout-model-2026.html", envir = new.env())'
```

Recipes are indented with tabs. Do not run `make turnout-compare` yet (the report section is Task 4); check with `make -n turnout-compare`.

**Step 5: Docs**

- `scripts/turnout_model/README.md`: under "Running", after the paragraph on rerunning 01 and 04, add a paragraph: after election day do not rerun 01 or 04 (they would rebuild the forecast from post-election snapshots); run `Rscript scripts/turnout_model/05_compare.R` after `make build-db`, or `make turnout-compare` to knit as well. Under "Scripts", add a `05_compare.R` bullet describing the three files, their columns in prose, the error sign (forecast minus actual), the two denominators, `county = Maryland`, and that the counts are unofficial until certification.
- `README.md`: a `make turnout-compare` row in the commands table after `make turnout-model`, and two sentences at the end of the "Turnout model" section.
- `docs/plans/2026-11-29-forecast-comparison-design.md`: in the `comparison_county.csv` bullet, say the `Maryland` row is the statewide total and the error summary columns are on `comparison_statewide.csv`.

**Step 6: Commit**

```bash
git add scripts/turnout_model/05_compare.R data/turnout_model/gg26/comparison_*.csv data/turnout_model/gg26/comparison_*_provenance.json Makefile README.md scripts/turnout_model/README.md docs/plans/2026-11-29-forecast-comparison-design.md
git commit   # "turnout model: compare the forecast with the unofficial result. ..."
```

---

### Task 2: `forecast.build_comparison`

**Files:**
- Modify: `src/skipjack/web/forecast.py`
- Test: `tests/test_forecast.py`

**Step 1: Write the failing tests** (append to `tests/test_forecast.py`; add `import json` at the top)

```python
def _write_comparison(d):
    """A two-county comparison in the shape 05_compare.R writes."""
    head = (
        "scenario,forecast_ballots,forecast_q05,forecast_q95,forecast_rate_active,actual_ballots,"
        "actual_eligible,actual_rate,error_ballots,error_pct,error_pts,within_interval,"
        "within_headline_range,position,position_central,county_mae_pts,county_mae_pts_gg22,"
        "county_mae_pts_gg18,counties_within_low_high,actual_as_of\n"
    )
    tail = "TRUE,0.4,0.6,1.5,2.5,4.5,2,2026-11-29\n"
    (d / "comparison_statewide.csv").write_text(
        head
        + "low,900,880,920,0.45,1000,2000,0.5,-100,-10,-5,FALSE," + tail
        + "central,1050,1030,1070,0.525,1000,2000,0.5,50,5,2.5,FALSE," + tail
        + "high,1150,1130,1170,0.575,1000,2000,0.5,150,15,7.5,FALSE," + tail
    )
    (d / "comparison_statewide_provenance.json").write_text(
        json.dumps({"canvass_incomplete": ["Kent"], "run_date": "2026-11-29T12:00:00+0000"})
    )
    (d / "comparison_county.csv").write_text(
        "county,active_forecast,ballots_low,ballots_central,ballots_high,range_low,range_high,"
        "rate_central,rate_gg22,rate_gg18,actual_ballots,actual_eligible,actual_rate,error_ballots,"
        "error_pct,error_pts,error_pts_gg22,error_pts_gg18,within_low_high,actual_as_of\n"
        "Kent,800,350,420,460,340,470,0.525,0.48,0.56,400,800,0.5,20,5,2.5,-2,6,TRUE,2026-11-29\n"
        "Talbot,1200,550,630,690,540,700,0.525,0.47,0.55,600,1200,0.5,30,5,2.5,-3,5,TRUE,2026-11-29\n"
        "Maryland,2000,900,1050,1150,880,1170,0.525,0.47,0.55,1000,2000,0.5,50,5,2.5,-3,5,TRUE,2026-11-29\n"
    )
    (d / "comparison_inputs.csv").write_text(
        "county,mail_projected,mail_received_at_forecast,mail_received,mail_accepted,mail_error,"
        "mail_error_pct,sdr_ed_projected,sdr_ed_actual,sdr_ed_error,mail_as_of,same_day_as_of\n"
        "Kent,110,70,100,99,10,10,5.5,5,0.5,2026-11-22,2026-11-03\n"
        "Maryland,330,200,300,297,30,10,16.5,15,1.5,2026-11-22,2026-11-03\n"
    )


def test_there_is_no_comparison_before_the_files_exist(tmp_path):
    assert forecast.build_comparison(tmp_path) is None


def test_the_comparison_reads_the_statewide_result(tmp_path):
    _write_comparison(tmp_path)
    c = forecast.build_comparison(tmp_path)
    assert c["as_of"] == "2026-11-29"
    assert c["incomplete"] == ["Kent"]
    assert c["actual"] == {"ballots": 1000, "eligible": 2000, "rate": 50.0}
    assert [s["key"] for s in c["scenarios"]] == ["low", "central", "high"]
    assert c["central"]["error_ballots"] == 50
    assert c["central"]["error_pct"] == 5
    assert c["central"]["error_pts"] == 2.5
    assert c["central"]["within_interval"] is False
    assert c["within_range"] is True
    assert (c["position"], c["position_central"]) == (40.0, 60.0)
    assert c["county_mae"] == {"model": 1.5, "gg22": 2.5, "gg18": 4.5}
    assert c["counties_within"] == 2


def test_the_comparison_lists_counties_without_the_state_row(tmp_path):
    _write_comparison(tmp_path)
    c = forecast.build_comparison(tmp_path)
    assert [x["county"] for x in c["counties"]] == ["Kent", "Talbot"]
    kent = c["counties"][0]
    assert kent["ballots_central"] == 420 and kent["actual_ballots"] == 400
    assert kent["rate_central"] == 52.5 and kent["actual_rate"] == 50.0
    assert kent["error_pts"] == 2.5 and kent["within"] is True


def test_the_comparison_reads_the_projected_inputs_statewide(tmp_path):
    _write_comparison(tmp_path)
    c = forecast.build_comparison(tmp_path)
    assert c["mail"] == {
        "projected": 330, "received": 300, "accepted": 297, "error": 30, "error_pct": 10,
        "as_of": "2026-11-22",
    }
    assert c["same_day"] == {"projected": 16.5, "actual": 15, "error": 1.5, "as_of": "2026-11-03"}


@needs_model
def test_the_forecast_carries_the_comparison_when_it_has_been_run():
    f = forecast.build_forecast()
    has = (forecast.MODEL_DIR / "comparison_statewide.csv").is_file()
    assert (f["comparison"] is not None) == has
    if has:
        c = f["comparison"]
        assert len(c["counties"]) == 24
        assert sum(x["actual_ballots"] for x in c["counties"]) == c["actual"]["ballots"]
        assert c["central"]["error_ballots"] == f["central"]["ballots"] - c["actual"]["ballots"]
```

**Step 2: Run to see them fail**

Run: `uv run pytest tests/test_forecast.py -q`
Expected: the five new tests fail with `AttributeError: module 'skipjack.web.forecast' has no attribute 'build_comparison'` (the last with `KeyError: 'comparison'`); the old tests pass.

**Step 3: Implement** in `src/skipjack/web/forecast.py`, above `build_forecast`:

```python
def build_comparison(model_dir: Path = MODEL_DIR) -> dict | None:
    """The forecast against the board's count, from 05_compare.R's files; None until it has run.
    Errors are forecast minus actual."""
    if not (model_dir / "comparison_statewide.csv").is_file():
        return None
    sw = {r["scenario"]: r for r in _rows("comparison_statewide.csv", model_dir)}
    provenance = json.loads(
        (model_dir / "comparison_statewide_provenance.json").read_text(encoding="utf-8")
    )
    c = sw["central"]
    scenarios = [
        {
            "key": s,
            "label": SCENARIO_LABELS[s],
            "ballots": _num(sw[s]["forecast_ballots"]),
            "rate": _pct(sw[s]["forecast_rate_active"]),
            "error_ballots": _num(sw[s]["error_ballots"]),
            "error_pct": _num(sw[s]["error_pct"]),
            "error_pts": _num(sw[s]["error_pts"]),
            "within_interval": sw[s]["within_interval"] == "TRUE",
        }
        for s in SCENARIOS
    ]
    counties = [
        {
            "county": r["county"],
            "ballots_central": _num(r["ballots_central"]),
            "actual_ballots": _num(r["actual_ballots"]),
            "rate_central": _pct(r["rate_central"]),
            "actual_rate": _pct(r["actual_rate"]),
            "error_ballots": _num(r["error_ballots"]),
            "error_pct": _num(r["error_pct"]),
            "error_pts": _num(r["error_pts"]),
            "within": r["within_low_high"] == "TRUE",
        }
        for r in _rows("comparison_county.csv", model_dir)
        if r["county"] != STATEWIDE
    ]
    inputs = next(r for r in _rows("comparison_inputs.csv", model_dir) if r["county"] == STATEWIDE)
    return {
        "as_of": c["actual_as_of"],
        "incomplete": list(provenance.get("canvass_incomplete") or []),
        "actual": {
            "ballots": _num(c["actual_ballots"]),
            "eligible": _num(c["actual_eligible"]),
            "rate": _pct(c["actual_rate"]),
        },
        "scenarios": scenarios,
        "central": scenarios[1],
        "within_range": c["within_headline_range"] == "TRUE",
        "position": _pct(c["position"]),
        "position_central": _pct(c["position_central"]),
        "county_mae": {
            "model": _num(c["county_mae_pts"]),
            "gg22": _num(c["county_mae_pts_gg22"]),
            "gg18": _num(c["county_mae_pts_gg18"]),
        },
        "counties_within": int(_num(c["counties_within_low_high"])),
        "counties": counties,
        "mail": {
            "projected": _num(inputs["mail_projected"]),
            "received": _num(inputs["mail_received"]),
            "accepted": _num(inputs["mail_accepted"]),
            "error": _num(inputs["mail_error"]),
            "error_pct": _num(inputs["mail_error_pct"]),
            "as_of": inputs["mail_as_of"],
        },
        "same_day": {
            "projected": _num(inputs["sdr_ed_projected"]),
            "actual": _num(inputs["sdr_ed_actual"]),
            "error": _num(inputs["sdr_ed_error"]),
            "as_of": inputs["same_day_as_of"],
        },
    }
```

and in `build_forecast`'s returned dict add `"comparison": build_comparison(model_dir),` after `"downloads": downloads,`. Update the module docstring's second paragraph to mention that the comparison files are read the same way.

`_pct` of `0.4` gives `40.00000000000001`-style floats in places; if an equality assertion fails on float noise, use `pytest.approx` in the test rather than rounding in the module.

**Step 4: Run to see them pass**

Run: `uv run pytest tests/test_forecast.py -q`
Expected: all pass.

**Step 5: Commit**

```bash
git add src/skipjack/web/forecast.py tests/test_forecast.py
git commit   # "site: the forecast page's data carries the comparison with the unofficial result"
```

---

### Task 3: The comparison section on the forecast page

**Files:**
- Modify: `src/skipjack/web/templates/turnout_forecast.html`
- Test: `tests/test_forecast.py`

**Step 1: Write the failing tests**

```python
@needs_model
def test_the_forecast_page_shows_the_comparison_when_it_has_been_run():
    c = forecast.build_comparison()
    if c is None:
        pytest.skip("05_compare.R has not been run")
    text = TestClient(create_app()).get("/turnout/forecast/").text
    assert "How the forecast did" in text
    assert f"{c['actual']['ballots']:,.0f}" in text
    assert "unofficial" in text
    assert "/downloads/turnout_model/gg26/comparison_county.csv" in text
    assert text.index("How the forecast did") < text.index("The short version")


@needs_model
def test_the_forecast_page_renders_without_a_comparison(monkeypatch):
    monkeypatch.setattr(forecast, "build_comparison", lambda model_dir=None: None)
    r = TestClient(create_app()).get("/turnout/forecast/")
    assert r.status_code == 200
    assert "How the forecast did" not in r.text
```

**Step 2: Run to see the first fail**

Run: `uv run pytest tests/test_forecast.py -q`
Expected: `test_the_forecast_page_shows_the_comparison_when_it_has_been_run` fails on `"How the forecast did" in text`; the second passes already.

**Step 3: Implement**

In `turnout_forecast.html`:

1. Add a macro beside `ballots` and `vote`:

```jinja
{% macro signed(v, digits=0) -%}{{ ("{:+,." ~ digits ~ "f}").format(v) }}{%- endmacro %}
```

2. Replace the `<div class="callout">…</div>` block with a conditional: when `f.comparison` is absent keep the existing callout unchanged; when present, show the section below instead (the page then no longer says the count is still to come).

```jinja
{% if f.comparison %}
{% set k = f.comparison %}
<div class="section-head" id="result"><h2>How the forecast did</h2></div>
<p>The State Board's unofficial count, as of {{ k.as_of|day_label }}, is
    <strong>{{ ballots(k.actual.ballots) }} ballots cast</strong>, {{ m.p(k.actual.rate, 1) }} of the
    {{ ballots(k.actual.eligible) }} voters on the Board's election-night report. The central forecast was
    {{ ballots(k.central.ballots) }}: {{ ballots(k.central.error_ballots|abs) }} ballots
    ({{ "%.1f"|format(k.central.error_pct|abs) }}%) too {{ "high" if k.central.error_ballots > 0 else "low" }}.
    The count is {{ "inside" if k.within_range else "outside" }} the range the forecast gave to quote,
    {{ ballots(f.range.low) }} to {{ ballots(f.range.high) }}, and
    {{ "inside" if k.central.within_interval else "outside" }} the central scenario's own narrow 90% interval.
    Counting 2022's turnout level as 0 and 2018's as 100, the result sits at {{ "%.0f"|format(k.position) }};
    the central forecast put it at {{ "%.0f"|format(k.position_central) }}.</p>
{% if k.incomplete %}<p><small>The canvass was not marked complete in {{ k.incomplete|join(", ") }} when this count
    was taken.</small></p>{% endif %}
<div class="overflow-auto">
<table>
    <thead>
        <tr>
            <th>Scenario</th>
            <th class="num">Forecast ballots</th>
            <th class="num">Miss</th>
            <th class="num">Miss, %</th>
            <th class="num">Forecast rate</th>
            <th class="num">Miss, points</th>
        </tr>
    </thead>
    <tbody>
        {% for s in k.scenarios %}
        <tr>
            <td>{{ s.label }}</td>
            <td class="num">{{ ballots(s.ballots) }}</td>
            <td class="num">{{ signed(s.error_ballots) }}</td>
            <td class="num">{{ signed(s.error_pct, 1) }}%</td>
            <td class="num">{{ m.p(s.rate, 1) }}</td>
            <td class="num">{{ signed(s.error_pts, 1) }}</td>
        </tr>
        {% endfor %}
        <tr class="muted">
            <td>Unofficial count</td>
            <td class="num">{{ ballots(k.actual.ballots) }}</td>
            <td class="num"></td>
            <td class="num"></td>
            <td class="num">{{ m.p(k.actual.rate, 1) }}</td>
            <td class="num"></td>
        </tr>
    </tbody>
</table>
</div>
<p><small>A miss is the forecast minus the count, so a positive number means the forecast was too high. Forecast
    rates divide by the active registration the model projected; the actual rate divides by the Board's own
    count of eligible voters. The count is unofficial until the Board certifies it.</small></p>

<h3 style="font-size:1.05rem">Counties</h3>
<p>The central forecast missed the counties' turnout rates by {{ "%.1f"|format(k.county_mae.model) }} points on
    average. Assuming each county simply repeated its 2022 rate would have missed by
    {{ "%.1f"|format(k.county_mae.gg22) }} points; its 2018 rate, by {{ "%.1f"|format(k.county_mae.gg18) }}.
    {{ k.counties_within }} of {{ k.counties|length }} counties came in between their low and high forecasts.
    Click a column heading to sort.</p>
<div class="overflow-auto">
<table data-sortable>
    <thead>
        <tr>
            <th>County</th>
            <th class="num">Central forecast</th>
            <th class="num">Unofficial count</th>
            <th class="num">Miss</th>
            <th class="num">Forecast rate</th>
            <th class="num">Actual rate</th>
            <th class="num">Miss, points</th>
            <th>Between low and high</th>
        </tr>
    </thead>
    <tbody>
        {% for c in k.counties %}
        <tr>
            <td>{{ c.county }}</td>
            <td class="num" data-sort="{{ c.ballots_central }}">{{ ballots(c.ballots_central) }}</td>
            <td class="num" data-sort="{{ c.actual_ballots }}">{{ ballots(c.actual_ballots) }}</td>
            <td class="num" data-sort="{{ c.error_ballots }}">{{ signed(c.error_ballots) }}</td>
            <td class="num">{{ m.p(c.rate_central, 1) }}</td>
            <td class="num">{{ m.p(c.actual_rate, 1) }}</td>
            <td class="num" data-sort="{{ c.error_pts }}">{{ signed(c.error_pts, 1) }}</td>
            <td>{{ "yes" if c.within else "no" }}</td>
        </tr>
        {% endfor %}
    </tbody>
</table>
</div>

<h3 style="font-size:1.05rem">What the forecast itself had to project</h3>
<ul>
    <li><strong>Mail ballots.</strong> The model expected {{ ballots(k.mail.projected) }} in all, at 2022's rate of
        late arrival. {{ ballots(k.mail.received) }} had been received by {{ k.mail.as_of|day_label }}
        ({{ ballots(k.mail.accepted) }} accepted), so the projection was {{ ballots(k.mail.error|abs) }}
        ({{ "%.1f"|format(k.mail.error_pct|abs) }}%) too {{ "high" if k.mail.error > 0 else "low" }}.</li>
    <li><strong>Same-day registration on election day.</strong> The model expected
        {{ ballots(k.same_day.projected) }} new registrants; the Board reported {{ ballots(k.same_day.actual) }}.</li>
</ul>
<p><small>Everything below this point is the forecast as published before election day, unchanged.</small></p>
{% else %}
<div class="callout">
    ... the existing callout, unchanged ...
</div>
{% endif %}
```

3. The lede paragraph says "A forecast of ballots cast…"; leave it. Do not change the h1.

Check how other templates mark sortable signed columns; if `data-sort` is already used with raw numbers (it is, in the counties table), the above is consistent.

**Step 4: Run the tests, then look at the page**

Run: `uv run pytest tests/test_forecast.py tests/test_static_site.py -q`
Expected: all pass.

**Step 5: Commit**

```bash
git add src/skipjack/web/templates/turnout_forecast.html tests/test_forecast.py
git commit   # "site: the forecast page opens with how the forecast did against the unofficial count"
```

---

### Task 4: The report section and the summary

**Files:**
- Modify: `scripts/turnout_model/report.Rmd`
- Regenerate: `docs/turnout-model-2026.html`, `docs/turnout-model-2026.md`

**Step 1: Setup chunk.** After `sdr <- rd(gg26("same_day_registration.csv"))` in the `setup` chunk add:

```r
# The comparison with the board's count exists only after 05_compare.R has run.
has_cmp <- file.exists(gg26("comparison_statewide.csv"))
if (has_cmp) {
  cmp_sw <- rd(gg26("comparison_statewide.csv"))
  cmp_cty <- rd(gg26("comparison_county.csv"))
  cmp_in <- rd(gg26("comparison_inputs.csv"))
  p_cmp <- fromJSON(gg26("comparison_statewide_provenance.json"), simplifyVector = FALSE)
}
```

(`fdate`, `num`, `pct`, `pts`, `signed`, `rng`, `join` are defined later in the same chunk; the chunks below use them.)

**Step 2: The section.** Insert immediately before `## What kind of model this is`:

````markdown
```{r cmp-heading, results = "asis", eval = has_cmp}
cat("## How the forecast did\n\n")
k <- cmp_sw[cmp_sw$scenario == "central", ]
inc <- unlist(p_cmp$canvass_incomplete)
# Invariants of the comparison files.
stopifnot(nrow(cmp_sw) == 3, sum(cmp_cty$county != STATE) == 24,
          sum(cmp_cty$actual_ballots[cmp_cty$county != STATE]) == k$actual_ballots,
          k$forecast_ballots == sv("central", "ballots"))
hl <- function(x) ifelse(x > 0, "high", "low")
cat(paste0(
  "The State Board's unofficial count, as of ", fdate(k$actual_as_of), ", is **", num(k$actual_ballots),
  " ballots cast**, ", pct(k$actual_rate, 2), " of the ", num(k$actual_eligible),
  " eligible voters on its election-night report. The central forecast was ", num(k$forecast_ballots),
  ", ", num(abs(k$error_ballots)), " ballots (", sprintf("%.1f%%", abs(k$error_pct)), ") too ",
  hl(k$error_ballots), ". The count is ", if (k$within_headline_range) "inside" else "outside",
  " the headline range of ", rng(lo_b, hi_b), " and ", if (k$within_interval) "inside" else "outside",
  " the central scenario's within-scenario interval of ", rng(k$forecast_q05, k$forecast_q95),
  ". On a scale from the low scenario's mean (0) to the high scenario's (1), the count sits at ",
  sprintf("%.2f", k$position), "; the central forecast sat at ", sprintf("%.2f", k$position_central),
  ". The level rule leaned ", if (k$position_central > k$position) "further toward 2018" else "less toward 2018",
  " than the electorate did.",
  if (length(inc)) paste0(" The canvass was not marked complete in ", join(inc), " when the count was taken.") else "",
  "\n\nAn error below is the forecast minus the count. Forecast rates divide by the projected active ",
  "registration; the actual rate divides by the board's eligible count, so the error in points mixes the ",
  "error in ballots with the difference between the two denominators (", num(sum(cmp_cty$active_forecast[cmp_cty$county != STATE])),
  " projected, ", num(k$actual_eligible), " reported). The count is unofficial until the board certifies it.\n\n"))
```

```{r cmp-table, eval = has_cmp}
kable(tibble(
  Scenario = scen[cmp_sw$scenario],
  `Forecast ballots` = num(cmp_sw$forecast_ballots),
  `Error, ballots` = signed(cmp_sw$error_ballots),
  `Error, %` = pts(cmp_sw$error_pct),
  `Forecast rate on active` = pct(cmp_sw$forecast_rate_active),
  `Error, points` = pts(cmp_sw$error_pts),
  `Count inside the scenario's 90% interval` = ifelse(cmp_sw$within_interval, "yes", "no")),
  align = c("l", "r", "r", "r", "r", "r", "l"),
  caption = paste0("Each scenario against the unofficial count of ", num(k$actual_ballots), " ballots (", pct(k$actual_rate, 2), ")."))
```

```{r cmp-county, results = "asis", eval = has_cmp}
cc_cmp <- cmp_cty |> filter(county != STATE) |> arrange(desc(abs(error_pts)))
worst <- head(cc_cmp, 3)
cat(paste0(
  "### Counties\n\nThe central forecast missed the counties' turnout rates by ", sprintf("%.2f", k$county_mae_pts),
  " points on average (unweighted). Each county's 2022 rate, taken as a naive forecast, missed by ",
  sprintf("%.2f", k$county_mae_pts_gg22), " points and its 2018 rate by ", sprintf("%.2f", k$county_mae_pts_gg18),
  ". ", k$counties_within_low_high, " of 24 counties came in between low's 5th and high's 95th percentile. ",
  "The largest misses were ", join(paste0(worst$county, " (", pts(worst$error_pts), ")")), ".\n\n"))
kable(cc_cmp |> transmute(
  County = county,
  `Central forecast` = num(ballots_central),
  `Unofficial count` = num(actual_ballots),
  `Error, ballots` = signed(error_ballots),
  `Forecast rate` = pct(rate_central),
  `Actual rate` = pct(actual_rate),
  `Error, points` = pts(error_pts),
  `2022 rate's error` = pts(error_pts_gg22),
  `2018 rate's error` = pts(error_pts_gg18),
  `Between low and high` = ifelse(within_low_high, "yes", "no")),
  align = c("l", rep("r", 8), "l"),
  caption = "Counties by the size of the central forecast's miss in points of turnout rate.")
```

```{r cmp-inputs, results = "asis", eval = has_cmp}
ki <- cmp_in[cmp_in$county == STATE, ]
cat(paste0(
  "### The inputs the forecast projected\n\nThe forecast projected ", num(ki$mail_projected),
  " mail ballots in all, from ", num(ki$mail_received_at_forecast), " received on its last data day and 2022's ",
  "rate of late arrival. By ", fdate(ki$mail_as_of), " the board had received ", num(ki$mail_received), " (",
  num(ki$mail_accepted), " accepted), so the projection was ", num(abs(ki$mail_error)), " (",
  sprintf("%.1f%%", abs(ki$mail_error_pct)), ") too ", hl(ki$mail_error),
  ". It projected ", num(ki$sdr_ed_projected), " same-day new registrants on election day; the board reported ",
  num(ki$sdr_ed_actual), ".\n\nThe party mix and the mode split are not compared here: the board has not ",
  "published election-day ballots by party. The rest of this report is the forecast as written before ",
  "election day.\n\n"))
```
````

`scen` is defined in the `headline-table` chunk above this point, `lo_b`/`hi_b` in `headline-numbers`. `scen[cmp_sw$scenario]` is a named character vector; wrap in `unname()`.

**Step 3: The summary.** In the `summary-md` chunk, after the element that begins `paste0("The range to quote is "` and its following `""`, splice in:

```r
  if (has_cmp) c(
    "## Against the unofficial count",
    "",
    paste0("As of ", fdate(k$actual_as_of), ", ", num(k$actual_ballots), " ballots were cast (unofficial), ",
           pct(k$actual_rate, 2), " of the board's ", num(k$actual_eligible), " eligible voters. The central forecast was ",
           num(abs(k$error_ballots)), " ballots (", sprintf("%.1f%%", abs(k$error_pct)), ") too ", hl(k$error_ballots),
           "; the count is ", if (k$within_headline_range) "inside" else "outside", " the range to quote. County rates missed by ",
           sprintf("%.2f", k$county_mae_pts), " points on average, against ", sprintf("%.2f", k$county_mae_pts_gg22),
           " for each county's 2022 rate and ", sprintf("%.2f", k$county_mae_pts_gg18), " for its 2018 rate. Mail ballots: ",
           num(ki$mail_projected), " projected, ", num(ki$mail_received), " received by ", fdate(ki$mail_as_of), "."),
    ""
  ),
```

`c()` drops a `NULL` from a false `if`, so the vector is unchanged when the files are absent.

**Step 4: Knit**

Run: `make turnout-compare`
Expected: 05's three messages, then `Output created: turnout-model-2026.html`. If pandoc is not found, pass `PANDOC_DIR`. If the knit fails, the error names the chunk; fix the Rmd.

**Step 5: Verify**

Run: `git status --short && sed -n 1,25p docs/turnout-model-2026.md && grep -c "How the forecast did" docs/turnout-model-2026.html`
Expected: changed files are `report.Rmd`, the two docs and the comparison provenance JSONs' `run_date` (CSV content unchanged); no forecast file changed; the `.md` has the new section with 2,290,671; the grep count is at least 1. Compare `git diff docs/turnout-model-2026.md`: only the new section may differ. Then confirm the knit also works without the comparison: temporarily move the three `comparison_*.csv` files to the scratch directory, render with the same `Rscript -e` line into a scratch `output_dir`, confirm it succeeds and has no "How the forecast did", and move the files back.

**Step 6: Commit**

```bash
git add scripts/turnout_model/report.Rmd docs/turnout-model-2026.html docs/turnout-model-2026.md data/turnout_model/gg26/comparison_*_provenance.json
git commit   # "turnout model: the report says how the forecast did against the unofficial count"
```

---

### Task 5: Whole-suite check

Run: `uv run pytest -q` and `uv run ruff check src tests` (if ruff is configured in `pyproject.toml`).
Expected: all pass. Then start the site (`.claude/launch.json` or `make serve`), open `/turnout/forecast/`, and confirm the section renders with the figures in the ground rules and that the downloads list includes the three comparison CSVs with working provenance links.
