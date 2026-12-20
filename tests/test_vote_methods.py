"""Tests for the vote-method figures (web/vote_methods.py) and their pages."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from skipjack.models import SCHEMA_SQL
from skipjack.pipeline import results as pipeline
from skipjack.web import vote_methods as vm
from skipjack.web.app import create_app
from skipjack.web.db import DB_PATH
from skipjack.web.routes import results as results_route

from test_results_routes import add


def test_every_vote_type_the_pipeline_reads_has_a_method():
    stems = {
        stem
        for e in pipeline.RESULTS_ELECTIONS.values()
        if e.kind == "general"
        for _, stem in e.vote_types
    }
    assert stems <= set(vm.METHOD_OF_STEM)
    assert set(vm.METHOD_OF_STEM.values()) == set(vm.METHODS)


def test_an_unknown_vote_type_fails_loudly():
    with pytest.raises(vm.UnknownVoteType, match="'curbside'"):
        vm.method_of("curbside")


def test_pct_prints_whole_shares_and_a_sliver():
    assert (vm.pct(0), vm.pct(0.3), vm.pct(0.5), vm.pct(49.6)) == ("0%", "<1%", "0%", "50%")


@pytest.fixture
def conn(monkeypatch):
    """Two generals in Allegany and Garrett, the 2020 labels in the presidential year, plus a
    primary and a down-ballot contest that must not count."""
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQL)
    for county, k in (("Allegany", 1), ("Garrett", 2)):
        add(c, "PG20", county, "all", "President - Vice Pres", "",
            [("Biden", "DEM", True, {"election_day": 10 * k, "early_voting": 20 * k, "by_mail": 30 * k, "by_mail_2": 30 * k, "prov": 10 * k}),
             ("Trump", "REP", False, {"election_day": 0, "early_voting": 0, "by_mail": 0, "by_mail_2": 0, "prov": 0})])  # fmt: skip
        add(c, "GG22", county, "all", "Governor / Lt. Governor", "",
            [("Moore", "DEM", True, {"early": 25 * k, "election_night": 50 * k, "mail_in_1": 20 * k, "provisional": 5 * k})])  # fmt: skip
        add(c, "GG22", county, "all", "Sheriff", "", [("Sal", "REP", True, {"early": 999})])
        add(c, "GP26", county, "dem", "Governor / Lt. Governor", "", [("Moore", "DEM", True, {"early": 999})])  # fmt: skip

    @contextmanager
    def fake_get_db():
        yield c

    monkeypatch.setattr(results_route, "get_db", fake_get_db)
    yield c
    c.close()


def test_load_folds_the_labels_and_sums_the_state(conn):
    data = vm.load(conn)
    assert [e["code"] for e in data["elections"]] == ["PG20", "GG22"]
    assert [e["race"] for e in data["elections"]] == ["president", "governor"]
    state, allegany = data["places"][0], vm.place(data, "allegany")
    assert state["name"] == "Maryland" and state["slug"] is None
    # the two mail canvasses are one method; the sheriff and the primary are not counted
    assert allegany["rows"][0]["votes"] == {
        "election_day": 10,
        "early": 20,
        "mail": 60,
        "provisional": 10,
    }
    assert state["rows"][1] == {
        "votes": {"election_day": 150, "early": 75, "mail": 60, "provisional": 15},
        "total": 300,
    }


def test_the_figures_stack_election_day_at_the_bottom_and_filter_by_race(conn):
    data = vm.load(conn)
    allegany = vm.place(data, "allegany")
    every = vm.figure(data["elections"], allegany, "all")
    assert len(every["columns"]) == 2
    first = every["columns"][0]
    assert [s["method"] for s in first] == list(vm.METHODS)
    assert first[0]["y"] > first[1]["y"] > first[2]["y"] > first[3]["y"]
    assert first[2]["title"] == "2020 president, mail: 60% (60 of 100 votes)"
    assert first[2]["label"]["text"] == "60%"
    assert first[3]["label"] is None  # provisional carries no share inside it
    assert [lb["text"] for lb in every["end_labels"]] == [
        "Provisional 5%", "Mail 20%", "Early voting 25%", "Election Day 50%",
    ]  # fmt: skip
    # on a phone, a bar per election, oldest at the top, Election Day at the left
    narrow = every["narrow"]
    assert [r["label"] for r in narrow["rows"]] == ["2020 Pres", "2022 Gov"]
    bar = narrow["rows"][0]["segments"]
    assert [s["method"] for s in bar] == list(vm.METHODS)
    assert bar[0]["x"] < bar[1]["x"] < bar[2]["x"] < bar[3]["x"]
    assert bar[3]["x"] + bar[3]["w"] <= narrow["width"] - vm.NARROW_RIGHT
    assert bar[2]["title"] == "2020 president, mail: 60% (60 of 100 votes)"
    assert bar[2]["label"]["text"] == "60%" and bar[3]["label"] is None
    assert narrow["rows"][0]["label_y"] < narrow["rows"][1]["label_y"]
    governor = vm.figure(data["elections"], allegany, "governor")
    assert [t["year"] for t in governor["x_ticks"]] == [2022]
    assert [r["label"] for r in governor["narrow"]["rows"]] == ["2022 Gov"]
    assert governor["x_ticks"][0]["race"] == "Gov"
    state = vm.place(data, None)
    small = vm.small(data["elections"], allegany, "all", state)
    assert (small["from_share"], small["to_share"]) == ("10%", "50%")
    assert (small["state_from_share"], small["state_to_share"]) == ("10%", "50%")
    assert small["shift"] == "Election Day voting fell about as fast as statewide"
    assert small["columns"][0][2]["title"] == "2020 president, mail: 60%"
    assert vm.small(data["elections"], allegany, "governor", state)["shift"] is None  # one column


def test_shift_words_compare_the_fall_in_election_day_with_the_state():
    assert vm.shift_words(40, 30) == "Election Day voting fell faster than statewide"
    assert vm.shift_words(20, 30) == "Election Day voting fell slower than statewide"
    assert vm.shift_words(33, 30) == "Election Day voting fell about as fast as statewide"
    assert vm.shift_words(-2, 30) == "Election Day voting didn't fall, unlike statewide"


def test_end_labels_never_overlap():
    row = {"votes": {"election_day": 97, "early": 1, "mail": 1, "provisional": 1}, "total": 100}
    labels = vm._end_labels(row, lambda v: 260 - 2.5 * v, 600)
    ys = [lb["y"] for lb in labels]
    assert all(b - a >= vm.END_GAP for a, b in zip(ys, ys[1:]))


def test_methods_page_and_county_section(conn):
    client = TestClient(create_app())
    html = client.get("/results/methods/").text
    assert "<h1>How Marylanders vote</h1>" in html
    assert 'href="/results/county/allegany/voting/#methods"' in html
    assert 'href="/results/county/garrett/voting/#methods"' in html
    assert "every general election from 2020 to 2022" in " ".join(html.split())
    assert html.count("data-method-filter hidden") == 1  # the script reveals it
    assert 'data-variant="governor" hidden' in html
    assert "2020 president, mail: 60% (180 of 300 votes)" in html  # the state's
    assert html.count('class="method-narrow"') == html.count('class="method-wide"') == 3
    assert "/static/vote_methods.js" in html
    assert "Election Day voting fell about as fast as statewide" in html
    assert "method-flag" not in html and "Election Day 10% in 2020" not in html
    county = client.get("/results/county/allegany/voting/").text
    assert '<h2 id="methods">How votes were cast</h2>' in county
    assert 'href="/results/methods/"' in county
    overview = client.get("/results/county/allegany/").text
    assert 'id="methods"' not in overview and "on Election Day" in overview  # its card's line
    assert 'href="/results/methods/"' in client.get("/results/").text


def test_the_nav_offers_voting_methods_under_results(conn):
    text = TestClient(create_app()).get("/about").text
    results = text[text.index("<summary>Results</summary>") :]
    results = results[: results.index("</details>")]
    assert 'href="/results/methods/"' in results
    assert (
        '<summary class="current">Results</summary>'
        in TestClient(create_app()).get("/results/methods/").text
    )


def test_methods_page_404s_without_a_general(monkeypatch):
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQL)

    @contextmanager
    def fake_get_db():
        yield c

    monkeypatch.setattr(results_route, "get_db", fake_get_db)
    assert TestClient(create_app()).get("/results/methods/").status_code == 404


@pytest.fixture
def real():
    if not DB_PATH.exists():
        pytest.skip("skipjack.db is not built")
    c = sqlite3.connect(DB_PATH)
    try:
        n = c.execute("SELECT COUNT(*) FROM results_county").fetchone()[0]
    except sqlite3.OperationalError:
        n = 0
    if not n:
        c.close()
        pytest.skip("skipjack.db has no results rows")
    yield c
    c.close()


def test_real_every_general_and_county_has_a_row(real):
    data = vm.load(real)
    assert [e["year"] for e in data["elections"]][:2] == [2008, 2010]
    assert len(data["places"]) == 25
    for p in data["places"]:
        assert all(p["rows"]), p["name"]
    montgomery = vm.place(data, "montgomery")
    pg08 = montgomery["rows"][0]
    assert pg08["votes"]["early"] == 0  # no early voting before 2010
    assert round(vm.share(pg08, "election_day"), 1) == 87.1


def _row(ed, early, mail, prov):
    return {"votes": {"election_day": ed, "early": early, "mail": mail, "provisional": prov},
            "total": ed + early + mail + prov}  # fmt: skip


def test_the_gap_is_the_share_that_would_have_to_change_method():
    state = _row(50, 25, 20, 5)
    assert vm.gap(state, state) == 0
    # 20 points moved from mail to Election Day: a gap of 20, not 40
    assert vm.gap(_row(70, 25, 0, 5), state) == pytest.approx(20)
    assert (vm.signed(17.4), vm.signed(-6.5), vm.signed(0.4), vm.signed(-0.4)) == ("+17", "−6", "0", "0")  # fmt: skip
    assert (vm.points(1.2), vm.points(-0.6), vm.points(17)) == ("1 point", "1 point", "17 points")


def test_differences_order_flag_and_share_one_scale(conn):
    data = vm.load(conn)
    d = vm.differences(data)
    assert [e["key"] for e in d["elections"]] == ["gg22", "pg20"]  # newest first
    pg20 = d["elections"][1]
    # in 2020 Allegany's mix is the state's, Garrett's twice as large and the same: no gap
    assert all(r["gap_text"] == "0" and not r["differs"] for r in pg20["rows"])
    assert pg20["lead"].endswith("No county differed from the state by 10 points or more.")
    assert d["elections"][0]["plot"]["ticks"] == pg20["plot"]["ticks"]


def test_differences_rank_and_lead():
    elections = [{"code": "GG22", "year": 2022, "race": "governor"}]
    state, far, near = _row(500, 250, 200, 50), _row(80, 10, 10, 0), _row(48, 26, 21, 5)
    data = {"elections": elections, "places": [
        {"name": "Maryland", "slug": None, "rows": [state]},
        {"name": "Near", "slug": "near", "rows": [near]},
        {"name": "Far", "slug": "far", "rows": [far]},
    ]}  # fmt: skip
    e = vm.differences(data)["elections"][0]
    assert [r["name"] for r in e["rows"]] == ["Far", "Near"]
    assert (e["rows"][0]["gap_text"], e["rows"][0]["differs"]) == ("30", True)
    assert e["rows"][0]["diffs"] == ["+30", "−15", "−10", "−5"]
    assert e["lead"] == (
        "In 2022, Far was furthest from the state's mix: 30 points more of its votes were cast "
        "on Election Day. One county differed from the state by 10 points or more."
    )
    plot = e["plot"]
    assert plot["ticks"][0]["label"] == "−30" and plot["ticks"][-1]["label"] == "+30"
    far_dots = plot["rows"][0]["dots"]
    assert far_dots[-1]["method"] == "election_day"  # the largest difference drawn on top
    assert far_dots[-1]["x"] == plot["right"]
    assert far_dots[-1]["title"] == "Far, 2022: Election Day 80.0% (state 50.0%)"


def test_methods_page_has_the_differ_section(conn):
    html = TestClient(create_app()).get("/results/methods/").text
    assert '<h2 id="differ">Where counties differ</h2>' in html
    assert "data-election-picker hidden" in html  # the script reveals it
    assert '<option value="gg22">2022 governor</option>' in html
    assert '<div data-election="pg20" hidden>' in html
    assert "Average gap since 2010" in html
