"""Tests for the rejected-ballot figures (web/rejections.py) and their pages."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from skipjack.models import SCHEMA_SQL
from skipjack.web import rejections as rj
from skipjack.web.app import create_app
from skipjack.web.db import DB_PATH
from skipjack.web.routes import results as results_route
from skipjack.web.routes import turnout as turnout_route

from test_results_routes import add


def put(c, code, family, as_of, county, measure, value, category="ALL"):
    c.execute(
        """INSERT INTO turnout_counts (source_id, as_of, election, family, geography, county,
               district, category, party, measure, value)
           VALUES (?, ?, ?, ?, 'county', ?, '', ?, 'ALL', ?, ?)""",
        (f"s-{code}-{family}-{as_of}", as_of, code, family, county, category, measure, value),
    )


def source(c, code, family, as_of):
    c.execute(
        """INSERT INTO turnout_sources (source_id, election, family, geography, as_of,
               source_url, source_name, fetch_date)
           VALUES (?, ?, ?, 'county', ?, ?, 'x', '2026-12-19')""",
        (
            f"s-{code}-{family}-{as_of}",
            code,
            family,
            as_of,
            f"https://example.org/{code}/{family}.pdf",
        ),
    )


@pytest.fixture
def conn(monkeypatch):
    """A 2022 general and a 2024 primary in Allegany and Garrett. GG22's mail report has an
    older snapshot that must be ignored; Garrett's primary provisional ballots are too few to
    compare."""
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQL)
    # mail: received, rejected
    for code, as_of, rows, reasons in (
        ("GG22", "2026-04-21", {"Allegany": (1000, 20), "Garrett": (1000, 2)},
         [("Late for election", 15), ("No signature", 5), ("Surrendered absentee ballot at polls", 2)]),
        ("PP24", "2024-06-07", {"Allegany": (500, 5), "Garrett": (500, 5)},
         [("Late for election", 10)]),
    ):  # fmt: skip
        source(c, code, rj.MAIL, as_of)
        for county, (received, rejected) in rows.items():
            put(c, code, rj.MAIL, as_of, county, "received", received)
            put(c, code, rj.MAIL, as_of, county, "rejected", rejected)
        for label, n in reasons:
            put(c, code, rj.MAIL, as_of, "", "rejected", n, category=label)
    put(c, "GG22", rj.MAIL, "2022-12-08", "Allegany", "received", 1)
    put(c, "GG22", rj.MAIL, "2022-12-08", "Allegany", "rejected", 1)
    # provisional: cast, in full, in part, rejected
    for code, as_of, rows, reasons in (
        ("GG22", "2026-04-21", {"Allegany": (100, 80, 10, 10), "Garrett": (200, 190, 5, 5)},
         [("01 - Applicant is not registered to vote", 15)]),
        ("PP24", "2024-06-07", {"Allegany": (100, 70, 0, 30), "Garrett": (10, 5, 0, 5)},
         [("03 - Applicant voted the wrong party primary ballot", 25),
          ("16 - Proof of residency was not timely received", 10)]),
    ):  # fmt: skip
        source(c, code, rj.PROVISIONAL, as_of)
        for county, (cast, full, part, rejected) in rows.items():
            for measure, v in (("cast", cast), ("accepted-in-full", full),
                               ("accepted-in-part", part), ("rejected", rejected)):  # fmt: skip
                put(c, code, rj.PROVISIONAL, as_of, county, measure, v)
        for label, n in reasons:
            put(c, code, rj.PROVISIONAL, as_of, "", "rejected", n, category=label)

    @contextmanager
    def fake_get_db():
        yield c

    monkeypatch.setattr(turnout_route, "get_db", fake_get_db)
    monkeypatch.setattr(results_route, "get_db", fake_get_db)
    yield c
    c.close()


def test_reason_keys_absorb_the_boards_renumbering_and_renaming():
    assert rj.reason_group(rj.MAIL, "No absentee ballot application") == "eligible"
    assert rj.reason_group(rj.MAIL, "No mail-in ballot application") == "eligible"
    # 2018 numbered proof of residency 15, later elections 16
    for label in (
        "15 - Proof of residency was not timely received",
        "16 - Proof of residency was not timely received",
    ):
        assert rj.reason_group(rj.PROVISIONAL, label) == "id"
    assert rj.reason_group(rj.PROVISIONAL, "GP26 Other Rejection") == "other"
    assert (
        rj.reason_group(
            rj.PROVISIONAL, "02 - Applicant returned a voted absentee ballot or already voted"
        )
        == "already_voted"
    )


def test_an_unknown_reason_fails_loudly():
    with pytest.raises(rj.UnknownReason, match="'Ate the ballot'"):
        rj.reason_group(rj.MAIL, "Ate the ballot")


def test_every_group_has_a_name_and_every_name_a_group():
    for f in rj.FAMILIES:
        assert set(rj.REASON_GROUPS[f].values()) == {g for g, _ in rj.REASON_ORDER[f]}


def test_rate_text():
    assert (rj.rate_text(0.456), rj.rate_text(0.999), rj.rate_text(1.94)) == (
        "0.46%",
        "1.0%",
        "1.9%",
    )


@pytest.mark.parametrize(
    ("pairs", "words"),
    [
        ([], None),
        ([(2.0, 1.0)], "Rejected more often than statewide"),
        ([(1.1, 1.0)], "Rejected about as often as statewide"),
        ([(1.25, 1.0), (0.75, 1.0)], "Rejected more often than statewide in 1 of 2 elections, less often in 1"),
        ([(0.5, 1.0), (0.5, 1.0), (1.0, 1.0)], "Rejected less often than statewide in 2 of 3 elections"),
        ([(1.2, 1.0), (0.8, 1.0)], "Rejected about as often as statewide"),
    ],
)  # fmt: skip
def test_compare_words_at_and_around_the_threshold(pairs, words):
    assert rj.compare_words(pairs) == words


def test_load_reads_the_latest_snapshot_and_sums_the_state(conn):
    data = rj.load(conn)
    # a primary before the general in the same year; oldest first
    assert [e["label"] for e in data["elections"]] == ["2022 general", "2024 primary"]
    state = data["places"][0]
    assert state["name"] == "Maryland"
    assert (state[rj.MAIL][0]["rejected"], state[rj.MAIL][0]["base"]) == (22, 2000)
    prov = state[rj.PROVISIONAL][1]
    assert (prov["base"], prov["full"], prov["part"], prov["rejected"]) == (110, 75, 0, 35)
    assert prov["full"] + prov["part"] + prov["rejected"] == prov["base"]
    garrett = rj.place(data, "garrett")
    assert garrett[rj.PROVISIONAL][1]["small"] and not garrett[rj.PROVISIONAL][0]["small"]
    assert data["reasons"][rj.MAIL][0] == {"late": 15, "signature": 5, "voted": 2}
    assert data["reasons"][rj.PROVISIONAL][1] == {"wrong_party": 25, "id": 10}


def test_small_counties_are_left_out_of_the_words(conn):
    data = rj.load(conn)
    garrett = rj.place(data, "garrett")
    plot = rj.small(data, garrett, rj.PROVISIONAL, "primary")
    assert plot["words"] is None and plot["columns"][0]["small"]
    dots = rj.county_dots(data, rj.PROVISIONAL, 1, 50.0)
    assert {r["name"]: r["side"] for r in dots["rows"]}["Garrett"] == "small"


def test_filters_select_by_kind(conn):
    data = rj.load(conn)
    state = data["places"][0]

    def labels(which):
        plot = rj.rate_bars(data["elections"], state[rj.MAIL], rj.MAIL, which)
        return [r["label"] for r in plot["rows"]]

    assert labels("general") == ["2022 general"]
    assert labels("primary") == ["2024 primary"]
    assert labels("all") == ["2022 general", "2024 primary"]


def test_the_landing_page(conn):
    client = TestClient(create_app())
    html = client.get("/turnout/rejections/").text
    assert "<h1>Rejected ballots</h1>" in html
    assert 'href="/turnout/rejections/mail/"' in html
    assert 'href="/turnout/rejections/provisional/"' in html
    assert "2022 general: 1.1% (22 of 2,000 received)" in html  # the state's mail rate
    assert "data-method-filter" not in html  # generals only; the filters are on each page
    assert "2024 primary:" not in html  # no primary bar; the sources still list them
    assert "Their provisional reports are included" in " ".join(html.split())
    assert "https://example.org/GG22/mail-voting.pdf" in html


def test_each_kind_has_its_own_page(conn):
    client = TestClient(create_app())
    mail = client.get("/turnout/rejections/mail/").text
    prov = client.get("/turnout/rejections/provisional/").text
    assert "<h1>Rejected mail-in ballots</h1>" in mail
    assert "<h1>Rejected provisional ballots</h1>" in prov
    for html in (mail, prov):
        assert html.count("data-method-filter hidden") == 1
        assert 'data-variant="primary" hidden' in html
        assert 'href="/results/county/allegany/voting/#rejections"' in html
        assert "/static/vote_methods.js" in html
        assert 'href="/turnout/rejections/">Rejected ballots</a>' in html  # breadcrumb
    assert "2022 general: 1.1% (22 of 2,000 received)" in mail
    assert 'href="/turnout/rejections/provisional/"' in mail
    assert 'href="/turnout/rejections/mail/"' in prov
    assert "Wrong party&#39;s primary ballot" in prov or "Wrong party's primary ballot" in prov
    assert "Wrong party" not in mail
    assert 'id="became"' in prov and 'id="became"' not in mail
    assert "Fewer than 50 cast" in " ".join(prov.split())
    assert "https://example.org/GG22/mail-voting.pdf" in mail
    assert "mail-voting.pdf" not in prov
    assert client.get("/turnout/rejections/absentee/").status_code == 404


def test_the_county_section_and_the_links(conn):
    client = TestClient(create_app())
    # a county's results-over-time page needs a result to exist
    add(conn, "GG22", "Allegany", "all", "Governor / Lt. Governor", "",
        [("Moore", "DEM", True, {"early": 25, "election_night": 50})])  # fmt: skip
    county = client.get("/results/county/allegany/voting/").text
    assert "<h1>Allegany: how people voted, over time</h1>" in county
    assert '<h2 id="rejections">Rejected ballots</h2>' in county
    assert 'href="/turnout/rejections/mail/"' in county
    assert 'id="rejections"' not in client.get("/results/county/allegany/").text
    assert "2022 general, Allegany: 2.0% (20 of 1,000 received)" in county
    assert "2022 general, Maryland: 1.1%" in county
    nav = client.get("/about").text
    turnout = nav[nav.index("Turnout</summary>") :]
    assert 'href="/turnout/rejections/"' in turnout[: turnout.index("</details>")]
    hub = client.get("/turnout/").text
    assert 'href="/turnout/rejections/mail/"' in hub
    assert 'href="/turnout/rejections/provisional/"' in hub
    assert rj.slugs(conn) == ["mail", "provisional"]


def test_the_page_404s_without_reports(monkeypatch):
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQL)

    @contextmanager
    def fake_get_db():
        yield c

    monkeypatch.setattr(turnout_route, "get_db", fake_get_db)
    client = TestClient(create_app())
    for url in ("/turnout/rejections/", "/turnout/rejections/mail/"):
        assert client.get(url).status_code == 404


@pytest.fixture
def real():
    if not DB_PATH.exists():
        pytest.skip("skipjack.db is not built")
    c = sqlite3.connect(DB_PATH)
    try:
        n = c.execute(
            "SELECT COUNT(*) FROM turnout_counts WHERE family IN ('mail-voting', 'provisional')"
        ).fetchone()[0]
    except sqlite3.OperationalError:
        n = 0
    if not n:
        c.close()
        pytest.skip("skipjack.db has no rejection rows")
    yield c
    c.close()


def test_real_every_printed_reason_has_a_group(real):
    for family, label in real.execute(
        """SELECT DISTINCT family, category FROM turnout_counts
           WHERE family IN ('mail-voting', 'provisional') AND county = ''
             AND measure = 'rejected' AND category != 'ALL'"""
    ):
        rj.reason_group(family, label)


def test_real_known_figures_and_reconciliation(real):
    data = rj.load(real)
    codes = [e["code"] for e in data["elections"]]
    state = data["places"][0]
    gg26 = state[rj.MAIL][codes.index("GG26")]
    assert (gg26["rejected"], gg26["base"]) == (2350, 510500)
    gp26 = state[rj.PROVISIONAL][codes.index("GP26")]
    assert (gp26["rejected"], gp26["base"]) == (8276, 46799)
    assert len(data["places"]) == 25
    for f in rj.FAMILIES:
        for i, row in enumerate(state[f]):
            if row is None:
                continue
            if f == rj.PROVISIONAL:
                assert row["full"] + row["part"] + row["rejected"] == row["base"], codes[i]
            if data["reasons"][f][i]:
                assert sum(data["reasons"][f][i].values()) == row["rejected"], (f, codes[i])


def test_cutoffs_are_a_quarter_of_the_states_share_not_points():
    assert rj.cutoffs(0.46) == {"state": "0.46%", "hi": "0.58%", "lo": "0.35%"}
    assert rj.cutoffs(20.0) == {"state": "20.0%", "hi": "25.0%", "lo": "15.0%"}


def test_the_county_comparison_prints_its_cutoffs(conn):
    client = TestClient(create_app())
    flat = " ".join(client.get("/turnout/rejections/mail/").text.split())
    # the state's mail rate in the 2022 general is 1.1% (22 of 2,000)
    assert "rejected 1.4% or more, a quarter above the state&#39;s share" in flat or (
        "rejected 1.4% or more, a quarter above the state's share" in flat
    )
    assert "Between 0.83% and 1.4%" in flat
    assert "not 25 percentage points" in flat
    assert "in the 2022 general, when the state rejected 1.1%, 1.4% or more counted" in flat
    add(conn, "GG22", "Allegany", "all", "Governor / Lt. Governor", "",
        [("Moore", "DEM", True, {"early": 25, "election_night": 50})])  # fmt: skip
    county = " ".join(client.get("/results/county/allegany/voting/").text.split())
    assert "when the state rejected 1.1% of mail-in ballots, 1.4% or more counted" in county
