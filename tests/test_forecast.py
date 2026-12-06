"""Tests for the turnout forecast page, read from the committed model outputs in
data/turnout_model/gg26. The checks are consistency checks against those CSVs, so a new
model run does not break them."""

from __future__ import annotations

import csv
import json

import pytest
from fastapi.testclient import TestClient

from skipjack.web import forecast
from skipjack.web.app import create_app

needs_model = pytest.mark.skipif(not forecast.available(), reason="no turnout model outputs")


def _statewide(scenario: str, measure: str) -> float:
    with (forecast.MODEL_DIR / "forecast_statewide.csv").open(newline="") as f:
        row = next(
            r for r in csv.DictReader(f) if (r["scenario"], r["measure"]) == (scenario, measure)
        )
    return float(row["mean"])


@needs_model
def test_the_forecast_reads_the_three_scenarios_in_order():
    f = forecast.build_forecast()
    assert [s["key"] for s in f["scenarios"]] == ["low", "central", "high"]
    assert f["central"]["ballots"] == _statewide("central", "ballots")
    low, central, high = (s["ballots"] for s in f["scenarios"])
    assert low <= central <= high
    assert f["range"]["low"] <= low and high <= f["range"]["high"]


@needs_model
def test_the_forecast_has_every_county_and_party():
    f = forecast.build_forecast()
    assert len(f["counties"]) == 24
    assert all(c["rate_central"] is not None and c["share_mail"] is not None for c in f["counties"])
    assert sum(c["ballots_central"] for c in f["counties"]) == pytest.approx(
        f["central"]["ballots"], abs=24
    )
    assert sum(p["share"]["central"] for p in f["parties"]) == pytest.approx(100, abs=0.01)


@needs_model
def test_the_banked_ballots_add_up():
    e = forecast.build_forecast()["early"]
    assert e["banked"] == e["early"] + e["mail_projected"]
    assert e["mail_projected"] >= e["mail_received"]


@needs_model
def test_the_forecast_page_and_report_render():
    client = TestClient(create_app())
    r = client.get("/turnout/forecast/")
    assert r.status_code == 200
    assert f"{round(_statewide('central', 'ballots')):,}" in r.text
    assert "/downloads/turnout_model/gg26/forecast_county.csv" in r.text
    assert client.get("/downloads/turnout_model/gg26/forecast_county.csv").status_code == 200
    if forecast.report_available():
        assert client.get("/turnout/forecast/report/").status_code == 200


@needs_model
def test_the_nav_offers_the_forecast_under_turnout():
    text = TestClient(create_app()).get("/about").text
    turnout = text[text.index("<summary>Turnout</summary>") :]
    turnout = turnout[: turnout.index("</details>")]
    assert 'href="/turnout/"' in turnout and 'href="/turnout/forecast/"' in turnout


def test_the_forecast_is_not_read_as_an_election_slug(monkeypatch):
    monkeypatch.setattr(forecast, "available", lambda: False)
    assert TestClient(create_app()).get("/turnout/forecast/").status_code == 404


def _write_comparison(
    d,
    central="central,1050,1030,1070,0.525,1000,2000,0.5,50,5,2.5,FALSE,",
    within_headline_range="TRUE",
):
    """A two-county comparison in the shape 05_compare.R writes. `central` is the start of the
    central scenario's statewide row, up to within_interval."""
    head = (
        "scenario,forecast_ballots,forecast_q05,forecast_q95,forecast_rate_active,actual_ballots,"
        "actual_eligible,actual_rate,error_ballots,error_pct,error_pts,within_interval,"
        "within_headline_range,position,position_central,county_mae_pts,county_mae_pts_gg22,"
        "county_mae_pts_gg18,counties_within_low_high,actual_as_of\n"
    )
    tail = f"{within_headline_range},0.4,0.6,1.5,2.5,4.5,2,2026-12-03\n"
    (d / "comparison_statewide.csv").write_text(
        head
        + "low,900,880,920,0.45,1000,2000,0.5,-100,-10,-5,FALSE,"
        + tail
        + central
        + tail
        + "high,1150,1130,1170,0.575,1000,2000,0.5,150,15,7.5,FALSE,"
        + tail
    )
    (d / "comparison_statewide_provenance.json").write_text(
        json.dumps({"certified": True, "run_date": "2026-12-06T12:00:00+0000"})
    )
    (d / "comparison_county.csv").write_text(
        "county,active_forecast,ballots_low,ballots_central,ballots_high,range_low,range_high,"
        "rate_central,rate_gg22,rate_gg18,actual_ballots,actual_eligible,actual_rate,error_ballots,"
        "error_pct,error_pts,error_pts_gg22,error_pts_gg18,within_low_high,actual_as_of\n"
        "Kent,800,350,420,460,340,470,0.525,0.48,0.56,400,800,0.5,20,5,2.5,-2,6,TRUE,2026-12-03\n"
        "Talbot,1200,550,630,690,540,700,0.525,0.47,0.55,600,1200,0.5,30,5,2.5,-3,5,TRUE,2026-12-03\n"
        "Maryland,2000,900,1050,1150,880,1170,0.525,0.47,0.55,1000,2000,0.5,50,5,2.5,-3,5,TRUE,2026-12-03\n"
    )
    (d / "comparison_inputs.csv").write_text(
        "county,mail_projected,mail_received_at_forecast,mail_received,mail_accepted,mail_cast,"
        "mail_error,mail_error_pct,early_projected,early_actual,early_error,"
        "election_day_projected,election_day_actual,election_day_error,provisional_projected,"
        "provisional_actual,provisional_error,sdr_ed_projected,sdr_ed_actual,sdr_ed_error,"
        "canvass_as_of,mail_as_of,same_day_as_of\n"
        "Kent,110,70,100,99,100,10,10,120,120,0,180,170,10,10,10,0,5.5,5,0.5,"
        "2026-12-03,2026-12-03,2026-11-03\n"
        "Maryland,330,200,301,297,300,30,10,250,250,0,440,420,20,30,30,0,16.5,15,1.5,"
        "2026-12-03,2026-12-03,2026-11-03\n"
    )


def test_there_is_no_comparison_before_the_files_exist(tmp_path):
    assert forecast.build_comparison(tmp_path) is None


def test_the_comparison_reads_the_statewide_result(tmp_path):
    _write_comparison(tmp_path)
    c = forecast.build_comparison(tmp_path)
    assert c["as_of"] == "2026-12-03"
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
        "projected": 330,
        "cast": 300,
        "received": 301,
        "accepted": 297,
        "error": 30,
        "error_pct": 10,
        "as_of": "2026-12-03",
    }
    assert [(m["label"], m["projected"], m["actual"], m["error"]) for m in c["modes"]] == [
        ("Early voting", 250, 250, 0),
        ("Election day", 440, 420, 20),
        ("Mail", 330, 300, 30),
        ("Provisional", 30, 30, 0),
    ]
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
        assert sum(m["actual"] for m in c["modes"]) == c["actual"]["ballots"]
        assert sum(m["projected"] for m in c["modes"]) == f["central"]["ballots"]


@needs_model
def test_the_forecast_page_shows_the_comparison_when_it_has_been_run():
    c = forecast.build_comparison()
    if c is None:
        pytest.skip("05_compare.R has not been run")
    text = TestClient(create_app()).get("/turnout/forecast/").text
    assert "How the forecast did" in text
    assert f"{c['actual']['ballots']:,.0f}" in text
    assert "certified count, as of" in text
    assert "How the ballots were cast" in text
    assert "/downloads/turnout_model/gg26/comparison_county.csv" in text
    assert text.index("How the forecast did") < text.index("The short version")


@needs_model
def test_the_forecast_page_says_when_the_forecast_ran_low_and_outside_its_range(
    tmp_path, monkeypatch
):
    """The branches the committed comparison does not reach: a central forecast below the count
    and a count outside the headline range."""
    _write_comparison(
        tmp_path,
        central="central,950,930,970,0.475,1000,2000,0.5,-50,-5,-2.5,FALSE,",
        within_headline_range="FALSE",
    )
    c = forecast.build_comparison(tmp_path)
    assert c["central"]["error_ballots"] == -50
    assert c["within_range"] is False
    monkeypatch.setattr(forecast, "build_comparison", lambda model_dir=None: c)
    r = TestClient(create_app()).get("/turnout/forecast/")
    assert r.status_code == 200
    text = " ".join(r.text.split())
    assert "50 ballots (5.0%) too low" in text
    assert "The count is outside the range the forecast gave to quote" in text
    # The signed filter writes a real minus sign.
    assert '<td class="num">\u221250</td>' in text
    assert '<td class="num">\u22125.0%</td>' in text
    assert '<td class="num">\u22122.5</td>' in text


@needs_model
def test_the_forecast_page_renders_without_a_comparison(monkeypatch):
    monkeypatch.setattr(forecast, "build_comparison", lambda model_dir=None: None)
    r = TestClient(create_app()).get("/turnout/forecast/")
    assert r.status_code == 200
    assert "How the forecast did" not in r.text
    assert "This is a forecast, not a count." in r.text
