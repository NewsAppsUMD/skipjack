"""The Reports section: the registry, the precinct and wait-time parsers and their checks, the
loader, and the three pages."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skipjack.models import SCHEMA_SQL
from skipjack.pipeline import reports, reports_data as rd
from skipjack.web.app import create_app
from skipjack.web.routes import reports as reports_route

ARCHIVE = Path(__file__).resolve().parents[1] / "archives" / "sbe" / "reports"
archived = pytest.mark.skipif(
    not (ARCHIVE / "GP26_State_Precinct_Reference.xlsx").exists(), reason="reports not archived"
)


# --- the registry ---------------------------------------------------------------------------


def test_registry_lists_every_link_under_the_boards_headings_in_order():
    assert len(reports.REPORTS) == 11 + 1  # eleven links, one study listed under two headings
    assert [r.group for r in reports.REPORTS] == sorted(
        (r.group for r in reports.REPORTS), key=reports.GROUPS.index
    )
    assert len(reports.distinct_files()) == 11
    assert len({r.slug for r in reports.REPORTS}) == len(reports.REPORTS)
    for r in reports.REPORTS:
        assert r.summary and r.url.startswith("https://elections.maryland.gov/")
        assert r.required_by == "" or r.required_by.split()[0] in ("Required", "Requested")


def test_shared_file_is_archived_once():
    shared = [r for r in reports.REPORTS if r.file == "Schaefer_Center_Final_Report.pdf"]
    assert len(shared) == 2
    assert len({r.source_id for r in shared}) == 1


# --- the precinct reference --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "code"),
    [(1000.1, "001-000"), (6005.2, "006-005"), (10001.0, "010-001"), ("01001.9.2", "001-001")],
)
def test_precinct_code_reads_the_workbooks_forms(value, code):
    assert rd.precinct_code(value) == code


COUNTY_PDF = """Date: 5/1/2026
County Precincts Ghost Precincts Total (No Ghosts) Polling Places
{rows}
Grand Total {p} {g} {t} {pl}
"""


def county_text(rows: dict[str, tuple[int, int, int, int]], grand=None) -> str:
    lines = "\n".join(f"{c} {a} {b} {t} {pl}" for c, (a, b, t, pl) in rows.items())
    sums = grand or tuple(sum(v[i] for v in rows.values()) for i in range(4))
    return COUNTY_PDF.format(rows=lines, p=sums[0], g=sums[1], t=sums[2], pl=sums[3])


def all_counties(**overrides):
    from skipjack.pipeline.results import COUNTY_CODES

    printed = {
        c if c in ("Baltimore City", "Baltimore County") else f"{c} County": (2, 0, 2, 1)
        for c in COUNTY_CODES.values()
    }
    printed["Saint Mary's County"] = printed.pop("St. Mary's County")
    printed.update(overrides)
    return printed


def test_county_counts_are_read_and_summed_against_the_grand_total():
    counts = rd.read_counts(county_text(all_counties()), by_district=False)
    assert len(counts) == 24
    assert counts[("", "St. Mary's")].total == 2
    assert counts[("", "Baltimore County")].places == 1
    with pytest.raises(rd.ReportParseError, match="Grand Total"):
        rd.read_counts(county_text(all_counties(), grand=(48, 0, 48, 25)), by_district=False)


def test_district_counts_take_either_heading():
    text = """Legislative Sub District 01A
Allegany County 6 0 6 6
Legislative District 04
Frederick County 35 0 35 34
"""
    counts = rd.read_counts(text, by_district=True)
    assert counts[("01A", "Allegany")].places == 6
    assert counts[("04", "Frederick")].total == 35


def reference_rows(counties: dict[str, int]):
    precincts = [
        {"county": c, "precinct": f"001-{i:03d}", "legislative": "01A", "congressional": "06"}
        for c, n in counties.items()
        for i in range(n)
    ]
    places = [{"county": c} for c, n in counties.items() for _ in range(1)]
    return precincts, places


def counts_for(precincts, places):
    from collections import Counter

    n = Counter(p["county"] for p in precincts)
    pl = Counter(p["county"] for p in places)
    county = {("", c): rd.Count(n[c], 0, n[c], pl[c]) for c in n}
    district = {(d, c): rd.Count(n[c], 0, n[c], pl[c]) for c in n for d in ("01A",)}
    return {
        "county": county,
        "legislative": district,
        "congressional": {("06", c): v for (_, c), v in district.items()},
    }


def test_reference_check_passes_and_raises_on_any_unregistered_difference(monkeypatch):
    monkeypatch.setattr(rd, "MISSING_PRECINCTS", set())
    monkeypatch.setattr(rd, "PLACE_DIFFERENCES", {})
    precincts, places = reference_rows({"Allegany": 3, "Garrett": 2})
    counts = counts_for(precincts, places)
    checks = rd.check_reference(precincts, places, counts)
    assert checks["precincts"] == checks["precincts_pdf"] == 5

    counts["county"][("", "Garrett")] = rd.Count(3, 0, 3, 1)
    with pytest.raises(rd.ReportParseError, match="Garrett: 2 precincts"):
        rd.check_reference(precincts, places, counts)

    counts = counts_for(precincts, places)
    counts["county"][("", "Garrett")] = rd.Count(2, 0, 2, 2)
    with pytest.raises(rd.ReportParseError, match="polling places"):
        rd.check_reference(precincts, places, counts)

    counts = counts_for(precincts, places)
    counts["legislative"][("01A", "Allegany")] = rd.Count(4, 0, 4, 1)
    with pytest.raises(rd.ReportParseError, match="legislative"):
        rd.check_reference(precincts, places, counts)


def test_a_registered_missing_precinct_is_allowed_once(monkeypatch):
    monkeypatch.setattr(rd, "MISSING_PRECINCTS", {("Garrett", "001-009")})
    monkeypatch.setattr(rd, "PLACE_DIFFERENCES", {})
    precincts, places = reference_rows({"Allegany": 3, "Garrett": 2})
    counts = counts_for(precincts, places)
    for kind, key in (("county", ""), ("legislative", "01A"), ("congressional", "06")):
        counts[kind][(key, "Garrett")] = rd.Count(3, 0, 3, 1)
    rd.check_reference(precincts, places, counts)
    for kind, key in (("county", ""), ("legislative", "01A"), ("congressional", "06")):
        counts[kind][(key, "Garrett")] = rd.Count(4, 0, 4, 1)
    with pytest.raises(rd.ReportParseError):
        rd.check_reference(precincts, places, counts)


@archived
def test_the_archived_reference_passes_its_checks(tmp_path):
    checks = rd.precincts(out_dir=tmp_path)
    assert checks["precincts"] == 1978 and checks["precincts_pdf"] == 1979
    assert checks["polling_places"] == 1462
    rows = (tmp_path / "precincts_gp26.csv").read_text().splitlines()
    assert rows[0].split(",") == rd.PRECINCT_COLUMNS
    assert any(r.startswith("Anne Arundel,004-018,") and ",21,05," in r for r in rows)


# --- wait times -------------------------------------------------------------------------------

TABLE_7 = """Table 7: Estimated Wait Times by Jurisdiction for the 2012 and 2014 General Elections
County
{rows}
Maryland {state}
"""


def table_7(rows: list[str], state: str) -> str:
    return TABLE_7.format(rows="\n".join(rows), state=state)


def county_lines(n=24):
    from skipjack.pipeline.results import COUNTY_CODES

    names = ["Saint Mary's" if c == "St. Mary's" else c for c in COUNTY_CODES.values()][:n]
    # one county with waits, the rest with blank waited cells
    lines = [f"{names[0]} 1,000 100 10.0% 2,000 20 1.0% 500 0.0% 1,000 0.0%"]
    lines += [f"{c} 1,000 0.0% 2,000 0.0% 500 0.0% 1,000 0.0%" for c in names[1:]]
    return lines


def test_table_7_reads_blank_cells_as_zero_and_checks_the_maryland_row():
    state = "24,000 100 0.4% 48,000 20 0.0% 12,000 0.0% 24,000 0.0%"
    rows, totals = rd.read_table_7(table_7(county_lines(), state))
    assert len(rows) == 96
    allegany = [r for r in rows if r["county"] == "Allegany" and r["election"] == "GG12"]
    assert [(r["period"], r["waited_over_30"]) for r in allegany] == [
        ("early", 100),
        ("election_day", 20),
    ]
    assert {r["county"] for r in rows} >= {"St. Mary's", "Baltimore County"}
    assert totals["GG12 early"]["voted"] == 24000

    with pytest.raises(rd.ReportParseError, match="sum to Maryland"):
        rd.read_table_7(table_7(county_lines(), state.replace("24,000 100", "24,000 101", 1)))
    with pytest.raises(rd.ReportParseError, match="share"):
        lines = county_lines()
        lines[0] = lines[0].replace("10.0%", "12.0%")
        rd.read_table_7(table_7(lines, state))


def test_observed_tables_read_three_early_and_four_election_day_rows():
    text = """Table 12: Wait Time Statistics for Early Voting by Jurisdiction (Minutes)
Baltimore City 10.3 5.0 24.4
Baltimore County 5.7 5.5 12.0
Prince George's County 8.1 3.8 29.0
Table 13: Wait Time Statistics for Election Day by Jurisdiction (Minutes)
Anne Arundel County 6.8 4.0 29.5
Baltimore City 7.5 6.0 21.3
Baltimore County 5.6 4.5 12.0
Prince George's County 7.0 3.0 29.0
"""
    rows = rd.read_observed(text)
    assert [(r["county"], r["period"]) for r in rows][:2] == [
        ("Baltimore City", "early"),
        ("Baltimore County", "early"),
    ]
    assert rows[3]["county"] == "Anne Arundel" and rows[3]["median_minutes"] == 6.8
    with pytest.raises(rd.ReportParseError):
        rd.read_observed(text.replace("Anne Arundel County 6.8 4.0 29.5\n", ""))


@archived
def test_the_archived_wait_tables_pass_their_checks(tmp_path):
    checks = rd.wait_times(out_dir=tmp_path)
    assert checks["table_7_rows"] == 96 and checks["observed_rows"] == 7
    assert checks["table_7_maryland"]["GG12 early"] == {
        "voted": 430547,
        "waited_over_30": 209183,
        "share_over_30": 48.6,
    }


# --- the pages ----------------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch, tmp_path):
    """A database with the registry, two counties' precincts and a few wait-time rows."""
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQL)
    data = tmp_path / "data"
    (data / "reports").mkdir(parents=True)
    rd.load_reports(c, data)  # the registry alone
    for county, precinct, place, voters in (
        ("Allegany", "001-000", "1", 600),
        ("Allegany", "002-000", "1", 400),
        ("Garrett", "001-000", "2", 300),
    ):
        c.execute(
            "INSERT INTO report_precincts (county, precinct, pieces, place_id, legislative,"
            " congressional, dem, rep, non, voters) VALUES (?,?,1,?,'01A','06',0,0,?,?)",
            (county, precinct, place, voters, voters),
        )
    for county, place, building, precincts, voters in (
        ("Allegany", "1", "SCHOOL", 2, 1000),
        ("Garrett", "2", "CHURCH", 1, 300),
    ):
        c.execute(
            "INSERT INTO report_polling_places (county, place_id, name, address, building_type,"
            " college_nearby, precincts, voters) VALUES (?,?,?,?,?,0,?,?)",
            (county, place, f"{county} hall", "1 Main St", building, precincts, voters),
        )
    for county, election, period, voted, waited in (
        ("Allegany", "GG12", "early", 1000, 100),
        ("Allegany", "GG12", "election_day", 2000, 0),
        ("Allegany", "GG14", "early", 500, 0),
        ("Allegany", "GG14", "election_day", 1000, 5),
        ("Garrett", "GG12", "early", 1000, 0),
        ("Garrett", "GG12", "election_day", 2000, 20),
        ("Garrett", "GG14", "early", 500, 0),
        ("Garrett", "GG14", "election_day", 1000, 0),
    ):
        c.execute(
            "INSERT INTO report_wait_times (study, election, county, period, basis, voted,"
            " waited_over_30) VALUES (?,?,?,?,'estimated',?,?)",
            (rd.WAIT_2014, election, county, period, voted, waited),
        )
    c.execute(
        "INSERT INTO report_wait_times (study, election, county, period, basis, median_minutes,"
        " mode_minutes, range_minutes) VALUES (?,'PG16','Baltimore City','early','observed',"
        " 10.3, 5.0, 24.4)",
        (rd.WAIT_2016,),
    )

    @contextmanager
    def fake_get_db():
        yield c

    monkeypatch.setattr(reports_route, "get_db", fake_get_db)
    yield TestClient(create_app())


def text(client, url: str) -> str:
    """A page's HTML with its whitespace runs collapsed, as a reader sees the words."""
    return " ".join(client.get(url).text.split())


def test_index_lists_every_heading_and_links_the_data_pages(client):
    html = text(client, "/reports/")
    for group in reports.GROUPS:
        assert group.replace("'", "&#39;") in html
    assert "12 documents from 2013 to 2026" in html
    assert 'href="/reports/precincts/"' in html and 'href="/reports/wait-times/"' in html
    assert html.count("it is one file") == 2
    assert "Requested by the Baltimore City Board of Elections" in html
    assert "PDF, 1 page<" in html and "PDF, 1 pages" not in html


def test_precincts_page_ranks_voters_per_polling_place(client):
    html = text(client, "/reports/precincts/")
    assert "A polling place in Allegany served 1,000 voters on average" in html
    assert "one in Garrett served 300" in html
    assert "3 precincts voting at 2 polling places" in html
    assert 'href="/downloads/reports/precincts_gp26.csv"' in html


def test_wait_times_page_says_the_figures_are_estimates(client):
    html = text(client, "/reports/wait-times/")
    assert "estimates from a model" in html
    assert "estimated that 5.0% of early voters" in html  # 100 of 2,000
    assert "Allegany had the highest estimated share" in html
    assert "10.3 min." in html


def test_data_pages_404_without_their_tables(client, monkeypatch):
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQL)

    @contextmanager
    def empty():
        yield c

    monkeypatch.setattr(reports_route, "get_db", empty)
    for url in ("/reports/", "/reports/precincts/", "/reports/wait-times/"):
        assert client.get(url).status_code == 404


def test_check_lists_documents_new_to_and_gone_from_the_page():
    links = [r.path.replace("%20", " ") for r in reports.distinct_files()]
    html = "".join(f'<a href="../{p}">x</a>' for p in links[1:])  # the first is gone
    html += '<a href="documents/New Report.pdf">new</a><a href="index.html">not a document</a>'
    found = reports.check(html)
    assert found["new"] == ["https://elections.maryland.gov/press_room/documents/New Report.pdf"]
    assert found["gone"] == [reports.distinct_files()[0].url]
    assert reports.check(html.replace("New Report", "Other"))["gone"] == found["gone"]
