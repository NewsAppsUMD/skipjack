# Compare the GG26 forecast with the board's certified count.
#
#   Rscript scripts/turnout_model/05_compare.R     (from the repo root, after make build-db)
#
# Reads the forecast as committed (forecast_statewide.csv, forecast_county.csv,
# forecast_county_party.csv, mode_split.csv, same_day_registration.csv) and the board's certified
# GG26 turnout reports in skipjack.db (the county canvass, the official turnout by party and
# county, the mail-in report and the eligible active voters), and writes
# comparison_statewide.csv, comparison_county.csv, comparison_party.csv and comparison_inputs.csv
# to data/turnout_model/gg26, each with provenance. It writes no forecast file. Errors are forecast
# minus actual. Ballots cast are the canvass total, the four modes (early voting, election day,
# mail and provisional ballots cast), as the model's training elections count them. Forecast
# rates divide by the forecast's projected active registration; actual rates divide by the
# board's certified count of eligible active voters. The party groups are the model's: DEM, REP
# and OTH (every other party plus unaffiliated), by registered party.

source("scripts/turnout_model/R/bootstrap.R")

OUT_DIR <- "data/turnout_model/gg26"
STATE <- "Maryland"
ELECTION_DAY <- as.Date("2026-11-03")
GENERATED_BY <- "scripts/turnout_model/05_compare.R"
SCENARIOS <- c("low", "central", "high")
MODES <- c("early-voting", "election-day", "vote-by-mail", "provisional")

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

# The official turnout sheet's county rows for every party block at its latest as_of: ballots
# (its four modes summed) and eligible voters per county x party group.
latest_party <- function(con) {
  d <- db_query(con, "
    SELECT county, party, measure, value, as_of, source_id FROM turnout_counts
    WHERE election = 'GG26' AND family = 'official-turnout' AND geography = 'county'
      AND category = 'ALL' AND party != 'ALL'
      AND as_of = (SELECT MAX(as_of) FROM turnout_counts
                   WHERE election = 'GG26' AND family = 'official-turnout' AND geography = 'county')")
  if (!nrow(d)) stop("no GG26 official-turnout county rows in skipjack.db")
  check_counties(d$county, "GG26 official-turnout")
  stopifnot(length(unique(d$as_of)) == 1, setequal(unique(d$measure), c(MODES, "eligible")))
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
  canvass <- latest_county(con, "county-canvass", c(MODES, "total"))
  sheet <- latest_party(con)
  sheet_all <- latest_county(con, "official-turnout", c(MODES, "eligible"))
  elig <- latest_county(con, "eligible-active", "active")
  mail <- latest_county(con, "mail-voting", c("received", "accepted"))
  sd <- latest_county(con, "same-day", "new-election-day")
  cv <- wide(canvass)
  checks <- c(checks,
              check(rowSums(cv[, MODES]) == cv$total, "canvass_modes_sum_to_the_county_total"),
              check(unique(canvass$as_of) > ELECTION_DAY, "canvass_dated_after_election_day"))

  act <- cv |>
    inner_join(wide(elig), by = "county") |>
    transmute(county, actual_ballots = total, actual_eligible = active)
  checks <- c(checks,
              check(act$actual_ballots > 0 & act$actual_ballots < act$actual_eligible,
                    "actual_ballots_between_zero_and_eligible"))

  # A county cannot have more votes for governor than ballots cast.
  gov <- db_query(con, "
    SELECT county, SUM(total_votes) AS governor_votes FROM results_county
    WHERE election = 'GG26' AND office LIKE 'Governor%' GROUP BY county")
  check_counties(gov$county, "GG26 results_county governor")
  stopifnot(nrow(gov) == 24)
  gv <- inner_join(act, gov, by = "county")
  checks <- c(checks, check(gv$governor_votes <= gv$actual_ballots,
                            "certified_governor_votes_not_above_ballots_cast",
                            paste(gv$county[gv$governor_votes > gv$actual_ballots], collapse = ", ")))

  a_b <- sum(act$actual_ballots)
  a_e <- sum(act$actual_eligible)
  a_r <- a_b / a_e
  as_of <- unique(canvass$as_of)
  eligible_as_of <- unique(elig$as_of)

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

  # --- party mix ------------------------------------------------------------------------
  # The official turnout sheet by party and county, its parties grouped as the model's. Its
  # statewide block (party ALL) must be the canvass's ballots and the certified eligible
  # actives in every county, so the party figures share the denominators used above.
  sa <- wide(sheet_all)
  sa_chk <- sa |> mutate(sheet_ballots = rowSums(across(all_of(MODES)))) |>
    inner_join(act, by = "county")
  checks <- c(checks,
              check(sa_chk$sheet_ballots == sa_chk$actual_ballots,
                    "party_sheet_ballots_equal_the_canvass_by_county"),
              check(sa_chk$eligible == sa_chk$actual_eligible,
                    "party_sheet_eligible_equals_the_eligible_actives_by_county"))
  party_act <- sheet |>
    mutate(party_group = party_group(party),
           kind = ifelse(measure == "eligible", "actual_eligible", "actual_ballots")) |>
    group_by(county, party_group, kind) |>
    summarise(value = sum(value), .groups = "drop") |>
    pivot_wider(names_from = kind, values_from = value)
  stopifnot(nrow(party_act) == 72)
  checks <- c(checks,
              check(sum(party_act$actual_ballots) == a_b, "party_ballots_sum_to_statewide_ballots"),
              check(sum(party_act$actual_eligible) == a_e, "party_eligible_sums_to_statewide_eligible"))
  sheet_as_of <- unique(sheet$as_of)

  fcp <- read_out("forecast_county_party.csv")
  fcp_col <- function(scenario, col, name) {
    d <- fcp[fcp$scenario == scenario, c("county", "party_group", col)]
    stopifnot(nrow(d) == 72)
    stats::setNames(d, c("county", "party_group", name))
  }
  by_cp <- c("county", "party_group")
  party_cells <- fcp_col("central", "active", "active_forecast") |>
    inner_join(fcp_col("low", "ballots_mean", "ballots_low"), by = by_cp) |>
    inner_join(fcp_col("central", "ballots_mean", "ballots_central"), by = by_cp) |>
    inner_join(fcp_col("high", "ballots_mean", "ballots_high"), by = by_cp) |>
    inner_join(fcp_col("actual_GG22", "ballots_mean", "ballots_gg22"), by = by_cp) |>
    inner_join(fcp_col("actual_GG18", "ballots_mean", "ballots_gg18"), by = by_cp) |>
    inner_join(party_act, by = by_cp)
  stopifnot(nrow(party_cells) == 72)
  # The forecast's county-party cells are rounded draws' means: they need not add to the county
  # file's means exactly, so the statewide row sums the cells, as the shares do.
  party_state <- party_cells |> group_by(party_group) |>
    summarise(across(-county, sum), .groups = "drop") |> mutate(county = STATE)
  party <- bind_rows(party_cells, party_state) |>
    group_by(county) |>
    mutate(share_central = ballots_central / sum(ballots_central),
           share_gg22 = ballots_gg22 / sum(ballots_gg22),
           share_gg18 = ballots_gg18 / sum(ballots_gg18),
           actual_share = actual_ballots / sum(actual_ballots)) |>
    ungroup() |>
    mutate(
      rate_central = ballots_central / active_forecast,
      actual_rate = actual_ballots / actual_eligible,
      error_ballots = ballots_central - actual_ballots,
      error_pct = round(100 * error_ballots / actual_ballots, 3),
      error_pts = round(100 * (rate_central - actual_rate), 3),
      error_share_pts = round(100 * (share_central - actual_share), 3),
      error_share_pts_gg22 = round(100 * (share_gg22 - actual_share), 3),
      error_share_pts_gg18 = round(100 * (share_gg18 - actual_share), 3),
      across(c(share_central, share_gg22, share_gg18, actual_share, rate_central, actual_rate),
             function(x) round(x, 6)),
      actual_as_of = sheet_as_of
    ) |>
    select(county, party_group, active_forecast, ballots_low, ballots_central, ballots_high,
           rate_central, share_central, ballots_gg22, share_gg22, ballots_gg18, share_gg18,
           actual_ballots, actual_eligible, actual_rate, actual_share,
           error_ballots, error_pct, error_pts, error_share_pts, error_share_pts_gg22,
           error_share_pts_gg18, actual_as_of)
  party <- party[order(party$county == STATE, party$county,
                       match(party$party_group, PARTY_GROUPS)), ]
  stopifnot(nrow(party) == 75, !anyNA(party))
  pc <- party[party$county != STATE, ]
  party_mae <- function(col) round(mean(abs(pc[[col]])), 3)
  statewide <- statewide |>
    mutate(
      party_share_mae_pts = party_mae("error_share_pts"),
      party_share_mae_pts_gg22 = party_mae("error_share_pts_gg22"),
      party_share_mae_pts_gg18 = party_mae("error_share_pts_gg18")
    )
  ps <- party[party$county == STATE, ]

  # --- the inputs the forecast projected ---------------------------------------------------
  # mode_split.csv splits the central forecast's ballots into the four modes; its mail column is
  # the projection of counted mail the forecast was built on.
  ms <- read_out("mode_split.csv") |>
    select(county, mail_projected = mail, mail_received_at_forecast = mail_received,
           early_projected = early, election_day_projected = election_day,
           provisional_projected = provisional)
  sdr <- read_out("same_day_registration.csv") |>
    select(county, sdr_ed_projected = new26_ed_projected)
  act_in <- cv |>
    transmute(county, mail_cast = `vote-by-mail`, early_actual = `early-voting`,
              election_day_actual = `election-day`, provisional_actual = provisional) |>
    inner_join(wide(mail) |> rename(mail_received = received, mail_accepted = accepted), by = "county") |>
    inner_join(wide(sd) |> rename(sdr_ed_actual = `new-election-day`), by = "county")
  act_in <- bind_rows(act_in, summarise(act_in, county = STATE, across(-county, sum)))
  inputs <- ms |>
    inner_join(sdr, by = "county") |>
    inner_join(act_in, by = "county") |>
    mutate(
      mail_error = mail_projected - mail_cast,
      mail_error_pct = round(100 * mail_error / mail_cast, 3),
      early_error = early_projected - early_actual,
      election_day_error = election_day_projected - election_day_actual,
      provisional_error = provisional_projected - provisional_actual,
      sdr_ed_error = round(sdr_ed_projected - sdr_ed_actual, 1),
      canvass_as_of = as_of,
      mail_as_of = unique(mail$as_of),
      same_day_as_of = unique(sd$as_of)
    ) |>
    select(county, mail_projected, mail_received_at_forecast, mail_received, mail_accepted,
           mail_cast, mail_error, mail_error_pct,
           early_projected, early_actual, early_error,
           election_day_projected, election_day_actual, election_day_error,
           provisional_projected, provisional_actual, provisional_error,
           sdr_ed_projected, sdr_ed_actual, sdr_ed_error,
           canvass_as_of, mail_as_of, same_day_as_of)
  inputs <- inputs[order(inputs$county == STATE, inputs$county), ]
  stopifnot(nrow(inputs) == 25, !anyNA(inputs))
  st_in <- inputs[inputs$county == STATE, ]
  checks <- c(checks,
              check(inputs$mail_received >= inputs$mail_received_at_forecast,
                    "mail_received_not_below_the_forecast_day_count"),
              check(st_in$mail_cast + st_in$early_actual + st_in$election_day_actual +
                      st_in$provisional_actual == a_b, "modes_sum_to_statewide_ballots_cast"),
              check(sum(inputs$sdr_ed_actual[inputs$county != STATE]) > 0,
                    "election_day_same_day_registrants_present"))

  mail_error_definition <- sprintf(
    "mail_error is mail_projected minus mail_cast, the mail-in ballots cast in the board's certified county canvass (canvass_as_of). mail_projected (mode_split.csv mail) is ballots received when the forecast ran times 2022's ratio of certified vote-by-mail to received, so it projects the canvass's vote-by-mail. mail_received and mail_accepted are from the board's certified mail-in report (mail_as_of). Statewide, projected minus cast is %s, projected minus received %s and projected minus accepted %s.",
    big(st_in$mail_error), big(st_in$mail_projected - st_in$mail_received),
    big(st_in$mail_projected - st_in$mail_accepted))

  # --- write -----------------------------------------------------------------------------
  extra <- list(
    certified = TRUE,
    forecast_run_date = p_sw$run_date,
    actual_as_of = list(county_canvass = as_of, eligible_active = eligible_as_of,
                        official_turnout = sheet_as_of,
                        mail_voting = unique(mail$as_of), same_day = unique(sd$as_of)),
    mail_error_definition = mail_error_definition,
    error_definition = "forecast minus actual; error_pts in percentage points of the turnout rate, error_pct in percent of the actual count",
    denominators = sprintf("forecast rates divide by the forecast's projected active registration; actual rates divide by the board's certified count of eligible active voters (as of %s)", eligible_as_of),
    party_groups = "the model's: DEM, REP and OTH, every other party (Green, Working Class, Other Parties) plus unaffiliated, by registered party; the actual figures are the board's official turnout by party and county, its four modes summed",
    ballots_cast = "the certified county canvass total: early voting, election day, vote-by-mail and provisional ballots cast, the count the model was trained on (ballots counted, after rejected mail and provisional ballots, are fewer)"
  )
  srcs <- list(
    "data/turnout_model/gg26/forecast_statewide.csv, forecast_county.csv, forecast_county_party.csv, mode_split.csv, same_day_registration.csv (as committed; not rewritten)",
    "skipjack.db turnout_counts, election GG26, county rows at each family's latest as_of: county-canvass (early-voting, election-day, vote-by-mail, provisional, total), official-turnout (every party block: early-voting, election-day, vote-by-mail, provisional, eligible), eligible-active (active), mail-voting (received, accepted), same-day (new-election-day)",
    "skipjack.db results_county, GG26, votes for governor by county (a check that no county has more votes than ballots cast)"
  )
  out <- function(df, name, description, ids) {
    path <- file.path(OUT_DIR, name)
    write_input_csv(df, path)
    write_provenance(path, description, srcs, GENERATED_BY, source_ids = ids, checks = checks,
                     notes = "The actual counts are the board's certified figures. Same-day registration has no certified report; it is the board's last same-day report.",
                     extra = extra)
  }
  out(statewide, "comparison_statewide.csv",
      "The low, central and high forecasts of statewide ballots cast against the certified count: errors, whether the count fell inside each scenario's 90% interval and the headline range, its position between the low and high means (0 = low, 1 = high), the counties' mean absolute error in points for the central forecast and for each county's 2022 and 2018 rate, and the county x party cells' mean absolute error in points of party share (party_share_mae_pts, against each county's 2022 and 2018 shares beside it).",
      ids_of(canvass, elig, sheet))
  out(county_out, "comparison_county.csv",
      "Each county's central forecast against the certified count, with the low and high forecasts, the county's 2022 and 2018 rates as naive forecasts, and within_low_high (the count between low's 5th and high's 95th percentile). county = Maryland is the statewide total.",
      ids_of(canvass, elig))
  out(party, "comparison_party.csv",
      "Each county's and the state's ballots by party group (DEM, REP, OTH) in the central forecast (forecast_county_party.csv; low and high beside it) against the board's official turnout by party and county: ballots, the turnout rate (forecast over projected active registration, actual over the sheet's eligible voters), each party group's share of the county's ballots, and the 2022 and 2018 shares as naive forecasts of the mix. county = Maryland sums the counties.",
      ids_of(sheet, sheet_all))
  out(inputs, "comparison_inputs.csv",
      "The central forecast's ballots by mode (mode_split.csv) against the certified county canvass: mail (a projection of counted mail, with the certified mail-in report's ballots received and accepted beside it), early voting, election day and provisional; and election-day same-day new registrants against the board's last same-day report. county = Maryland is the statewide total.",
      ids_of(canvass, mail, sd))

  message(sprintf("certified %s of %s eligible active (%.2f%%), canvass as of %s", big(a_b),
                  big(a_e), 100 * a_r, as_of))
  message(sprintf("central %s: error %+d ballots (%+.2f%%), %+.2f points; position %.2f (central %.2f)",
                  big(cen$forecast_ballots), as.integer(cen$error_ballots),
                  cen$error_pct, cen$error_pts, cen$position, cen$position_central))
  message(sprintf("county MAE %.2f points (2022 rates %.2f, 2018 rates %.2f); %d of 24 inside low-high",
                  cen$county_mae_pts, cen$county_mae_pts_gg22, cen$county_mae_pts_gg18,
                  cen$counties_within_low_high))
  message(sprintf("party share (central - certified, points): %s; county x party MAE %.2f (2022 shares %.2f, 2018 shares %.2f)",
                  paste(sprintf("%s %+.2f", ps$party_group, ps$error_share_pts), collapse = ", "),
                  party_mae("error_share_pts"), party_mae("error_share_pts_gg22"),
                  party_mae("error_share_pts_gg18")))
  message(sprintf("modes (projected - certified): mail %+d, early %+d, election day %+d, provisional %+d",
                  as.integer(st_in$mail_error), as.integer(st_in$early_error),
                  as.integer(st_in$election_day_error), as.integer(st_in$provisional_error)))
}

main()
