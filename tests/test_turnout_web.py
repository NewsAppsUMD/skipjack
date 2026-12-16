"""Tests for the web turnout module: queries over the turnout tables.

The first half runs on made-up rows in an in-memory database. The db-backed section
(skipjack.db must be built) checks the real GG26 data by consistency — the pages and
headlines are read against whatever the committed rows sum to, since a certified
election's figures are fixed but an in-flight election's move with every snapshot.
"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from skipjack.models import SCHEMA_SQL
from skipjack.web import turnout
from skipjack.web.db import DB_PATH


@pytest.fixture(autouse=True)
def gg26_in_flight(monkeypatch):
    """Most tests here use GG26 as the election being run: as it was before its certified
    reports (dated 2026-12-03). A test of the real, certified GG26 sets it back."""
    from skipjack.pipeline.turnout import ELECTIONS

    monkeypatch.setattr(ELECTIONS["GG26"], "certified", False)


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQL)
    yield c
    c.close()


def add(conn, as_of, rows, source_id="s", family="sent-returned", election="GG26"):
    """Rows into the turnout tables; rows carry (geography, county, district, category,
    party, measure, value)."""
    for geography, county, district, category, party, measure, value in rows:
        conn.execute(
            """INSERT INTO turnout_sources
               (source_id, election, family, geography, as_of, source_url, source_name,
                document_title, fetch_date, sha256, extraction_method, checks_json, notes)
               VALUES (?, ?, ?, ?, ?, 'https://elections.maryland.gov/x.xlsx',
                'Maryland State Board of Elections', 'test', '2026-10-10T17:00:00+00:00',
                '', 'xlsx (calamine)', '{}', '')
               ON CONFLICT(source_id) DO NOTHING""",
            (source_id, election, family, geography, as_of),
        )
        conn.execute(
            """INSERT INTO turnout_counts
               (source_id, as_of, election, family, geography, county, district, category,
                party, measure, value)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                source_id,
                as_of,
                election,
                family,
                geography,
                county,
                district,
                category,
                party,
                measure,
                value,
            ),
        )


# county rows: two counties, two parties + totals, three measures
ALLEGANY = [
    ("county", "Allegany", "", "ALL", p, m, v)
    for p, m, v in [
        ("DEM", "sent", 2054),
        ("REP", "sent", 1701),
        ("OTH", "sent", 711),
        ("ALL", "sent", 4466),
        ("DEM", "received", 686),
        ("REP", "received", 544),
        ("OTH", "received", 212),
        ("ALL", "received", 1442),
        ("ALL", "accepted", 0),
    ]
]
WORCESTER = [
    ("county", "Worcester", "", "ALL", p, m, v)
    for p, m, v in [
        ("DEM", "sent", 2602),
        ("REP", "sent", 1816),
        ("OTH", "sent", 955),
        ("ALL", "sent", 5373),
        ("DEM", "received", 1023),
        ("REP", "received", 641),
        ("OTH", "received", 293),
        ("ALL", "received", 1957),
        ("ALL", "accepted", 0),
    ]
]


# --- congressional-district labels ------------------------------------------------------------


def test_the_district_label_normalizes_both_printed_spellings():
    """The xlsx sheets print 'Congressional District Code 01' where the PDF tables print
    '01'; both read as District 1. Anything not spelled as a numbered district passes
    through (Undetermined keeps its own name)."""
    assert turnout.district_label("Congressional District Code 01") == "District 1"
    assert turnout.district_label("01") == "District 1"
    assert turnout.district_label("Congressional District Code 08") == "District 8"
    assert turnout.district_label("8") == "District 8"
    assert turnout.district_label("Undetermined") == "Undetermined"


def test_the_district_sort_puts_the_districts_in_order_undetermined_last():
    """Districts sort by number whatever spelling the row prints; Undetermined is last."""
    raws = [
        "Congressional District Code 08",
        "01",
        "Undetermined",
        "Congressional District Code 02",
    ]
    labels = [turnout.district_label(r) for r in sorted(raws, key=turnout.district_sort)]
    assert labels == ["District 1", "District 2", "District 8", "Undetermined"]


# congressional-district rows: one district xlsx-spelled (sent-returned) and the same
# district PDF-spelled (requests), plus a second district and Undetermined
CD_ONE_SENT = [
    ("congressional", "", "Congressional District Code 01", "ALL", p, m, v)
    for p, m, v in [
        ("DEM", "sent", 32040),
        ("REP", "sent", 19045),
        ("OTH", "sent", 11871),
        ("ALL", "sent", 62956),
        ("DEM", "received", 10270),
        ("REP", "received", 5653),
        ("OTH", "received", 3043),
        ("ALL", "received", 18966),
        ("ALL", "accepted", 0),
    ]
]
CD_ONE_REQUESTED = [
    ("congressional", "", "01", "ALL", "ALL", "total", 5300),
    ("congressional", "", "01", "ALL", "ALL", "mailed", 4100),
    ("congressional", "", "01", "ALL", "ALL", "print-at-home", 250),
]
CD_TWO = [
    ("congressional", "", "02", "ALL", "ALL", "sent", 41000),
    ("congressional", "", "02", "ALL", "ALL", "received", 12000),
]
UNDETERMINED = [
    ("congressional", "", "Undetermined", "ALL", "ALL", "sent", 900),
    ("congressional", "", "Undetermined", "ALL", "ALL", "received", 100),
]


# --- congressional-district rows ---------------------------------------------------------------


def test_district_rows_join_the_two_printed_spellings(conn):
    """One election's files spell its districts two ways; the families join on the
    normalized label, so District 1 carries both the mail-in and the request figures."""
    add(conn, "2026-10-09", CD_ONE_SENT)
    add(conn, "2026-10-10", CD_ONE_REQUESTED, family="requests", source_id="s2")
    rows = {
        r["district"]: r for r in turnout.district_rows(conn, "GG26", "2026-10-09", "2026-10-10")
    }
    assert set(rows) == {"District 1"}
    assert len(rows) == 1
    row = rows["District 1"]
    # the xlsx-spelled sent-returned family and the pdf-spelled requests family met
    assert row["sent"] == 62956 and row["requests_total"] == 5300
    assert row["mailed"] == 4100 and row["dem_sent"] == 32040


def test_district_rows_order_and_undetermined(conn):
    """Rows come out District 1.. in number order whatever the spelling, Undetermined
    last."""
    add(conn, "2026-10-09", CD_TWO + UNDETERMINED + CD_ONE_SENT)
    rows = turnout.district_rows(conn, "GG26", "2026-10-09")
    assert [r["district"] for r in rows] == ["District 1", "District 2", "Undetermined"]
    # the Undetermined row itself: mail-in figures, and no request figures to join
    undetermined = rows[-1]
    assert undetermined["sent"] == 900 and undetermined["requests_total"] is None


def test_a_district_missing_from_a_snapshot_reads_as_unknown_not_zero(conn):
    """The county rule, at the district grain: an area absent from the newer snapshot
    is absent from the rows, not zeroed."""
    add(conn, "2026-10-09", CD_ONE_SENT + CD_TWO)
    add(conn, "2026-10-10", CD_TWO, source_id="s2")
    rows = turnout.district_rows(conn, "GG26", "2026-10-10")
    assert [r["district"] for r in rows] == ["District 2"]


# --- the certified CD table and the geography pages ---------------------------------------------


# PG24-style official-turnout sheet at CD grain: per-CD ballots by mode and the sheet's
# own eligible figure; a campaign-time sent-returned table that must stay off the page
CD_SHEET = [
    ("congressional", "", "01", "ALL", "ALL", m, v)
    for m, v in [
        ("election-day", 180852),
        ("early-voting", 153234),
        ("vote-by-mail", 81343),
        ("provisional", 11627),
        ("eligible", 562346),
    ]
]
CD_SHEET_TWO = [
    ("congressional", "", "Congressional District Code 02", "ALL", "ALL", m, v)
    for m, v in [
        ("election-day", 70000),
        ("early-voting", 60000),
        ("vote-by-mail", 50000),
        ("provisional", 2000),
        ("eligible", 500000),
    ]
]
CD_SHEET_UNDETERMINED = [
    ("congressional", "", "Undetermined", "ALL", "ALL", m, v)
    for m, v in [("provisional", 6393), ("eligible", 0)]
]
CD_CAMPAIGN_TRACKING = [
    ("congressional", "", "01", "ALL", "ALL", "sent", 300000),
    ("congressional", "", "01", "ALL", "ALL", "received", 100000),
]
# one county's certified county report: the county grain's figures of record
COUNTY_CANVASS = [("county", "Allegany", "", "ALL", "ALL", "total", 6048)]


def test_certified_district_rows_read_the_sheet(conn):
    """A certified election's CD table is its official-turnout sheet: ballots by mode,
    the sheet's own eligible figure, and the modes-over-eligible share the board
    computes itself. Where a certified report carries the CD grain, the counted ballots
    and the envelope dispositions join beside it. Campaign-time tallies at the same
    grain stay off the page."""
    add(
        conn,
        "2024-12-11",
        CD_SHEET + CD_SHEET_TWO + CD_SHEET_UNDETERMINED,
        family="official-turnout",
        election="PG24",
    )
    add(
        conn,
        "2024-12-07",
        CD_CAMPAIGN_TRACKING,
        family="sent-returned",
        source_id="s2",
        election="PG24",
    )
    # the certified counted-ballots and mail-in envelope reports, at their own days
    add(
        conn,
        "2024-12-05",
        [("congressional", "", "01", "ALL", "ALL", "total", 400000)],
        family="votes-accepted",
        source_id="s3",
        election="PG24",
    )
    add(
        conn,
        "2024-12-09",
        [("congressional", "", "01", "ALL", "ALL", "accepted", 50000)],
        family="mail-voting",
        source_id="s4",
        election="PG24",
    )
    rows = {
        r["district"]: r
        for r in turnout.certified_district_rows(
            conn,
            "PG24",
            {
                "official-turnout": "2024-12-11",
                "sent-returned": "2024-12-07",
                "votes-accepted": "2024-12-05",
                "mail-voting": "2024-12-09",
            },
        )
    }
    assert set(rows) == {"District 1", "District 2", "Undetermined"}
    one = rows["District 1"]
    assert one["cast"] == 180852 + 153234 + 81343 + 11627
    assert one["by_mode"]["election-day"] == 180852
    assert one["eligible"] == 562346
    # 427056 / 562346
    assert one["turnout"] == (180852 + 153234 + 81343 + 11627) / 562346
    # the certified reports at the CD grain read beside the sheet, each at its own day
    assert one["counted"] == 400000
    assert one["mail_voting"]["accepted"] == 50000
    # the two printed spellings joined: both districts, by number, Undetermined last
    assert [r["district"] for r in rows.values()] == ["District 1", "District 2", "Undetermined"]
    # a district whose sheet prints an eligible of 0 gets no percentage (Undetermined)
    assert rows["Undetermined"]["turnout"] is None
    assert rows["Undetermined"]["cast"] == 6393
    # the certified page reads the sheet, not the campaign tracking file
    assert all("sent" not in r for r in rows.values())


def test_publishable_geographies_gate_on_the_records(conn):
    """Which subpages an election gets: rows at the grain, and — for a certified
    election — its figures of record there, not the campaign-time tallies."""
    # the in-progress general: every campaign family publishes
    add(conn, "2026-10-09", ALLEGANY)
    add(conn, "2026-10-09", CD_ONE_SENT, source_id="s2")
    assert turnout.publishable_geographies(conn, "GG26") == ["county", "congressional"]
    # the certified primary: the sheet's CD table publishes, the campaign one does not
    add(
        conn,
        "2024-12-11",
        CD_SHEET,
        family="official-turnout",
        election="PG24",
        source_id="s3",
    )
    add(
        conn,
        "2024-11-01",
        CD_CAMPAIGN_TRACKING,
        family="sent-returned",
        election="GP26",
        source_id="s4",
    )
    # both certified elections' county reports are figures of record at the county grain,
    # so the county page publishes beside (or without) the CD one the sheet allows
    add(
        conn,
        "2024-12-11",
        COUNTY_CANVASS,
        family="county-canvass",
        election="PG24",
        source_id="s5",
    )
    add(
        conn,
        "2024-11-01",
        COUNTY_CANVASS,
        family="county-canvass",
        election="GP26",
        source_id="s6",
    )
    assert turnout.publishable_geographies(conn, "GP26") == ["county"]
    assert turnout.publishable_geographies(conn, "PG24") == ["county", "congressional"]


def test_elections_lists_gg26_with_its_snapshots(conn):
    add(conn, "2026-10-09", ALLEGANY + WORCESTER)
    add(conn, "2026-10-10", ALLEGANY + WORCESTER, source_id="s2")
    elections = turnout.elections(conn)
    assert [e["code"] for e in elections] == ["GG26"]
    assert elections[0]["name"] == "2026 general election"
    assert elections[0]["election_day"] == "2026-11-03"
    assert elections[0]["snapshots"]["sent-returned"] == ["2026-10-09", "2026-10-10"]


def test_statewide_totals_per_family(conn):
    add(conn, "2026-10-09", ALLEGANY + WORCESTER)
    headline = turnout.headline(conn, "GG26")
    assert headline["latest"] == "2026-10-09"
    # both categories' rows add up, and the printed-total rows never appear in the figures
    assert headline["sent-returned"]["sent"] == 9839  # 4466 + 5373
    assert headline["sent-returned"]["received"] == 3399  # 1442 + 1957
    assert "previous" not in headline["sent-returned"]  # no "change" without a previous


def test_headline_change_from_the_previous_snapshot(conn):
    add(conn, "2026-10-09", ALLEGANY + WORCESTER)
    add(conn, "2026-10-10", ALLEGANY + WORCESTER, source_id="s2")
    headline = turnout.headline(conn, "GG26")
    assert headline["latest"] == "2026-10-10"
    assert headline["previous"] == "2026-10-09"
    assert "change" in headline["sent-returned"]
    assert headline["sent-returned"]["change"]["sent"] == 0


def test_series_for_the_trend_charts(conn):
    add(conn, "2026-10-09", ALLEGANY + WORCESTER)
    add(conn, "2026-10-10", ALLEGANY + WORCESTER, source_id="s2")
    series = turnout.series(conn, "GG26", "sent-returned")
    assert series["dates"] == ["2026-10-09", "2026-10-10"]
    assert series["series"]["sent"] == [9839, 9839]
    assert series["series"]["received"] == [3399, 3399]
    assert series["series"]["accepted"] == [0, 0]


def test_county_rows_join_requests_and_sent_returned(conn):
    add(conn, "2026-10-09", ALLEGANY + WORCESTER)
    methods = [
        ("county", county, "", "ALL", "ALL", method, value)
        for county in ("Allegany", "Worcester")
        for method, value in [("agent", 1), ("mailed", 285), ("total", 286)]
    ]
    add(conn, "2026-10-09", methods, family="requests")
    rows = turnout.county_rows(conn, "GG26", "2026-10-09")
    assert [r["county"] for r in rows] == ["Allegany", "Worcester"]
    for r in rows:
        assert r["sent"] == (4466 if r["county"] == "Allegany" else 5373)
        assert r["received"] == (1442 if r["county"] == "Allegany" else 1957)
        assert r["requests_total"] == 286
        assert r["return_rate"] == (1442 / 4466 if r["county"] == "Allegany" else 1957 / 5373)


def test_a_county_missing_from_a_snapshot_reads_as_unknown_not_zero(conn):
    first = ALLEGANY + WORCESTER
    second = WORCESTER  # Allegany dropped from the newer snapshot (a partial file)
    add(conn, "2026-10-09", first)
    add(conn, "2026-10-10", second, source_id="s2")
    rows = {r["county"]: r for r in turnout.county_rows(conn, "GG26", "2026-10-10")}
    assert set(rows) == {"Worcester"}  # absent counties are absent, not zeroed


# --- the pages, against the real built db -----------------------------------------------------
needs_db = pytest.mark.skipif(not DB_PATH.exists(), reason="skipjack.db not built")


@needs_db
def test_turnout_pages_render_the_real_election(monkeypatch):
    """The real GG26 page is its page of record now: the board's certified reports dated
    2026-12-03, pinned here as the PG24 page's are. Its by-party county sheet, read from
    the pdf print (the workbook is unposted), gives the board's printed percentage and
    the county page's eligible voters and turnout; its congressional print gives the
    district page. The campaign-time hub (mail-in tiles,
    early voting, pace) is tested on fixtures, with GG26 in flight."""
    from fastapi.testclient import TestClient

    from skipjack.pipeline.turnout import ELECTIONS
    from skipjack.web.app import create_app

    monkeypatch.setattr(ELECTIONS["GG26"], "certified", True)
    client = TestClient(create_app())
    r = client.get("/turnout/")
    assert r.status_code == 200
    assert "2026 General Election" in r.text
    r = client.get("/turnout/gg26/")
    assert r.status_code == 200
    assert "Final turnout" in r.text
    assert "2,295,318" in r.text  # ballots cast
    assert "2,291,460" in r.text  # votes counted
    assert "604,393" in r.text  # early voting
    assert "1,092,299" in r.text  # Election Day
    assert "Election Day &middot;" in r.text  # the tile, AP style
    assert "510,413" in r.text  # vote by mail
    assert "88,213" in r.text  # provisional
    assert "508,150" in r.text  # mail-in accepted
    assert "53.5%" in r.text  # the board's printed percentage (53.46%)
    assert "/turnout/gg26/county/" in r.text
    county = client.get("/turnout/gg26/county/")
    assert county.status_code == 200
    assert "Eligible voters" in county.text
    assert "44,679" in county.text  # Allegany's eligible voters
    assert "49.8%" in county.text  # Allegany's printed 49.84%
    cd = client.get("/turnout/gg26/congressional/")
    assert cd.status_code == 200
    assert "590,497" in cd.text  # District 5's eligible voters
    assert "56.5%" in cd.text  # District 5's printed 56.52%
    assert "Undetermined" in cd.text
    # the legislative page reads the by-party sheet's print now, not the unofficial tallies
    leg = client.get("/turnout/gg26/legislative/")
    assert leg.status_code == 200
    assert "30,171" in leg.text and "52.0%" in leg.text  # District 1A's eligible and turnout
    assert "Early voters, share of eligible actives" not in leg.text
    assert "/downloads/turnout/GG26/early-voting" not in r.text
    assert client.get("/turnout/nope/").status_code == 404


@needs_db
def test_the_county_subpage_carries_the_county_table():
    """The mail-in table, with its party-split headers, moved off the hub onto the
    county subpage; it shows the county rows' own figures — the statewide totals stay
    on the hub's tiles."""
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app
    from skipjack.web.db import get_db

    client = TestClient(create_app())
    r = client.get("/turnout/gg26/county/")
    assert r.status_code == 200
    assert r.text.count("(Dem / Rep / other)") == 2
    assert "data-sortable" in r.text
    with get_db() as conn:
        headline = turnout.headline(conn, "GG26")
        rows = turnout.county_rows(
            conn,
            "GG26",
            headline["sent-returned"]["as_of"],
            requests_as_of=headline["requests"]["as_of"],
        )
    row = next(x for x in rows if x["sent"] is not None)
    assert f"{row['sent']:,}" in r.text


@needs_db
def test_the_district_subpages_read_the_report_that_published_their_grain():
    """GG26's CD page is campaign-time mail-in tracking; PG24's is the certified sheet
    with the per-district turnout share; GP26 has no publishable CD records, so its
    page says so."""
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    r = client.get("/turnout/gg26/congressional/")
    assert r.status_code == 200
    assert "District 1" in r.text and "District 8" in r.text
    # the requests file covers the counties only: the CD table reads the mail-in file
    # alone, so it carries no request columns
    assert "Requests</th>" not in r.text
    assert "Figures as of" in r.text and "Every row is one of the State Board's" in r.text
    # the sibling-links line points at the county page, not back at this one
    assert 'href="/turnout/gg26/county/"' in r.text
    assert 'href="/turnout/gg26/congressional/"' not in r.text

    r = client.get("/turnout/pg24/congressional/")
    assert r.status_code == 200
    assert "District 1" in r.text and "Eligible voters" in r.text and "Turnout" in r.text
    # a certified page reads the sheet: no campaign-time request columns
    assert "Requests</th>" not in r.text

    r = client.get("/turnout/gp26/congressional/")
    assert r.status_code == 200
    assert "No congressional-district figures" in r.text
    # the empty state says neither when the figures will show nor which days they are
    assert "Figures as of" not in r.text
    assert "Every row is one of the State Board's" not in r.text

    r = client.get("/turnout/gp26/county/")
    assert r.status_code == 200
    # a single-geography election's subpage carries no sibling-links line
    assert "The same figures" not in r.text


@needs_db
def test_the_geography_routes_404_the_unknowns():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    assert client.get("/turnout/gg26/notageography/").status_code == 404
    assert client.get("/turnout/nope/county/").status_code == 404


@needs_db
def test_turnout_nav_reaches_the_nav():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    assert client.get("/").text.find("/turnout/") != -1
    r = client.get("/turnout/gg26/")
    # the page links its downloads
    assert "/downloads/" in r.text


@needs_db
def test_real_gg26_headline_against_the_committed_data(monkeypatch):
    """The certified headline reads each family at its own latest snapshot, and the check
    sums the committed county rows independently: schema or query drift fails."""
    from skipjack.pipeline.turnout import ELECTIONS
    from skipjack.web.db import get_db

    monkeypatch.setattr(ELECTIONS["GG26"], "certified", True)
    with get_db() as conn:
        cert = turnout.certified_headline(conn, "GG26")

        def county_sum(family, measure):
            return conn.execute(
                """SELECT SUM(value) FROM turnout_counts
                   WHERE election = 'GG26' AND family = ? AND measure = ? AND as_of = ?
                     AND geography = 'county' AND district = '' AND category = 'ALL'
                     AND party = 'ALL' AND county != ''""",
                (family, measure, cert["as_ofs"][family]),
            ).fetchone()[0]

        assert cert["as_ofs"]["county-canvass"] == "2026-12-03"
        assert cert["cast"] == county_sum("county-canvass", "total")
        assert cert["counted"] == county_sum("votes-accepted", "total")
        assert cert["mail-voting"]["accepted"] == county_sum("mail-voting", "accepted")
        assert sum(m["cast"] for m in cert["by_mode"].values()) == cert["cast"]
        rows = turnout.certified_county_rows(conn, "GG26", cert["as_ofs"])
        assert len(rows) == 24


@needs_db
def test_data_page_lists_the_turnout_snapshots():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    html = TestClient(create_app()).get("/data/").text
    assert "/downloads/turnout/GG26/requests/county/2026-10-09.csv" in html
    assert "/downloads/turnout/GG26/sent-returned/legislative/2026-10-09_provenance.json" in html


@needs_db
def test_the_data_page_does_not_list_a_certified_election_s_unofficial_tallies():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    html = TestClient(create_app()).get("/data/").text
    assert "/downloads/turnout/GP26/early-voting/" not in html
    # same-day registration has no certified counterpart, so it publishes
    assert "/downloads/turnout/GP26/same-day/" in html
    assert "/downloads/turnout/GP26/requests/" in html


@needs_db
def test_about_page_lists_the_turnout_sources():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    html = TestClient(create_app()).get("/about").text
    assert "sbe-turnout-gg26-requests-county-" in html
    assert "sbe-turnout-gg26-sent-returned-legislative-" in html


@needs_db
def test_the_turnout_csv_download_route_serves_files():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    r = client.get("/downloads/turnout/GG26/requests/county/2026-10-09.csv")
    assert r.status_code == 200
    assert "Allegany" in r.text


@needs_db
def test_the_live_app_does_not_serve_a_certified_election_s_unofficial_tallies():
    """Files under data/ must not leak through a static mount: the unofficial tallies
    of a certified election 404 at direct download addresses too."""
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    r = client.get("/downloads/turnout/GP26/requests/county/2026-06-19.csv")
    assert r.status_code == 200  # a publishable family still serves
    for forbidden in (
        "/downloads/turnout/GP26/early-voting/county/2026-06-23.csv",
        "/downloads/turnout/GP26/../../skipjack.db",
    ):
        assert client.get(forbidden).status_code == 404
    assert client.get("/downloads/turnout/GP26/same-day/county/2026-06-23.csv").status_code == 200


def test_zero_sent_counts_have_no_return_rate(conn):
    rows = [
        ("county", "Kent", "", "ALL", "ALL", "sent", 0),
        ("county", "Kent", "", "ALL", "ALL", "received", 0),
    ]
    add(conn, "2026-10-09", rows)
    [row] = turnout.county_rows(conn, "GG26", "2026-10-09")
    assert row["sent"] == 0 and row["return_rate"] is None


def test_chart_data_on_one_axis_with_a_missing_family(conn):
    # requests reported on a day the mail-in figures did not refresh: one axis,
    # None where a family has nothing
    add(
        conn, "2026-10-09", [("county", "Kent", "", "ALL", "ALL", "total", 1000)], family="requests"
    )
    add(conn, "2026-10-10", ALLEGANY, source_id="s2")
    chart = turnout.chart_data(conn, "GG26")
    assert chart["dates"] == ["2026-10-09", "2026-10-10"]
    requests = next(s for s in chart["series"] if s["name"] == "Requests")
    sent = next(s for s in chart["series"] if s["name"] == "Sent")
    assert requests["values"] == [1000, None]
    assert sent["values"] == [None, 4466]


def test_chart_data_drops_an_all_zero_series(conn):
    # accepted counts are zero until the canvass: that line waits until it moves
    add(conn, "2026-10-09", ALLEGANY)
    chart = turnout.chart_data(conn, "GG26")
    assert [s["name"] for s in chart["series"]] == ["Sent", "Received"]


def _page_db(tmp_path, snapshots, election="GG26"):
    """A db file with one election's snapshots: (as_of, rows) pairs, plus the
    registration table's minimum so the app boots."""
    path = tmp_path / "skipjack.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS voter_registration (
            id INTEGER PRIMARY KEY, source_id TEXT, report_date TEXT, county TEXT,
            party TEXT, party_name TEXT, active_voters INTEGER)"""
    )
    for i, snapshot in enumerate(snapshots):
        as_of, rows = snapshot[:2]
        family = snapshot[2] if len(snapshot) > 2 else "sent-returned"
        add(conn, as_of, rows, source_id=f"s{i}", family=family, election=election)
    conn.commit()
    conn.close()
    return path


@needs_db
def test_the_page_renders_a_change_from_a_second_snapshot(tmp_path, monkeypatch):
    """The daily case: the two files refresh on their own days, so the pages read each
    family at its own snapshot, and a second snapshot's tile shows the real change. The
    county joining shows on the county subpage; the tiles stayed on the hub."""
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    grew = [row if row[5] != "sent" or row[4] != "ALL" else row[:6] + (6373,) for row in WORCESTER]
    requested_only = [("county", "Kent", "", "ALL", "ALL", "total", 900)]
    db_path = _page_db(
        tmp_path,
        [
            ("2026-10-08", ALLEGANY + WORCESTER),
            ("2026-10-10", requested_only, "requests"),  # only the requests file refreshed
            ("2026-10-12", ALLEGANY + grew),
        ],
    )
    monkeypatch.setattr(web_db, "DB_PATH", db_path)
    client = TestClient(create_app())
    html = client.get("/turnout/gg26/county/").text
    # the county joining reads each family at its own snapshot: Kent is requests-only
    assert 'data-sort=""' in html  # absent values sort last, not as -1
    assert "<td>Kent</td>" in html
    assert "1,442" in html  # Allegany's received back, from the latest snapshot
    # the county page says when each family was last updated
    assert "October 12, 2026" in html and "October 10, 2026" in html

    hub = client.get("/turnout/gg26/").text
    # the sent tile shows the real +1,000 change: the change is keyed by the measure
    # ("total"/"sent"), whatever the requests family's key would have been
    assert "+1,000" in hub and "delta-up" in hub
    assert "10,839" in hub  # the whole state's ballots sent (4,466 + 6,373)
    # a differing second date is said once, not once per tile
    assert hub.count("(ballot figures as of") == 1
    # the hub links the county table it no longer carries
    assert "/turnout/gg26/county/" in hub


@needs_db
def test_the_as_of_sentence_says_a_shared_date_once(tmp_path, monkeypatch):
    """When every figure comes from the same report (the common daily case), the page
    says the date once: the published page repeated it once per tile."""
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    requested_only = [("county", "Kent", "", "ALL", "ALL", "total", 900)]
    db_path = _page_db(
        tmp_path,
        [
            ("2026-10-09", ALLEGANY + WORCESTER),
            ("2026-10-09", requested_only, "requests"),
        ],
    )
    monkeypatch.setattr(web_db, "DB_PATH", db_path)
    client = TestClient(create_app())
    html = client.get("/turnout/gg26/county/").text
    assert "as of October 9, 2026." in html  # the county page's as-of line

    hub = client.get("/turnout/gg26/").text
    # the hub's tile sentence names the shared day once — no parenthetical saying a
    # second date — and the hub links the county table
    assert "as of October 9, 2026." in hub
    assert "(ballot figures as of" not in hub
    assert "/turnout/gg26/county/" in hub


@needs_db
def test_the_district_page_grows_the_request_columns_its_file_publishes(tmp_path, monkeypatch):
    """The requests file covers the counties only: the CD page drops the two request
    columns and does not name the requests report's day. Made-up CD-grain request rows
    bring both back."""
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    county_requests_only = [
        ("2026-10-09", CD_ONE_SENT + ALLEGANY),
        ("2026-10-10", [("county", "Allegany", "", "ALL", "ALL", "total", 900)], "requests"),
    ]
    monkeypatch.setattr(web_db, "DB_PATH", _page_db(tmp_path, county_requests_only))
    html = TestClient(create_app()).get("/turnout/gg26/congressional/").text
    # the mail-in file's day alone: the requests day is another geography's
    assert "Figures as of October 9, 2026." in html
    assert "Requests</th>" not in html

    (tmp_path / "cd-requests").mkdir()
    monkeypatch.setattr(
        web_db,
        "DB_PATH",
        _page_db(
            tmp_path / "cd-requests",
            [("2026-10-09", CD_ONE_SENT), ("2026-10-10", CD_ONE_REQUESTED, "requests")],
        ),
    )
    html = TestClient(create_app()).get("/turnout/gg26/congressional/").text
    assert "Requests</th>" in html and "Print-at-home" in html
    assert "5,300" in html
    # each family's own day, now that the table reads both files at this grain
    assert "Figures as of October 9, 2026, October 10, 2026." in html


@needs_db
def test_the_certified_district_page_names_the_days_its_columns_read(tmp_path, monkeypatch):
    """The certified CD page names the sheet's day; the requests and canvass files'
    days it does not read stay off the sentence — and when the counted-ballots and
    envelope reports publish the CD grain, their columns and days appear with it."""
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    sheet_only = [
        ("2024-12-11", CD_SHEET + CD_SHEET_TWO + CD_SHEET_UNDETERMINED, "official-turnout"),
        # the requests and canvass reports published on their own days, other grains
        ("2024-12-06", [("county", "Allegany", "", "ALL", "ALL", "total", 880000)], "requests"),
        ("2026-04-30", COUNTY_CANVASS, "county-canvass"),
    ]
    monkeypatch.setattr(web_db, "DB_PATH", _page_db(tmp_path, sheet_only, election="PG24"))
    html = TestClient(create_app()).get("/turnout/pg24/congressional/").text
    assert "Figures as of December 11, 2024." in html
    assert "December 6, 2024" not in html and "April 30, 2026" not in html
    # the table reads the sheet alone: no counted or envelope columns
    assert "Votes counted" not in html and "Mail ballots accepted" not in html
    assert "District 1" in html and "Eligible voters" in html

    (tmp_path / "grown").mkdir()
    monkeypatch.setattr(
        web_db,
        "DB_PATH",
        _page_db(
            tmp_path / "grown",
            sheet_only
            + [
                (
                    "2024-12-05",
                    [("congressional", "", "01", "ALL", "ALL", "total", 400000)],
                    "votes-accepted",
                ),
                (
                    "2024-12-09",
                    [("congressional", "", "01", "ALL", "ALL", "accepted", 50000)],
                    "mail-voting",
                ),
            ],
            election="PG24",
        ),
    )
    html = TestClient(create_app()).get("/turnout/pg24/congressional/").text
    # the counted and envelope columns grew, and their reports' days joined the sentence
    assert "Figures as of December 5, 2024, December 9, 2024, December 11, 2024." in html
    assert "Votes counted" in html and "400,000" in html
    assert "Mail ballots accepted" in html and "50,000" in html


# --- the certified (final) election page: GP26 --------------------------------------------------


def test_certified_headline_and_mode_shares(conn):
    add(
        conn,
        "2026-07-23",
        [
            ("county", "Allegany", "", "ALL", "ALL", "election-day", 6478),
            ("county", "Allegany", "", "ALL", "ALL", "early-voting", 1401),
            ("county", "Allegany", "", "ALL", "ALL", "vote-by-mail", 2452),
            ("county", "Allegany", "", "ALL", "ALL", "provisional", 284),
            ("county", "Allegany", "", "ALL", "ALL", "total", 10615),
            ("county", "Worcester", "", "ALL", "ALL", "election-day", 5125),
            ("county", "Worcester", "", "ALL", "ALL", "early-voting", 1566),
            ("county", "Worcester", "", "ALL", "ALL", "vote-by-mail", 2573),
            ("county", "Worcester", "", "ALL", "ALL", "provisional", 260),
            ("county", "Worcester", "", "ALL", "ALL", "total", 9524),
        ],
        family="county-canvass",
    )
    cert = turnout.certified_headline(conn, "GG26")
    assert cert["cast"] == 20139  # 10615 + 9524
    assert cert["by_mode"]["election-day"]["share"] == pytest.approx((6478 + 5125) / 20139)


def test_certified_county_rows_join_the_families(conn):
    add(
        conn,
        "2026-07-23",
        [
            ("county", "Allegany", "", "ALL", "ALL", m, v)
            for m, v in [("total", 10615), ("election-day", 6478)]
        ],
        family="county-canvass",
    )
    add(
        conn,
        "2026-07-23",
        [
            ("county", "Allegany", "", "ALL", "ALL", m, v)
            for m, v in [("sent", 4027), ("received", 2456), ("accepted", 2423), ("rejected", 33)]
        ],
        family="mail-voting",
    )
    # the unofficial tallies are in the data for the joining counties: a certified
    # election's rows must not surface them
    add(
        conn,
        "2026-07-23",
        [("county", "Allegany", "", "ALL", "ALL", "total", 1308)],
        family="early-voting",
    )
    add(
        conn,
        "2026-07-23",
        [
            ("county", "Allegany", "", "ALL", "ALL", m, v)
            for m, v in [("new-total", 11), ("addrchg-total", 5), ("total", 16)]
        ],
        family="same-day",
    )
    rows = turnout.certified_county_rows(
        conn,
        "GG26",
        {
            "county-canvass": "2026-07-23",
            "votes-accepted": "2026-07-23",
            "mail-voting": "2026-07-23",
            "requests": "2026-07-23",
        },
    )
    [row] = rows
    assert row["county"] == "Allegany"
    assert row["cast"] == 10615 and row["counted"] is None
    # no official turnout sheet: no eligible voters or percentage
    assert row["eligible"] is None and row["turnout"] is None
    assert row["mail_voting"]["sent"] == 4027 and row["mail_voting"]["rejected"] == 33
    assert "early_voting_total" not in row
    assert "same_day" not in row


def test_certified_county_rows_carry_the_official_sheets_turnout(conn):
    add(
        conn,
        "2026-12-03",
        [("county", "Allegany", "", "ALL", "ALL", "total", 22269)],
        family="county-canvass",
    )
    add(
        conn,
        "2026-12-03",
        [
            ("county", "Allegany", "", "ALL", party, m, v)
            for party, cells in (
                ("ALL", [(14340, 3598, 3704, 627, 44679)]),
                ("DEM", [(3089, 1126, 1773, 268, 10683)]),
            )
            for m, v in zip(
                ("election-day", "early-voting", "vote-by-mail", "provisional", "eligible"),
                cells[0],
            )
        ],
        family="official-turnout",
    )
    [row] = turnout.certified_county_rows(
        conn, "GG26", {"county-canvass": "2026-12-03", "official-turnout": "2026-12-03"}
    )
    assert row["eligible"] == 44679  # the county's Statewide row, not a party's
    assert row["turnout"] == pytest.approx(22269 / 44679)  # the sheet's printed 49.84%


@needs_db
def test_real_pg24_page_renders_the_certified_data():
    """The 2024 general's page of record, pinned to figures parsed from the committed
    files (the April 2026 corrected re-posts superseded the December originals, so the
    canvass figures read at their own latest snapshot); nothing comes from the board's
    unofficial eight-day tallies."""
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app
    from skipjack.web.dates import day_label
    from skipjack.web.db import get_db

    client = TestClient(create_app())
    r = client.get("/turnout/")
    assert "2024 General Election" in r.text
    r = client.get("/turnout/pg24/")
    assert r.status_code == 200
    assert "3,067,931" in r.text  # ballots cast (the corrected canvass)
    assert "3,062,158" in r.text  # votes counted
    assert "72.4%" in r.text  # the board's own printed percentage (active registration)
    assert "994,654" in r.text  # early voting
    assert "1,158,770" in r.text  # Election Day
    assert "765,695" in r.text  # vote by mail
    assert "148,812" in r.text  # provisional
    assert "766,522" in r.text  # mail-in received back
    assert "762,971" in r.text  # mail-in accepted
    assert "3,551" in r.text  # mail-in rejected
    assert "882,938" in r.text  # mail-in ballot requests
    # the 2024-era denominator is printed where the percentage is explained
    assert "active registration alone" in r.text
    # the county table moved to the county subpage; the hub links the area pages
    assert "By county" not in r.text
    county_html = client.get("/turnout/pg24/county/").text
    assert "Ballots cast" in county_html and "Mail ballots rejected" in county_html
    r = client.get("/turnout/pg24/")
    assert "/turnout/pg24/county/" in r.text and "/turnout/pg24/congressional/" in r.text
    # the county page names the days its columns read — the canvass, counted-ballots
    # and envelope reports — not the requests report's day, older than all of them
    with get_db() as conn:
        cert = turnout.certified_headline(conn, "PG24")
    assert day_label(cert["as_ofs"]["mail-voting"]) in county_html
    assert day_label(cert["as_ofs"]["requests"]) not in county_html
    # figures of record only: no unofficial tallies, no links to them
    for forbidden in (
        "(the EV tally)",
        ">Same-day</th>",
        "/downloads/turnout/PG24/early-voting",
        "/downloads/turnout/PG24/same-day",
    ):
        assert forbidden not in r.text


# ---------------------------------------------------------------------------
needs_db = pytest.mark.skipif(not DB_PATH.exists(), reason="skipjack.db not built")


def test_certified_headlines_read_the_total_column_not_the_party_rows(conn):
    """The eligible workbooks publish one row per party plus each county's Total
    column; the state's count is the Total column's sum, not every party cell's — the
    turnout percentage hangs on the difference."""
    for party, value in (("DEM", 3068), ("REP", 1133), ("ALL", 4202)):
        add(
            conn,
            "2024-10-20",
            [("county", "Allegany", "", "ALL", party, "active", value)],
            family="eligible-active",
        )
        add(
            conn,
            "2024-10-20",
            [("county", "Allegany", "", "ALL", party, "inactive", 500 if party == "ALL" else 0)],
            family="eligible-inactive",
        )
    cert = turnout.certified_headline(conn, "GG26")
    assert cert["eligible"]["active"] == 4202  # not 4202 + 3068 + 1133
    assert cert["eligible"]["inactive"] == 500
    assert (
        turnout._family_county(conn, "GG26", "eligible-active", "Allegany", "2024-10-20")["active"]
        == 4202
    )


def test_the_board_s_printed_percentage_comes_from_its_own_sheet(conn):
    """The certified turnout percentage is the board's print: its official turnout
    sheet's ballots cast over the eligible voters the sheet itself prints (each summed
    from the county rows the parse checked). The site's guide-formula is the fallback
    when the board's sheet has not republished."""
    rows = [
        ("county", "Allegany", "", "ALL", "ALL", measure, value)
        for measure, value in [
            ("election-day", 1145134),
            ("early-voting", 984945),
            ("vote-by-mail", 765783),
            ("provisional", 149993),
            ("eligible", 4204572),
        ]
    ]
    add(conn, "2024-12-11", rows, family="official-turnout")
    cert = turnout.certified_headline(conn, "GG26")
    assert cert["turnout"]["value"] == pytest.approx(3045855 / 4204572)
    assert cert["turnout"]["printed"]  # the board's own sheet computed this


def test_the_guide_s_percentage_is_the_fallback_without_the_sheet(conn):
    """No official-turnout sheet published, but the two eligible workbooks are: the
    percentage computes per the guide — ballots cast over eligible voters (active and
    inactive together)."""
    add(
        conn,
        "2024-12-11",
        [("county", "Allegany", "", "ALL", "ALL", "total", 6048)],
        family="county-canvass",
    )
    add(
        conn,
        "2024-10-20",
        [("county", "Allegany", "", "ALL", "ALL", "active", 8042)],
        family="eligible-active",
    )
    add(
        conn,
        "2024-10-20",
        [("county", "Allegany", "", "ALL", "ALL", "inactive", 700)],
        family="eligible-inactive",
    )
    cert = turnout.certified_headline(conn, "GG26")
    assert cert["turnout"]["value"] == pytest.approx(6048 / (8042 + 700))
    assert not cert["turnout"]["printed"]


@needs_db
def test_real_gp26_page_renders_the_certified_data():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    r = client.get("/turnout/")
    assert r.status_code == 200
    assert "2026 Primary Election" in r.text and "2026 General Election" in r.text
    r = client.get("/turnout/gp26/")
    assert r.status_code == 200
    assert "902,818" in r.text  # ballots cast, statewide
    assert "891,567" in r.text  # votes counted
    assert "41.3%" in r.text  # Election Day share of the cast ballots
    assert "3,281" in r.text  # mail-in ballots rejected
    # the mail-in envelope tile carries the board's word for a canvass acceptance —
    # "accepted", not "counted" (that word belongs to the counted-votes report) — and the
    # page says the two mail-in figures measure different records
    assert "295,400 accepted" in r.text and "295,400 counted" not in r.text
    assert "envelopes returned" in r.text
    # a certified page carries only its figures of record: nothing from the board's
    # unofficial early-voting files, not even their download links. The same-day count,
    # which no certified report replaces, is one sentence, labelled unofficial, linking
    # its own page (where its sources and downloads are)
    assert "2,179 people registered" in r.text and "unofficial count" in r.text
    assert "/turnout/gp26/same-day/" in r.text
    for forbidden in (
        "185,031",  # the unofficial early-voting tally
        "Early voting (the EV tally)",
        ">Same-day</th>",
        "/downloads/turnout/GP26/early-voting",
        "/downloads/turnout/GP26/same-day",
    ):
        assert forbidden not in r.text
    # the denominator files had not re-published when this snapshot was taken: the page
    # says so instead of claiming a turnout percentage
    assert "turnout percentage" in r.text
    # the county table moved to the county subpage, the only area grain the certified
    # records publish here: no campaign-time congressional page, so the hub links
    # neither its CD page nor its unofficial tallies
    assert "By county" not in r.text
    assert "/turnout/gp26/county/" in r.text
    assert "/turnout/gp26/congressional/" not in r.text
    r = client.get("/turnout/gp26/county/")
    assert r.status_code == 200
    assert "Ballots cast" in r.text  # the certified county table, moved off the hub


def test_lead_election_follows_the_calendar(conn):
    add(conn, "2026-10-09", [("county", "Kent", "", "ALL", "", "sent", 10)], election="GG26")
    add(conn, "2026-10-09", [("county", "Kent", "", "ALL", "", "sent", 10)], election="PG24")
    assert turnout.lead_election(conn, date(2026, 10, 8)) is None  # before the first snapshot
    assert turnout.lead_election(conn, date(2026, 10, 9))["code"] == "GG26"
    assert turnout.lead_election(conn, date(2026, 11, 24))["code"] == "GG26"  # Election Day + 21
    assert turnout.lead_election(conn, date(2026, 11, 25)) is None  # canvass over
    # PG24 is certified and has snapshots too, but never leads
    assert turnout.lead_election(conn, date(2024, 11, 1)) is None


@needs_db
def test_real_2022_and_2024_pages_render_the_certified_data():
    """The 2024 primary and the 2022 primary and general, pinned to figures parsed from the
    committed press-room files. Each page is the certified layout; none carries the board's
    unofficial eight-day tallies, which these three elections never fetched."""
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    index = client.get("/turnout/").text
    for name in ("2024 Primary Election", "2022 General Election", "2022 Primary Election"):
        assert name in index
    pins = {
        "pp24": ("1,016,857", "1,005,373", "27.6%", "151,107", "434,054", "396,123", "35,573"),
        "gp22": ("1,033,903", "1,022,573", "27.4%", "172,266", "477,357", "346,113", "38,167"),
        "gg22": ("2,034,265", "2,030,446", "49.3%", "382,008", "1,048,056", "542,002", "62,199"),
    }
    for slug, figures in pins.items():
        r = client.get(f"/turnout/{slug}/")
        assert r.status_code == 200, slug
        for figure in figures:
            assert figure in r.text, (slug, figure)
        assert "active registration alone" in r.text
        assert "(the EV tally)" not in r.text and ">Same-day</th>" not in r.text
        county = client.get(f"/turnout/{slug}/county/")
        assert county.status_code == 200 and "Ballots cast" in county.text, slug


@needs_db
def test_real_2018_general_page_renders_the_certified_data():
    """The 2018 general, from the board's election archive, pinned to figures parsed from
    the committed files. The board published no eligible-voter workbooks for 2018, so the
    page shows the by-party sheet's own printed percentage and does not promise
    workbooks that will never come."""
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    assert "2018 General Election" in client.get("/turnout/").text
    r = client.get("/turnout/gg18/")
    assert r.status_code == 200
    for figure in ("2,335,128", "2,327,542", "59.1%", "663,188", "1,496,913", "120,517", "54,510"):
        assert figure in r.text, figure
    assert "active registration alone" in r.text
    assert "re-published to the press room yet" not in r.text
    county = client.get("/turnout/gg18/county/")
    assert county.status_code == 200 and "Ballots cast" in county.text


# --- the in-flight election's early voting -----------------------------------------------------


def _ev_county(county, days, eligible):
    rows = [("county", county, "", "ALL", "ALL", f"day-{n}", v) for n, v in enumerate(days, 1)]
    rows += [("county", county, "", "ALL", "ALL", f"day-{n}", 0) for n in range(len(days) + 1, 9)]
    return rows + [
        ("county", county, "", "ALL", "ALL", "total", sum(days)),
        ("county", county, "", "ALL", "ALL", "eligible", eligible),
    ]


def _ev_party(county, party, total, eligible):
    return [
        ("county-party", county, "", "ALL", party, "total", total),
        ("county-party", county, "", "ALL", party, "eligible", eligible),
    ]


def test_early_voting_reads_the_latest_snapshot_by_day_party_and_county(conn):
    add(conn, "2026-10-22", _ev_county("Kent", [100], 1000), "ev1", "early-voting")
    add(
        conn,
        "2026-10-23",
        _ev_county("Kent", [100, 50], 1000)
        + _ev_county("Allegany", [300, 250], 10000)
        + _ev_party("Kent", "DEM", 90, 500)
        + _ev_party("Allegany", "DEM", 200, 3000)
        + _ev_party("Kent", "REP", 60, 500)
        + _ev_party("Allegany", "REP", 350, 7000),
        "ev2",
        "early-voting",
    )
    ev = turnout.early_voting(conn, "GG26")
    assert ev["as_of"] == "2026-10-23"
    assert ev["total"] == 700 and ev["eligible"] == 11000
    assert ev["share"] == pytest.approx(700 / 11000)
    assert ev["change"] == 600  # since the 10-22 snapshot's 100
    # the days run from the configured first day through the snapshot day, dated
    assert [(d["day"], d["date"], d["value"]) for d in ev["days"]] == [
        (1, "2026-10-22", 400),
        (2, "2026-10-23", 300),
    ]
    # parties in the board's order, each with its own share of its own eligible voters
    assert [(p["party"], p["label"], p["total"]) for p in ev["parties"]] == [
        ("DEM", "Democratic", 290),
        ("REP", "Republican", 410),
    ]
    assert ev["parties"][0]["share"] == pytest.approx(290 / 3500)
    assert ev["parties"][0]["of_ballots"] == pytest.approx(290 / 700)
    # counties alphabetically
    assert [(c["county"], c["total"], c["eligible"]) for c in ev["counties"]] == [
        ("Allegany", 550, 10000),
        ("Kent", 150, 1000),
    ]
    assert ev["counties"][1]["share"] == pytest.approx(0.15)


def test_early_voting_is_none_without_files_or_for_a_certified_election(conn):
    assert turnout.early_voting(conn, "GG26") is None
    add(conn, "2026-06-23", _ev_county("Kent", [100], 1000), "gp", "early-voting", "GP26")
    assert turnout.early_voting(conn, "GP26") is None  # an unofficial tally, never published


@needs_db
def test_the_election_page_renders_the_early_voting_section(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    db_path = _page_db(
        tmp_path,
        [
            ("2026-10-22", ALLEGANY + WORCESTER),
            ("2026-10-23", _ev_county("Kent", [1200, 1034], 15000), "early-voting"),
        ],
    )
    monkeypatch.setattr(web_db, "DB_PATH", db_path)
    html = TestClient(create_app()).get("/turnout/gg26/").text
    assert "Early voting" in html
    assert "2,234" in html  # the state's early ballots
    assert "14.9%" in html  # of 15,000 eligible actives
    assert "October 22, 2026" in html and "1,200" in html  # day 1, dated
    assert "<td>Kent</td>" in html


def test_county_rows_join_early_voting_at_its_own_day(conn):
    add(conn, "2026-10-22", ALLEGANY + WORCESTER)
    add(conn, "2026-10-23", _ev_county("Allegany", [300, 250], 10000), "ev", "early-voting")
    rows = {
        r["county"]: r
        for r in turnout.county_rows(conn, "GG26", "2026-10-22", early_as_of="2026-10-23")
    }
    assert rows["Allegany"]["early_voting"] == 550
    assert rows["Allegany"]["early_eligible"] == 10000
    assert rows["Allegany"]["early_share"] == pytest.approx(0.055)
    assert rows["Worcester"]["early_voting"] is None  # absent, not zero
    # without an early-voting day the rows carry no early columns
    assert "early_voting" not in turnout.county_rows(conn, "GG26", "2026-10-22")[0]


@needs_db
def test_the_county_page_carries_the_early_voting_columns(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    db_path = _page_db(
        tmp_path,
        [
            ("2026-10-22", ALLEGANY + WORCESTER),
            ("2026-10-23", _ev_county("Allegany", [1200, 1034], 15000), "early-voting"),
        ],
    )
    monkeypatch.setattr(web_db, "DB_PATH", db_path)
    html = TestClient(create_app()).get("/turnout/gg26/county/").text
    assert "Early voters" in html
    assert "2,234" in html and "14.9%" in html
    assert "October 23, 2026" in html  # the early-voting day is named with the others


def test_the_district_label_reads_the_legislative_subdistricts():
    assert turnout.district_label("Legislative District Code 01A") == "District 1A"
    assert turnout.district_label("01A") == "District 1A"
    assert turnout.district_label("Legislative District Code 03") == "District 3"
    raws = ["12B", "Legislative District Code 02A", "12A", "01C"]
    assert [turnout.district_label(r) for r in sorted(raws, key=turnout.district_sort)] == [
        "District 1C",
        "District 2A",
        "District 12A",
        "District 12B",
    ]


def _ev_district(geography, county, district, total, eligible):
    return [
        (geography, county, district, "ALL", "ALL", "total", total),
        (geography, county, district, "ALL", "ALL", "eligible", eligible),
    ]


def test_district_rows_sum_the_early_voting_counties_per_district(conn):
    # the sheet's district row and the early-voting file's two county pieces of it
    add(
        conn,
        "2026-10-22",
        [
            ("legislative", "", "Legislative District Code 27A", "ALL", "ALL", m, v)
            for m, v in (("sent", 900), ("received", 400))
        ],
    )
    add(
        conn,
        "2026-10-23",
        _ev_district("legislative", "Calvert", "27A", 300, 6000)
        + _ev_district("legislative", "Prince George's", "27A", 200, 4000)
        + _ev_district("legislative", "Allegany", "01A", 50, 1000),
        "ev",
        "early-voting",
    )
    rows = turnout.district_rows(
        conn, "GG26", "2026-10-22", geography="legislative", early_as_of="2026-10-23"
    )
    assert [r["district"] for r in rows] == ["District 1A", "District 27A"]
    one_a, twenty_seven_a = rows
    assert twenty_seven_a["sent"] == 900
    assert twenty_seven_a["early_voting"] == 500 and twenty_seven_a["early_eligible"] == 10000
    assert twenty_seven_a["early_share"] == pytest.approx(0.05)
    assert one_a["sent"] is None and one_a["early_voting"] == 50  # early voting only
    # the congressional grain reads none of the legislative rows
    assert turnout.district_rows(conn, "GG26", "2026-10-22", early_as_of="2026-10-23") == []


def test_a_certified_legislative_page_needs_the_official_sheet(conn):
    """A running election's legislative page reads its early-voting tallies; a certified
    election's reads only its official turnout sheet at that grain."""
    add(
        conn,
        "2026-10-23",
        _ev_district("legislative", "Allegany", "01A", 50, 1000),
        "ev",
        "early-voting",
    )
    assert "legislative" in turnout.publishable_geographies(conn, "GG26")
    add(
        conn,
        "2026-06-23",
        _ev_district("legislative", "Allegany", "01A", 50, 1000),
        "gp",
        "early-voting",
        "GP26",
    )
    assert "legislative" not in turnout.publishable_geographies(conn, "GP26")
    add(
        conn,
        "2026-07-23",
        [
            ("legislative", "", "01A", "ALL", "ALL", m, v)
            for m, v in [("election-day", 100), ("eligible", 300)]
        ],
        "ot",
        "official-turnout",
        "GP26",
    )
    assert "legislative" in turnout.publishable_geographies(conn, "GP26")
    [row] = turnout.certified_district_rows(
        conn, "GP26", {"official-turnout": "2026-07-23"}, "legislative"
    )
    assert (row["district"], row["eligible"], row["cast"]) == ("District 1A", 300, 100)


@needs_db
def test_the_legislative_page_renders_the_early_voting_districts(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    db_path = _page_db(
        tmp_path,
        [
            ("2026-10-22", ALLEGANY + WORCESTER),
            (
                "2026-10-23",
                _ev_district("legislative", "Calvert", "27A", 300, 6000)
                + _ev_district("legislative", "Prince George's", "27A", 200, 4000),
                "early-voting",
            ),
        ],
    )
    monkeypatch.setattr(web_db, "DB_PATH", db_path)
    client = TestClient(create_app())
    html = client.get("/turnout/gg26/legislative/").text
    assert "District 27A" in html and "500" in html and "5.0%" in html
    assert "/turnout/gg26/legislative/" in client.get("/turnout/gg26/").text
    assert client.get("/turnout/gp26/legislative/").status_code == 404


# --- the mail-in pace against earlier elections ------------------------------------------------


def _state_sent(conn, election, as_of, sent, received, source):
    add(
        conn,
        as_of,
        [
            ("county", "Kent", "", "ALL", "ALL", "sent", sent),
            ("county", "Kent", "", "ALL", "ALL", "received", received),
        ],
        source,
        "sent-returned",
        election,
    )


def test_pace_lines_the_elections_up_by_days_before_election_day(conn):
    _state_sent(conn, "GG26", "2026-10-22", 1000, 400, "a")  # 12 days out
    _state_sent(conn, "GG26", "2026-10-23", 1000, 420, "b")  # 11 days out
    _state_sent(conn, "GG22", "2022-10-28", 900, 380, "c")  # 11 days out
    _state_sent(conn, "GG22", "2022-11-08", 900, 600, "d")  # Election Day
    _state_sent(conn, "GG22", "2022-11-28", 900, 770, "e")  # the canvass's last report
    _state_sent(conn, "PG24", "2024-10-23", 2000, 1100, "f")  # 13 days out: the 11th is missing
    _state_sent(conn, "PG24", "2024-11-05", 2000, 1500, "g")
    p = turnout.pace(conn, "GG26")
    assert p["days"] == 11
    now, gg22, pg24 = p["rows"]
    assert (now["label"], now["received"], now["rate"]) == ("2026 general", 420, 0.42)
    assert (gg22["days"], gg22["received"]) == (11, 380)
    assert gg22["election_day_received"] == 600
    assert (gg22["final_received"], gg22["final_as_of"]) == (770, "2022-11-28")
    # the nearest report further out stands in for a missed day, and says so
    assert (pg24["days"], pg24["as_of"]) == (13, "2024-10-23")
    assert p["sentence"] == (
        "11 days before Election Day, 42% of the mail-in ballots sent had come back: "
        "about the same as the 2022 general (42%) and behind the 2024 general (55%)."
    )
    chart = p["chart"]
    assert chart["days"][0] == 13 and chart["days"][-1] == 0
    by_name = {s["name"]: s["values"] for s in chart["series"]}
    assert by_name["2026 general"][chart["days"].index(11)] == 42.0
    assert by_name["2022 general"][-1] == 66.7  # Election Day; the canvass is off the chart
    assert by_name["2024 general"][chart["days"].index(11)] is None  # a gap, not a guess


def test_pace_is_none_without_comparisons_or_for_a_certified_election(conn):
    _state_sent(conn, "GG26", "2026-10-23", 1000, 420, "a")
    assert turnout.pace(conn, "GG26") is None  # no earlier election has snapshots
    _state_sent(conn, "GG22", "2022-10-28", 900, 380, "c")
    assert turnout.pace(conn, "GG26") is not None
    assert turnout.pace(conn, "GG22") is None  # certified, and compares with nothing


@needs_db
def test_the_real_gg26_page_compares_its_pace_with_2022_and_2024():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app
    from skipjack.web.db import get_db

    with get_db() as conn:
        p = turnout.pace(conn, "GG26")
    html = TestClient(create_app()).get("/turnout/gg26/").text
    assert "Mail-in returns against earlier elections" in html
    assert p["sentence"] in html.replace("&#39;", "'")
    assert 'id="pace-data"' in html and "static/pace.js" in html
    for row in p["rows"][1:]:
        assert f"{row['final_received']:,}" in html


# --- same-day registration -------------------------------------------------------------------


def _sd(
    county, new_days, addrchg_days, election_day=0, geography="county", district="", party="ALL"
):
    """One area's same-day rows: its day counts and the totals they sum to."""
    cells = {f"new-day-{n}": v for n, v in enumerate(new_days, start=1)}
    cells |= {f"addrchg-day-{n}": v for n, v in enumerate(addrchg_days, start=1)}
    cells["new-election-day"] = election_day
    cells["new-total"] = sum(new_days) + election_day
    cells["addrchg-total"] = sum(addrchg_days)
    cells["total"] = cells["new-total"] + cells["addrchg-total"]
    return [(geography, county, district, "ALL", party, m, v) for m, v in cells.items()]


def test_same_day_reads_the_latest_snapshot_by_day_party_county_and_district(conn):
    add(conn, "2026-10-22", _sd("Kent", [5], [1]), "sd1", "same-day")
    add(
        conn,
        "2026-10-23",
        _sd("Kent", [5, 3], [1, 2])
        + _sd("Allegany", [10, 4], [0, 1])
        + _sd("Kent", [5, 3], [1, 2], geography="county-party", party="DEM")
        + _sd("Allegany", [9, 4], [0, 1], geography="county-party", party="REP")
        + _sd("Allegany", [10, 4], [0, 1], geography="congressional", district="06"),
        "sd2",
        "same-day",
    )
    # a finished election, for the comparison: its whole eight days and Election Day
    add(
        conn,
        "2024-11-05",
        _sd("Kent", [2, 2, 1, 1, 1, 1, 1, 1], [1] * 8, 40),
        "pg",
        "same-day",
        "PG24",
    )
    sd = turnout.same_day(conn, "GG26")
    assert sd["as_of"] == "2026-10-23"
    assert (sd["new"], sd["addrchg"], sd["total"]) == (22, 4, 26)
    assert [(d["date"], d["new"], d["addrchg"]) for d in sd["days"]] == [
        ("2026-10-22", 15, 1),
        ("2026-10-23", 7, 3),
    ]  # no Election Day row while the election runs
    assert [(p["party"], p["total"]) for p in sd["parties"]] == [("DEM", 11), ("REP", 14)]
    assert sd["party_gap"] == 1  # the by-party rows count one fewer new registrant
    counties = {c["county"]: c["total"] for c in sd["counties"]}
    assert counties["Allegany"] == 15 and counties["Kent"] == 11
    assert counties["Somerset"] == 0 and len(counties) == 24  # absent from the sheet: zero
    assert [(d["district"], d["total"]) for d in sd["districts"]] == [("District 6", 15)]
    # the other elections line up through the running one's two early-voting days
    pg24 = next(r for r in sd["comparison"] if r["code"] == "PG24")
    assert pg24["through"] == 2 + 2 + 1 + 1
    assert pg24["total"] == 10 + 8 + 40


def test_a_finished_election_s_same_day_days_end_with_election_day(conn):
    add(
        conn,
        "2024-11-05",
        _sd("Kent", [2, 2, 1, 1, 1, 1, 1, 1], [1] * 8, 40),
        "pg",
        "same-day",
        "PG24",
    )
    sd = turnout.same_day(conn, "PG24")
    assert sd["days"][0]["date"] == "2024-10-24"  # the second Thursday before Election Day
    assert len(sd["days"]) == 9
    assert sd["days"][-1] == {
        "label": "Election Day",
        "date": "2024-11-05",
        "new": 40,
        "addrchg": None,
        "total": 40,
    }
    assert (sd["new_early"], sd["new_election_day"]) == (10, 40)
    assert "through" not in sd["comparison"][0]


def test_same_day_is_none_without_files(conn):
    assert turnout.same_day(conn, "GG26") is None
    assert turnout.same_day_statewide(conn, "GG26") is None


@needs_db
def test_the_real_same_day_pages_render_for_all_six_elections():
    from fastapi.testclient import TestClient

    from skipjack.web.app import create_app

    client = TestClient(create_app())
    for slug in ("gg26", "gp26", "pg24", "pp24", "gg22", "gp22"):
        r = client.get(f"/turnout/{slug}/same-day/")
        assert r.status_code == 200, slug
        assert "Across elections" in r.text and "By county" in r.text
        assert f"/turnout/{slug}/same-day/" in client.get(f"/turnout/{slug}/").text
    assert client.get("/turnout/gg18/same-day/").status_code == 404  # no 2018 files
    pg24 = client.get("/turnout/pg24/same-day/").text
    assert "65,431" in pg24 and "42,931" in pg24


# --- the election-night unofficial turnout report ------------------------------------------


def _en_county(county, cast, eligible, reported=10, precincts=10):
    return [
        ("county", county, "", "ALL", "ALL", m, v)
        for m, v in (
            ("cards-cast", cast),
            ("eligible", eligible),
            ("precincts-reported", reported),
            ("precincts-total", precincts),
        )
    ]


def test_election_night_reads_the_latest_run_by_county(conn):
    add(conn, "2026-11-04", _en_county("Kent", 5000, 14000), "en1", "election-night")
    add(
        conn,
        "2026-11-08",
        _en_county("Kent", 8000, 14000) + _en_county("Allegany", 20000, 44000, 29, 30),
        "en2",
        "election-night",
    )
    conn.execute(
        "UPDATE turnout_sources SET checks_json = ? WHERE source_id = 'en2'",
        ('{"canvasses": ["mib1", "ev", "en", "mib2"]}',),
    )
    en = turnout.election_night(conn, "GG26")
    assert en["as_of"] == "2026-11-08"
    assert en["cast"] == 28000 and en["eligible"] == 58000
    assert en["share"] == pytest.approx(28000 / 58000)
    assert en["change"] == 23000  # since the 11-04 run's 5,000
    assert (en["reported"], en["precincts"]) == (39, 40)
    assert [(c["county"], c["cast"], c["reported"]) for c in en["counties"]] == [
        ("Allegany", 20000, 29),
        ("Kent", 8000, 10),
    ]
    assert en["canvasses"] == [
        "the first mail-in canvass",
        "early voting",
        "Election Day",
        "the second mail-in canvass",
    ]
    assert en["missing"] == ["provisional ballots"]


def test_election_night_is_none_without_a_report_or_for_a_certified_election(conn):
    assert turnout.election_night(conn, "GG26") is None
    add(conn, "2026-07-17", _en_county("Kent", 5000, 14000), "gp", "election-night", "GP26")
    assert turnout.election_night(conn, "GP26") is None


@needs_db
def test_the_election_page_leads_with_turnout_so_far(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import skipjack.web.db as web_db
    from skipjack.web.app import create_app

    db_path = _page_db(
        tmp_path,
        [
            ("2026-11-07", ALLEGANY + WORCESTER),
            ("2026-11-08", _en_county("Kent", 8312, 14362), "election-night"),
        ],
    )
    monkeypatch.setattr(web_db, "DB_PATH", db_path)
    html = TestClient(create_app()).get("/turnout/gg26/").text
    assert "Turnout so far" in html
    assert "8,312" in html and "57.9%" in html
    assert 'id="county-kent"' in html and "10 of 10" in html
    assert 'data-map="turnout-election-night"' in html
    assert "not yet part of this page" not in html
