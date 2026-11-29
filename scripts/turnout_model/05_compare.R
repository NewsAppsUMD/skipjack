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

# A whole number with thousands separators; never scientific (format() prints 1e+05 for 100000).
big <- function(x) formatC(x, format = "d", big.mark = ",")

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
  check_counties(status$county, "GG26 results_unofficial_status")
  stopifnot(nrow(status) == 24)
  checks <- c(checks, check(nrow(status) == 24 && !anyDuplicated(status$county),
                            "canvass_status_has_one_row_for_each_county"))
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
  # Summed here, not inside tibble(), where `county` would be the column being built.
  active_total <- sum(county$active_forecast)
  state_row <- tibble::tibble(
    county = STATE,
    active_forecast = active_total,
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

  # mail_error is measured against ballots received. The projection is of counted mail (received
  # ballots times 2022's ratio of certified vote-by-mail to received); projected minus accepted
  # is higher than mail_error by received minus accepted, in every row and whatever the sign.
  # Both statewide figures go in the provenance.
  st_in <- inputs[inputs$county == STATE, ]
  mail_error_definition <- sprintf(
    "mail_error is mail_projected minus mail_received, the ballots the board had received in its latest sent-returned snapshot (mail_as_of), which is not a certified final. mail_projected (mode_split.csv mail) is received ballots times 2022's ratio of certified vote-by-mail to received, so it projects counted mail; mail_projected minus mail_accepted is higher than mail_error by mail_received minus mail_accepted. Statewide, projected minus received is %s and projected minus accepted is %s.",
    big(st_in$mail_error),
    big(st_in$mail_projected - st_in$mail_accepted))

  # --- where the turnout report lags the results ---------------------------------------------
  # A county cannot have more votes for governor than ballots cast, so a county where the latest
  # unofficial results show more has a stale cards-cast figure on the election-night report.
  gov <- db_query(con, "
    SELECT county, SUM(total_votes) AS governor_votes FROM results_unofficial
    WHERE election = 'GG26' AND office LIKE 'Governor%'
      AND snapshot = (SELECT MAX(snapshot) FROM results_unofficial WHERE election = 'GG26')
    GROUP BY county")
  check_counties(gov$county, "GG26 results_unofficial governor")
  stopifnot(nrow(gov) == 24)
  lag <- act |>
    inner_join(gov, by = "county") |>
    filter(governor_votes > actual_ballots) |>
    arrange(county)
  cards_below <- lapply(seq_len(nrow(lag)), function(i) list(
    county = lag$county[i], cards_cast = lag$actual_ballots[i],
    governor_votes = lag$governor_votes[i]))

  # --- write -----------------------------------------------------------------------------
  extra <- list(
    unofficial = TRUE,
    forecast_run_date = p_sw$run_date,
    actual_as_of = list(election_night = as_of, sent_returned = unique(mail$as_of),
                        same_day = unique(sd$as_of)),
    canvass_incomplete = as.list(incomplete),
    cards_below_governor_votes = cards_below,
    mail_error_definition = mail_error_definition,
    error_definition = "forecast minus actual; error_pts in percentage points of the turnout rate, error_pct in percent of the actual count",
    denominators = "forecast rates divide by the forecast's projected active registration; actual rates divide by the board's eligible count on its election-night report"
  )
  srcs <- list(
    "data/turnout_model/gg26/forecast_statewide.csv, forecast_county.csv, mode_split.csv, same_day_registration.csv (as committed; not rewritten)",
    "skipjack.db turnout_counts, election GG26, county rows at each family's latest as_of: election-night (cards-cast, eligible), sent-returned (received, accepted), same-day (new-election-day)",
    "skipjack.db results_unofficial_status, latest GG26 snapshot (canvass_incomplete)",
    "skipjack.db results_unofficial, latest GG26 snapshot, votes for governor by county (cards_below_governor_votes)"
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
      "The two inputs the forecast projected, against what happened: final mail ballots (mode_split.csv mail, a projection of counted mail) against ballots received and accepted in the latest sent-returned snapshot (mail_as_of; not a certified final), with mail_error measured against ballots received, and election-day same-day new registrants. county = Maryland is the statewide total.",
      ids_of(mail, sd))

  message(sprintf("actual %s of %s eligible (%.2f%%), as of %s", big(a_b),
                  big(a_e), 100 * a_r, as_of))
  message(sprintf("central %s: error %+d ballots (%+.2f%%), %+.2f points; position %.2f (central %.2f)",
                  big(cen$forecast_ballots), as.integer(cen$error_ballots),
                  cen$error_pct, cen$error_pts, cen$position, cen$position_central))
  message(sprintf("county MAE %.2f points (2022 rates %.2f, 2018 rates %.2f); %d of 24 inside low-high",
                  cen$county_mae_pts, cen$county_mae_pts_gg22, cen$county_mae_pts_gg18,
                  cen$counties_within_low_high))
  if (length(incomplete)) message("canvass not complete in: ", paste(incomplete, collapse = ", "))
  if (nrow(lag)) message("cards cast below the votes for governor (turnout report behind the results) in: ",
                         paste0(lag$county, " (", big(lag$actual_ballots),
                                " cards, ", big(lag$governor_votes),
                                " votes)", collapse = ", "))
}

main()
