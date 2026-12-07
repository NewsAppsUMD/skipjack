"""County maps: the outlines, the colour classes, and the maps on each page.

The first half needs nothing but the committed outlines. The page tests at the end use the
built skipjack.db, like tests/test_web.py.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from skipjack.pipeline.voterfile import COUNTIES, COUNTY_FIPS
from skipjack.web import maps
from skipjack.web.app import app
from skipjack.web.db import DB_PATH
from skipjack.web.urls import slugify

# --- the outlines --------------------------------------------------------------------


def test_outlines_cover_the_24_counties_with_their_fips_codes():
    shapes = maps.load_shapes()
    assert set(shapes["counties"]) == set(COUNTIES)
    assert {n: c["fips"] for n, c in shapes["counties"].items()} == COUNTY_FIPS
    assert all(c["d"].startswith("M") and c["d"].endswith("Z") for c in shapes["counties"].values())
    x0, y0, w, h = (float(v) for v in shapes["viewBox"].split())
    assert (x0, y0, w) == (0, 0, 1000) and 400 < h < 700  # Maryland is about twice as wide as tall


def test_the_outlines_stay_small():
    assert maps.SHAPES_PATH.stat().st_size < 80_000


# --- colour classes ------------------------------------------------------------------


@pytest.mark.parametrize("raw,step", [(0.7, 0.8), (10.4, 15), (26.7, 30), (100, 100), (0, 1)])
def test_nice_steps_are_round(raw, step):
    assert maps.nice_step(raw) == pytest.approx(step)


def test_sequential_breaks_ascend_and_cover_every_value():
    values = [3.2, 10.0, 55.1, None]
    s = maps.sequential(values, "%")
    assert s.breaks == sorted(s.breaks) and len(s.breaks) == 4
    assert s.index(3.2) == 0 and s.index(55.1) == 3
    assert s.index(None) is None and s.css(None) == "map-none"
    assert [x["css"] for x in s.legend()] == [f"map-seq-{i}" for i in range(5)]


def test_a_single_value_or_no_values_do_not_break_the_scale():
    assert len(maps.sequential([5.0]).breaks) == 4
    assert len(maps.sequential([None, None]).breaks) == 4
    assert len(maps.diverging([0.0]).breaks) == 4


def test_diverging_breaks_are_symmetric_around_zero():
    for scale in (maps.diverging([-12, 4, 25]), maps.party_margin([-50.5, 66.2])):
        b = scale.breaks
        assert b == sorted(b) and b[0] == -b[3] and b[1] == -b[2]
        assert scale.index(0) == 2  # zero is in the middle class
    margin = maps.party_margin([-50.5, 66.2])
    assert margin.breaks == [-40, -10, 10, 40]
    texts = [x["text"] for x in margin.legend()]
    assert texts[0] == "Republican by 40+ points" and texts[2] == "within 10 points"


def test_hidden_values_are_never_the_lowest_class():
    s = maps.sequential([0.0, 10.0, None])
    assert s.css(0.0) == "map-seq-0" and s.css(None) == "map-none"


# --- one map -------------------------------------------------------------------------


def test_county_map_names_every_county_and_marks_hidden_ones():
    values = {c: float(i) for i, c in enumerate(COUNTIES)}
    values["Kent"] = None
    m = maps.county_map("t", "Test", values, maps.sequential(list(values.values())),
                        maps.fmt_pct(0), link="county_page", none_text="hidden")  # fmt: skip
    by_name = {c["name"]: c for c in m["counties"]}
    assert set(by_name) == set(COUNTIES)
    assert by_name["Kent"]["css"] == "map-none" and by_name["Kent"]["label"] == "Kent: hidden"
    assert by_name["Prince George's"]["slug"] == slugify("Prince George's") == "prince-georges"
    assert by_name["Allegany"]["label"] == "Allegany: 0%"
    assert m["none"] == "hidden"
    assert maps.county_map("t", "T", {c: 1.0 for c in COUNTIES}, maps.sequential([1.0]),
                           maps.fmt_pct())["none"] is None  # fmt: skip


def test_trends_shift_map_hatches_missing_counties_and_links_to_the_trends_page():
    rows = [
        {"county": "Allegany", "shift": -12.4},
        {"county": "Kent", "shift": 3.2},
        {"county": "Montgomery", "shift": None},
    ]
    m = maps.trends_shift_map(rows)
    by_name = {c["name"]: c for c in m["counties"]}
    assert m["link"] == "href"
    assert by_name["Allegany"]["href"] == "/results/county/allegany/"
    assert by_name["Allegany"]["label"] == "Allegany: toward Republicans, 12 points"
    assert by_name["Kent"]["label"] == "Kent: toward Democrats, 3 points"
    assert by_name["Montgomery"]["css"] == "map-none"
    assert by_name["Talbot"]["css"] == "map-none"  # no row at all
    assert by_name["Kent"]["css"].startswith("map-party-")
    assert m["none"] == "no comparison"
    assert maps.fmt_shift(0.3) == "no change"
    assert maps.fmt_shift(-1.2) == "toward Republicans, 1 point"


def test_margin_labels_name_the_party():
    assert maps.fmt_margin(43.9) == "Democrats +44 points"
    assert maps.fmt_margin(-50.5) == "Republicans +50 points"
    assert maps.fmt_margin(0.2) == "even"


def test_mail_return_maps_are_green_not_blue():
    # Blue is the Democrats' colour on the site, so a blue return-rate map could read as
    # partisan; the return maps use a green ramp, and the other sequential maps keep theirs.
    rows = [{"county": c, "sent": 100, "received": 10 + i} for i, c in enumerate(COUNTIES)]
    (m,) = maps.turnout_live_maps(rows, "October 17")
    assert [x["css"] for x in m["legend"]] == [f"map-green-{i}" for i in range(5)]
    assert {c["css"] for c in m["counties"]} <= {f"map-green-{i}" for i in range(5)}
    assert maps.sequential([1.0, 2.0]).kind == "seq"


def test_certified_turnout_maps_are_green_not_blue():
    rows = [{"county": c, "counted": 100, "counted_by_mode": {"vote-by-mail": 20 + i},
             "mail_voting": {"received": 40, "rejected": 1 + i % 3}}
            for i, c in enumerate(COUNTIES)]  # fmt: skip
    turnout = {c: 50.0 + i for i, c in enumerate(COUNTIES)}
    certified = maps.turnout_certified_maps(rows, turnout)
    assert [m["title"] for m in certified] == ["Turnout", "Voted by mail", "Mail ballots rejected"]
    for m in certified:
        assert [x["css"] for x in m["legend"]] == [f"map-green-{i}" for i in range(5)]


def test_every_map_colour_class_is_styled():
    from pathlib import Path

    css = (Path(maps.__file__).parent / "static" / "maps.css").read_text()
    for kind in ("seq", "div", "party", "green"):
        for i in range(5):
            assert f"--{kind}-{i}:" in css
            assert f".map-{kind}-{i} " in css
            assert f".map-key.map-{kind}-{i} " in css


def test_turnout_maps_skip_a_measure_no_county_has():
    rows = [{"county": c, "counted": 100, "counted_by_mode": {"vote-by-mail": 30},
             "mail_voting": {"received": 40, "rejected": 1}} for c in COUNTIES]  # fmt: skip
    titles = [m["title"] for m in maps.turnout_certified_maps(rows, {})]
    assert titles == ["Voted by mail", "Mail ballots rejected"]
    with_turnout = maps.turnout_certified_maps(rows, {c: 70.0 for c in COUNTIES})
    assert with_turnout[0]["title"] == "Turnout"


# --- the pages -----------------------------------------------------------------------

needs_db = pytest.mark.skipif(not DB_PATH.exists(), reason="skipjack.db not built")
client = TestClient(app)


def map_titles(html: str) -> list[str]:
    return re.findall(r'<figure class="county-map" data-map="[^"]+" data-title="([^"]+)"', html)


def assert_outlines_once(html: str) -> None:
    assert html.count('class="map-defs"') == 1
    for fips in COUNTY_FIPS.values():
        assert html.count(f'<path id="md-{fips}"') == 1


@pytest.fixture
def home_today(monkeypatch):
    """Pin the day the home page picks its lead on, with GG26's turnout as it was before
    its certified reports (dated 2026-12-03)."""
    from datetime import date

    from skipjack.pipeline.turnout import ELECTIONS
    from skipjack.web.routes import home

    def pin(day: str) -> None:
        monkeypatch.setattr(home, "_today", lambda: date.fromisoformat(day))
        monkeypatch.setattr(ELECTIONS["GG26"], "certified", False)

    return pin


@needs_db
def test_home_has_a_locator_map_linking_to_every_county(home_today):
    home_today("2026-09-01")  # before any GG26 snapshot: the registration lead
    html = client.get("/").text
    assert map_titles(html) == ["Registration advantage among active voters"]
    assert_outlines_once(html)
    for county in COUNTIES:
        assert f'href="/voters/county/{slugify(county)}/"' in html


@needs_db
def test_home_leads_with_mail_and_early_voting_while_an_election_is_under_way(home_today):
    from skipjack.web import turnout as qt
    from skipjack.web.db import get_db

    home_today("2026-10-24")
    html = client.get("/").text
    # the pinned day picks the lead, not the data: the same-day map is drawn only while the
    # same-day and early-voting reports count the same days (not once election day is in)
    with get_db() as conn:
        same_days = qt.same_day(conn, "GG26")["as_of"] == qt.early_voting(conn, "GG26")["as_of"]
    # one tab panel each for the mail-in ballots, early voting and same-day registration,
    # each with its own map; the outlines drawn once
    assert map_titles(html) == ["Mail ballots returned", "Early voters"] + (
        ["Same-day registration"] if same_days else []
    )
    assert_outlines_once(html)
    assert html.count("data-tab=") == 3 and "static/tabs.js" in html
    assert "2026 general election: ballots so far" in html
    for label in ("mail-in ballot requests", "ballots sent", "received back", "early voters"):
        assert label in html
    for county in COUNTIES:
        assert f'href="/turnout/gg26/county/#county-{slugify(county)}"' in html
        # the same-day map links to its own page's county rows
        if same_days:
            assert f'href="/turnout/gg26/same-day/#county-{slugify(county)}"' in html
    assert 'href="/turnout/gg26/same-day/"' in html
    assert "<dt>days to election day</dt><dd>10</dd>" in html


@needs_db
def test_the_home_lead_s_already_voted_is_the_two_families_summed(home_today):
    from datetime import date

    from skipjack.web import turnout as qt
    from skipjack.web.db import get_db
    from skipjack.web.routes.home import home_context

    home_today("2026-10-24")  # GG26 in flight
    with get_db() as conn:
        lead = home_context(conn, date(2026, 10, 24))["lead"]
        received = qt.headline(conn, "GG26")["sent-returned"]["received"]
        early = qt.early_voting(conn, "GG26")
    voted = received + early["total"]
    assert lead["figures"][0]["value"] == f"{voted:,}"
    # approximate, since the denominator is the early-voting report's eligible actives
    assert lead["figures"][1]["value"] == f"~{round(voted / early['eligible'] * 100)}%"
    assert [p["id"] for p in lead["panels"]] == ["mail", "early", "same-day"]


@needs_db
def test_the_home_lead_s_same_day_tab_lines_up_with_the_earlier_generals(home_today):
    from datetime import date

    from skipjack.web import turnout as qt
    from skipjack.web.db import get_db
    from skipjack.web.routes.home import home_context

    home_today("2026-10-24")  # GG26 in flight
    with get_db() as conn:
        lead = home_context(conn, date(2026, 10, 24))["lead"]
        sd = qt.same_day(conn, "GG26")
    panel = lead["panels"][-1]
    assert panel["tiles"][0]["value"] == sd["total"]
    by_code = {r["code"]: r for r in sd["comparison"]}
    sentence = panel["sentences"][0]
    assert f"{sd['total']:,} Marylanders" in sentence
    assert f"{by_code['GG22']['through']:,} in the 2022 general election" in sentence
    assert f"{by_code['PG24']['through']:,} in the 2024 general election" in sentence


def _results_live():
    from skipjack.web import results_unofficial as qu
    from skipjack.web.db import get_db

    with get_db() as conn:
        return any(e["code"] == "GG26" for e in qu.live_elections(conn))


@needs_db
@pytest.mark.skipif(not _results_live(), reason="no live GG26 unofficial count in the database")
def test_home_leads_with_the_unofficial_count_once_election_day_has_come(home_today):
    home_today("2026-11-06")
    html = client.get("/").text
    # a tab each for the statewide contests with both parties, each with its own margin map
    assert map_titles(html) == ["Democratic minus Republican"] * 3
    assert len(set(re.findall(r'data-map="(results-margin-[^"]+)"', html))) == 3
    assert_outlines_once(html)
    assert html.count("data-tab=") == 3 and "static/tabs.js" in html
    assert "2026 General Election: unofficial results" in html
    assert "Unofficial and incomplete." in html and "ahead so far" in html
    assert "ballots so far" not in html
    # each county links to its row on the contest page; the panel links to the page itself
    assert 'href="/results/gg26/governor-lt-governor-all/#county-montgomery"' in html
    assert 'href="/results/gg26/governor-lt-governor-all/"' in html


@needs_db
@pytest.mark.skipif(not _results_live(), reason="no live GG26 unofficial count in the database")
def test_home_lead_s_unofficial_panels_carry_the_count_and_no_winner():
    from datetime import date

    from skipjack.web import results_unofficial as qu
    from skipjack.web.db import get_db
    from skipjack.web.routes.home import home_context

    with get_db() as conn:
        ctx = home_context(conn, date(2026, 11, 6))
        gov = qu.contest(conn, "GG26", "governor-lt-governor-all")
    lead = ctx["lead"]
    assert [p["label"] for p in lead["panels"]][0] == "Governor / Lt. Governor"
    first = lead["panels"][0]["tiles"][0]
    leader = next(c for c in gov["candidates"] if not c["write_in"])
    assert first["sub"] == f"{leader['total']:,} votes"
    assert first["value_text"] == f"{leader['share']:.1f}%"
    assert "Unofficial count as of" in ctx["now"]
    assert "winner" not in " ".join(s for p in lead["panels"] for s in p["sentences"]).lower()


@needs_db
def test_home_still_leads_with_ballots_so_far_before_election_day(home_today):
    home_today("2026-11-02")  # the count only exists from election day on
    html = client.get("/").text
    assert "ballots so far" in html and "unofficial results" not in html


@needs_db
def test_registration_month_has_three_maps():
    html = client.get("/voters/month/2026-08/").text
    assert map_titles(html) == [
        "Democratic minus Republican",
        "Unaffiliated share",
        "Change over a year",
    ]
    assert_outlines_once(html)
    assert 'aria-label="Montgomery: Democrats +' in html


@needs_db
def test_the_first_month_has_no_change_map():
    first = client.get("/voters/").text  # just to have a report; pick the oldest month
    dates = re.findall(r'value="/voters/month/(\d{4}-\d{2})/"', first)
    html = client.get(f"/voters/month/{min(dates)}/").text
    assert "Change over a year" not in map_titles(html)


@needs_db
@pytest.mark.parametrize(
    "url,titles",
    [
        # certified, with the board's by-party county sheet (read from its pdf print)
        ("/turnout/gg26/county/", ["Turnout", "Voted by mail", "Mail ballots rejected"]),
        ("/turnout/pg24/county/", ["Turnout", "Voted by mail", "Mail ballots rejected"]),
    ],
)
def test_turnout_county_maps_link_to_rows_on_the_page(url, titles):
    html = client.get(url).text
    assert map_titles(html) == titles
    for slug in set(re.findall(r'href="#county-([a-z-]+)"', html)):
        assert f'id="county-{slug}"' in html


@needs_db
def test_district_turnout_pages_have_no_county_map():
    assert map_titles(client.get("/turnout/pg24/congressional/").text) == []


@needs_db
def test_young_and_race_maps():
    young = client.get("/voters/young/").text
    assert map_titles(young) == ["Change in new young registrants", "Change in Republican share"]
    assert "too few to compare" in young  # small counties are hatched, not drawn as zero
    race = client.get("/voters/race/").text
    titles = map_titles(race)
    assert titles[:5] == ["White", "Black", "Hispanic", "Asian", "Other or multiracial"]
    assert titles[5] == "Estimated Black share minus the Census"
    assert_outlines_once(race)
    for slug in set(re.findall(r'href="#county-([a-z-]+)"', race)):
        assert f'id="county-{slug}"' in race


# --- results maps --------------------------------------------------------------------


def _contest(kind, candidates, county_rows, has_against=False):
    return {
        "election": {"kind": kind},
        "candidates": candidates,
        "county_rows": county_rows,
        "has_against": has_against,
    }


def _county(m, name):
    return next(c for c in m["counties"] if c["name"] == name)


def test_results_map_primary_shows_the_winners_share_and_hatches_missing_counties():
    contest = _contest(
        "primary",
        [
            {"name": "Moore", "party": "DEM", "winner": True},
            {"name": "Felber", "party": "DEM", "winner": False},
        ],
        [
            {"county": "Allegany", "cells": [75, 25], "total": 100},
            {"county": "Garrett", "cells": [30, 70], "total": 100},
        ],
    )
    (m,) = maps.results_map(contest)
    assert m["id"] == "results-share" and m["title"] == "Winner's share: Moore"
    assert m["link"] == "row" and len(m["counties"]) == 24
    assert _county(m, "Allegany")["label"] == "Allegany: 75.0%"
    assert _county(m, "Garrett")["label"] == "Garrett: 30.0%"  # the SBE's winner, not the leader
    assert _county(m, "Allegany")["css"] != _county(m, "Garrett")["css"]
    montgomery = _county(m, "Montgomery")
    assert (
        montgomery["css"] == "map-none"
        and montgomery["label"] == "Montgomery: not on the ballot, or no votes cast"
    )
    assert m["none"] == "not on the ballot, or no votes cast"


def test_results_map_general_shows_the_party_margin():
    contest = _contest(
        "general",
        [
            {"name": "Harris", "party": "DEM", "winner": True},
            {"name": "Trump", "party": "REP", "winner": False},
            {"name": "Write-ins", "party": "", "winner": False},
        ],
        [
            {"county": "Allegany", "cells": [30, 60, 10], "total": 100},
            {"county": "Montgomery", "cells": [80, 10, 10], "total": 100},
            {"county": "Garrett", "cells": [0, 0, 0], "total": 0},
        ],
    )
    (m,) = maps.results_map(contest)
    assert m["id"] == "results-margin"
    assert _county(m, "Allegany")["label"] == "Allegany: Republicans +30 points"
    assert _county(m, "Montgomery")["label"] == "Montgomery: Democrats +70 points"
    assert _county(m, "Garrett")["css"] == "map-none"  # no votes: not a zero margin
    assert _county(m, "Allegany")["css"].startswith("map-party-")
    assert any("Republican" in item["text"] for item in m["legend"])


def test_results_map_general_without_two_parties_shows_the_leaders_share():
    contest = _contest(
        "general",
        [
            {"name": "A", "party": "DEM", "winner": True},
            {"name": "B", "party": "UNA", "winner": False},
        ],
        [{"county": "Allegany", "cells": [60, 40], "total": 100}],
    )
    (m,) = maps.results_map(contest)
    assert m["id"] == "results-share" and m["title"] == "Winner's share: A".replace(
        "Winner", "Leader"
    )
    assert _county(m, "Allegany")["label"] == "Allegany: 60.0%"


def test_results_map_retention_questions_have_no_map():
    contest = _contest("general", [{"name": "J", "party": "JUD", "winner": True}],
                       [{"county": "Allegany", "cells": [5], "total": 5}], has_against=True)  # fmt: skip
    assert maps.results_map(contest) == []
    assert maps.results_map(_contest("general", [], [])) == []


def test_results_map_on_real_contests():
    if not DB_PATH.exists():
        pytest.skip("skipjack.db is not built")
    import sqlite3

    from skipjack.web import results

    conn = sqlite3.connect(DB_PATH)
    try:
        if not conn.execute("SELECT 1 FROM results_county LIMIT 1").fetchone():
            pytest.skip("no results rows")
        pres = results.contest(conn, "PG24", "president-vice-pres-all")
        gov = results.contest(conn, "GP26", "governor-lt-governor-dem")
    finally:
        conn.close()
    (margin,) = maps.results_map(pres)
    assert _county(margin, "Montgomery")["label"].startswith("Montgomery: Democrats +")
    assert _county(margin, "Garrett")["label"].startswith("Garrett: Republicans +")
    (share,) = maps.results_map(gov)
    assert not any(c["css"] == "map-none" for c in share["counties"])
