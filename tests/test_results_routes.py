"""Tests for the /results/ pages: routes, templates and 404s.

The first half runs the app against a small in-memory database (get_db is swapped, as in the
race tests); the last test renders every page of two real elections when skipjack.db has them.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from skipjack.models import SCHEMA_SQL
from skipjack.web import results
from skipjack.web.app import configure_templates, create_app
from skipjack.web.db import DB_PATH
from skipjack.web.routes import results as results_route


def add(conn, election, county, party_file, office, district, candidates):
    """Rows for one contest in one county; a candidate is (name, party, winner, votes, ...)
    with votes a {vote type stem: n} dict, then optionally an `against` count and write_in."""
    code = {"Allegany": "01", "Garrett": "11", "Baltimore City": "03", "Prince George's": "17"}[
        county
    ]
    sid = f"sbe-results-{election}-county-{code}-{party_file}"
    conn.execute(
        "INSERT OR IGNORE INTO sources (source_id, source_url, source_name, fetch_date)"
        " VALUES (?, ?, 'sbe', '2026-10-15')",
        (sid, f"https://elections.maryland.gov/x/{sid}.csv"),
    )
    for name, party, winner, votes, *extra in candidates:
        against = extra[0] if extra else None
        write_in = extra[1] if len(extra) > 1 else 0
        cur = conn.execute(
            """INSERT INTO results_county (source_id, election, county, party_file, office,
               district, candidate, party, winner, write_in, total_votes, total_against)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sid, election, county, party_file, office, district, name, party, int(winner),
             write_in, sum(votes.values()), against),
        )  # fmt: skip
        for stem, n in votes.items():
            conn.execute(
                "INSERT INTO results_votes (result_id, vote_type, votes, votes_against)"
                " VALUES (?, ?, ?, NULL)",
                (cur.lastrowid, stem, n),
            )


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(results, "N_COUNTIES", 2)  # a statewide office is on both counties
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)

    @contextmanager
    def fake_get_db():
        yield conn

    monkeypatch.setattr(results_route, "get_db", fake_get_db)
    yield conn
    conn.close()


@pytest.fixture
def data(db):
    """GP26 (primary) and PG24 (general) in Allegany and Garrett."""
    for county, moore, felber in (("Allegany", 100, 30), ("Garrett", 20, 60)):
        add(db, "GP26", county, "dem", "Governor / Lt. Governor", "",
            [("Wes Moore", "DEM", True, {"early": moore, "mail_in_2": 1}),
             ("Eric Felber", "DEM", False, {"early": felber})])  # fmt: skip
        add(db, "GP26", county, "rep", "Governor / Lt. Governor", "",
            [("Dan Cox", "REP", True, {"early": 40}), ("Kelly Schulz", "REP", False, {"early": 9})])  # fmt: skip
    add(
        db,
        "GP26",
        "Allegany",
        "dem",
        "State Senator",
        "1",
        [("Sen One", "DEM", True, {"early": 5})],
    )
    add(db, "GP26", "Garrett", "dem", "Sheriff", "", [("Sam Sheriff", "DEM", True, {"early": 9})])
    add(
        db,
        "GP26",
        "Garrett",
        "non",
        "Board of Education",
        "1",
        [("Bea Board", "NON", True, {"early": 3})],
    )
    for county, trump, harris in (("Allegany", 70, 30), ("Garrett", 50, 10)):
        add(db, "PG24", county, "all", "President - Vice Pres", "",
            [("Trump", "REP", False, {"early": trump}),
             ("Harris", "DEM", True, {"early": harris}),
             ("Write-ins", "", False, {"early": 1}, None, 1)])  # fmt: skip
        add(db, "PG24", county, "all", "Appeals Judge MD at Lrg", "",
            [("Judge J", "", True, {"early": 80}, 20)])  # fmt: skip
        add(db, "PG24", county, "all", "Sheriff", "", [("Sal Sheriff", "REP", True, {"early": 4})])
    return db


@pytest.fixture
def client(data):
    return TestClient(create_app())


def test_index_lists_elections_newest_first_primary_beside_general(client):
    html = client.get("/results/").text
    assert html.index("2026 Gubernatorial Primary") < html.index("2024 Presidential General")
    assert 'href="/results/gp26/"' in html and 'href="/results/pg24/"' in html
    # a year selector over the archive, each year's elections under its own panel
    assert '<a href="#y2026">2026</a>' in html and '<a href="#y2024">2024</a>' in html
    assert 'id="y2026-title">2026</h3>' in html and 'id="y2024-title">2024</h3>' in html
    assert html.index('id="y2026"') < html.index('id="y2024"')


def test_index_empty_state(db):
    html = TestClient(create_app()).get("/results/").text
    assert "no election results on this site yet" in html


def test_primary_hub_groups_per_party_with_totals_and_leaves_out_local(client):
    html = client.get("/results/gp26/").text
    assert "Governor / Lt. Governor (Democratic)" in html
    assert "Governor / Lt. Governor (Republican)" in html
    assert html.index("(Democratic)") < html.index("(Republican)")
    assert ">122<" in html and ">90<" in html  # Moore 101 + 21, Felber 30 + 60, over two counties
    assert ">80<" in html  # Cox's 40 + 40
    assert 'href="/results/gp26/governor-lt-governor-dem/"' in html
    assert 'href="/results/gp26/state-senator-1-dem/"' in html  # compact district list
    assert "<details" in html
    assert "Sheriff" not in html and "Board of Education" not in html
    assert "files behind this election" in html
    assert "State Board of Elections" in html


def test_general_hub_one_list_spans_parties(client):
    html = client.get("/results/pg24/").text
    assert "President / Vice President" in html
    assert "Supreme Court of Maryland judges, at large" in html
    assert "(Democratic)" not in html
    assert "Against" in html  # the retention question's against column
    assert "Sheriff" not in html


def test_winner_mark_has_hidden_text_and_follows_the_sbe_flag(client):
    html = client.get("/results/pg24/president-vice-pres-all/").text
    harris = re.search(r"<th scope=\"row\">Harris.*?</th>", html, re.S).group(0)
    trump = re.search(r"<th scope=\"row\">Trump.*?</th>", html, re.S).group(0)
    assert "Winner</span>" in harris and '<span aria-hidden="true">&#10003;</span>' in harris
    assert "inner" not in trump  # Trump has more votes; the SBE did not flag him


def test_contest_page_candidates_county_table_and_map(client):
    html = client.get("/results/gp26/governor-lt-governor-dem/").text
    assert "<h1>Governor / Lt. Governor (Democratic)</h1>" in html
    assert 'id="county-allegany"' in html and 'id="county-garrett"' in html
    assert "<caption" in html and 'scope="col"' in html
    assert "<svg" in html and 'class="county-map"' in html
    assert 'href="#county-allegany"' in html  # the map links to the table rows
    assert 'href="/results/gp26/county/allegany/"' in html
    # Garrett's leader is Felber: marked 'leads', not 'winner'
    garrett = re.search(r'<tr id="county-garrett">.*?</tr>', html, re.S).group(0)
    assert garrett.count("> leads</span>") == 1
    assert garrett.index("60") < garrett.index("leads")
    assert "Mail-In Ballot 2" in html
    assert "two separate counts of mail-in ballots" in " ".join(html.split())
    assert "second canvass" not in html
    assert "elections.maryland.gov/x/sbe-results-GP26-county-01-dem.csv" in html


def test_general_contest_has_the_margin_map_and_write_in_label(client):
    html = client.get("/results/pg24/president-vice-pres-all/").text
    assert "Democratic minus Republican" in html
    assert "(write-in)" in html


def test_retention_contest_has_no_map_and_an_against_column(client):
    html = client.get("/results/pg24/appeals-judge-md-at-lrg-all/").text
    assert 'class="county-map"' not in html
    assert "Judge J against" in html and "Judge J for" in html
    assert "leads" not in html  # no leader in a for/against question


def test_against_column_only_where_present(client):
    assert "against" not in client.get("/results/pg24/president-vice-pres-all/").text.lower()


def test_county_index(client):
    html = client.get("/results/gp26/county/").text
    assert 'href="/results/gp26/county/allegany/"' in html
    assert 'href="/results/gp26/county/garrett/"' in html


def test_primary_county_page_has_d_r_and_np_sections(client):
    html = client.get("/results/gp26/county/garrett/").text
    for section in ("section-dem", "section-rep", "section-non"):
        assert f'id="{section}"' in html
    assert "Democratic ballot" in html and "Nonpartisan ballot" in html
    # a statewide contest links to its page and has an anchor; a local one has neither
    assert 'id="governor-lt-governor-dem"' in html
    assert 'href="/results/gp26/governor-lt-governor-dem/"' in html
    assert 'id="sheriff-dem"' in html
    assert re.search(r"<h3>Sheriff \(Democratic\) <span", html)  # local: a title, no link
    assert "Election Night" in html and "Mail-In Ballot 2" in html
    assert 'id="section-non"' in html
    allegany = client.get("/results/gp26/county/allegany/").text
    assert 'id="section-non"' not in allegany


def test_general_county_page_is_one_list_with_against_only_where_present(client):
    html = client.get("/results/pg24/county/allegany/").text
    assert 'id="section-all"' in html and "section-dem" not in html
    assert "ballot</h2>" not in html
    president = html[html.index('id="president-vice-pres-all"') :]
    president = president[: president.index("</article>")]
    assert "Against" not in president
    judge = html[html.index('id="appeals-judge-md-at-lrg-all"') :]
    judge = judge[: judge.index("</article>")]
    assert "Against" in judge


def test_county_page_labels_the_flag_as_contest_wide_and_the_county_leader_separately(client):
    html = client.get("/results/gp26/county/garrett/").text
    art = html[html.index('id="governor-lt-governor-dem"') :]
    art = art[: art.index("</article>")]
    felber = re.search(r"<th scope=\"row\">Eric Felber.*?</th>", art, re.S).group(0)
    moore = re.search(r"<th scope=\"row\">Wes Moore.*?</th>", art, re.S).group(0)
    assert "leads here" in felber and "winner" not in felber and "won statewide" not in felber
    assert "won statewide" in moore and "leads here" not in moore
    senate = client.get("/results/gp26/county/allegany/").text
    assert "won the district" in senate
    # a local contest: the flag is the county's own result, and it is labelled as a county office
    sheriff = html[html.index('id="sheriff-dem"') :]
    sheriff = sheriff[: sheriff.index("</article>")]
    assert "county office" in sheriff and '<span class="sr-only"> winner</span>' in sheriff


def test_retention_county_table_has_no_total_column_and_ties_are_marked(client, data):
    html = client.get("/results/pg24/appeals-judge-md-at-lrg-all/").text
    table = html[html.index("<table data-sortable") :]
    assert ">Total<" not in table.split("</thead>")[0]
    add(
        data,
        "PG24",
        "Allegany",
        "all",
        "U.S. Congress",
        "3",
        [("A", "DEM", True, {"early": 5}), ("B", "REP", False, {"early": 5})],
    )
    add(
        data,
        "PG24",
        "Garrett",
        "all",
        "U.S. Congress",
        "3",
        [("A", "DEM", True, {"early": 5}), ("B", "REP", False, {"early": 1})],
    )
    html = client.get("/results/pg24/u-s-congress-3-all/").text
    allegany = re.search(r'<tr id="county-allegany">.*?</tr>', html, re.S).group(0)
    assert allegany.count("> tied</span>") == 2 and "leads" not in allegany


def test_duplicate_local_slugs_get_unique_anchors(client, data):
    for office in ("DEM Cent Comm at Large", "Dem Cent Comm at Large"):
        add(data, "GP26", "Garrett", "dem", office, "", [("X", "DEM", True, {"early": 1})])
    html = client.get("/results/gp26/county/garrett/").text
    ids = re.findall(r'<article class="contest-card" id="([^"]+)"', html)
    assert len(ids) == len(set(ids)) and "dem-cent-comm-at-large-dem-2" in ids


@pytest.mark.parametrize(
    "url",
    [
        "/results/zz99/",
        "/results/zz99/county/",
        "/results/gp26/county/atlantis/",
        "/results/gp26/no-such-contest/",
        "/results/gp26/sheriff-dem/",  # a local contest has no page
        "/results/gp26/county/county/",
    ],
)
def test_unknown_slugs_are_404(client, url):
    assert client.get(url).status_code == 404


def test_county_routes_are_not_read_as_contests(client):
    assert client.get("/results/gp26/county/").status_code == 200
    assert "by county" in client.get("/results/gp26/county/").text.lower()


def test_nav_link_on_a_normal_page(db):
    assert 'href="/results/"' in TestClient(create_app()).get("/about").text


def test_pages_use_the_base_path(data):
    app = create_app()
    configure_templates(app.state.templates, base="/skipjack", static_site=True)
    client = TestClient(app)
    for url in (
        "/results/",
        "/results/gp26/",
        "/results/gp26/county/",
        "/results/gp26/county/garrett/",
        "/results/gp26/governor-lt-governor-dem/",
        "/results/county/",
        "/results/county/garrett/",
    ):
        html = client.get(url).text
        assert 'href="/skipjack/results/' in html
        assert 'href="/results/' not in html
        assert 'src="/static' not in html and 'href="/static' not in html


def _article(html, anchor):
    art = html[html.index(f'id="{anchor}"') :]
    return art[: art.index("</article>")]


def test_district_map_links_only_counties_that_have_a_row(client):
    html = client.get("/results/gp26/state-senator-1-dem/").text  # Allegany only
    assert 'id="county-allegany"' in html and 'id="county-garrett"' not in html
    assert 'href="#county-allegany"' in html
    assert 'href="#county-garrett"' not in html
    assert 'aria-label="Garrett: not on the ballot, or no votes cast"' in html  # still drawn


def test_other_maps_keep_their_links_and_markup(client):
    from skipjack.web.maps import Scale, county_map

    scale = Scale("seq", [1, 2, 3, 4])
    assert all("linked" not in c for c in county_map("x", "T", {}, scale, str)["counties"])
    linked = county_map("x", "T", {}, scale, str, linked_counties={"Garrett"})["counties"]
    assert {c["name"] for c in linked if c["linked"]} == {"Garrett"}


def test_district_contest_is_headed_totals_not_statewide(client):
    senate = client.get("/results/gp26/state-senator-1-dem/").text
    assert "<h2>Totals</h2>" in senate and "<h2>Statewide result</h2>" not in senate
    assert "statewide" not in senate.lower()
    assert "<h2>Statewide result</h2>" in client.get("/results/gp26/governor-lt-governor-dem/").text


def test_hub_does_not_call_district_totals_statewide(client, data):
    add(data, "GP26", "Allegany", "dem", "Representative in Congress", "1",
        [("Rep One", "DEM", True, {"early": 5})])  # fmt: skip
    html = client.get("/results/gp26/").text
    assert "Representative in Congress, District 1 (Democratic), totals" in html
    assert "District 1 (Democratic), statewide" not in html
    assert "Governor / Lt. Governor (Democratic), statewide totals" in html


def test_retention_contest_notes_and_labels(client):
    html = client.get("/results/pg24/appeals-judge-md-at-lrg-all/").text
    assert "retained" in html and "won statewide" not in html
    assert '>Early <span class="muted">for</span>' in html
    assert "retention result" in html
    assert "votes cast, not of voters" not in html


def test_two_candidate_races_show_the_mail_note_once_and_softened(client):
    html = " ".join(client.get("/results/gp26/county/allegany/").text.split())
    assert html.count("two separate counts of mail-in ballots, as labelled") == 1
    assert "second canvass" not in html


def test_county_page_explains_the_check_mark_once(client):
    html = " ".join(client.get("/results/gp26/county/garrett/").text.split())
    assert "State Board's winner flag for the contest in this county" not in html
    assert html.count("a check mark is the result of the whole contest") == 1
    assert "won statewide, won the district, or retained" in html
    assert "retained" in client.get("/results/pg24/county/allegany/").text


def test_county_page_marks_no_leader_on_local_or_multi_winner_contests(client, data):
    html = client.get("/results/gp26/county/garrett/").text
    assert "leads here" not in _article(html, "sheriff-dem")  # local: leader is the winner
    add(data, "GP26", "Allegany", "dem", "House of Delegates", "2A",
        [("Del A", "DEM", True, {"early": 9}), ("Del B", "DEM", True, {"early": 9}),
         ("Del C", "DEM", False, {"early": 3})])  # fmt: skip
    add(data, "GP26", "Garrett", "dem", "House of Delegates", "2A",
        [("Del A", "DEM", True, {"early": 4}), ("Del B", "DEM", True, {"early": 4}),
         ("Del C", "DEM", False, {"early": 1})])  # fmt: skip
    county = _article(
        client.get("/results/gp26/county/allegany/").text, "house-of-delegates-2a-dem"
    )
    assert "leads here" not in county and "tied for the most" not in county
    page = client.get("/results/gp26/house-of-delegates-2a-dem/").text
    assert "tied for the most" not in page and 'class="num leader"' not in page
    assert "votes cast, not of voters" in page
    assert "a dot marks" not in page


def test_hub_shows_each_winners_own_votes(client, data):
    add(data, "GP26", "Allegany", "dem", "House of Delegates", "2A",
        [("Del A", "DEM", True, {"early": 4010}), ("Del B", "DEM", True, {"early": 4093})])  # fmt: skip
    html = client.get("/results/gp26/").text
    row = re.search(r"<th scope=\"row\"><a[^>]*>2A</a></th>\s*<td>.*?</td>", html, re.S).group(0)
    assert "4,010" in row and "4,093" in row and "8,103" not in html
    assert ">Votes<" not in html.split("district-list")[1]


def test_hub_cards_list_named_candidates_and_count_write_ins(client):
    html = client.get("/results/pg24/").text
    president = html[html.index("President / Vice President") :]
    president = president[: president.index("</article>")]
    assert "Write-ins" not in president
    assert "and 2 write-in candidates" in president or "and 1 write-in candidate<" in president
    assert "(write-in)" in client.get("/results/pg24/president-vice-pres-all/").text


def test_index_and_county_index_copy(client):
    index = client.get("/results/").text
    assert "election data page" in index and "elections.maryland.gov" in index
    county_index = client.get("/results/gp26/county/").text
    assert "with the vote counts by way of voting" in county_index
    assert "Every contest on a county's ballot, with" not in county_index


# --- real data ---------------------------------------------------------------------------


def _real_results() -> bool:
    if not DB_PATH.exists():
        return False
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute("SELECT COUNT(*) FROM results_county").fetchone()[0] > 0
    except sqlite3.Error:
        return False
    finally:
        conn.close()


@pytest.mark.skipif(not _real_results(), reason="skipjack.db has no results rows")
@pytest.mark.parametrize("code", ["GP26", "PP20"])
def test_real_every_page_renders(code):
    from skipjack.web.db import get_db

    client = TestClient(create_app())
    with get_db() as conn:
        urls = [f"/results/{code.lower()}/", f"/results/{code.lower()}/county/"]
        urls += [f"/results/{code.lower()}/{s}/" for s in results.contest_slugs(conn, code)]
        urls += [f"/results/{code.lower()}/county/{s}/" for s in results.county_slugs(conn, code)]
    assert len(urls) > 30
    for url in urls:
        response = client.get(url)
        assert response.status_code == 200, url
        text = response.text
        assert not re.search(r"\bNone\b", text), url
        assert not re.search(r"<tbody>\s*</tbody>", text), url
    assert client.get("/results/").status_code == 200


def test_general_county_page_has_the_ahead_of_the_ticket_table(client):
    # Allegany PG24: Trump 70, Harris 30; the sheriff (REP, 4 votes) is unopposed
    html = client.get("/results/pg24/county/allegany/").text
    assert 'id="outran"' in html and 'href="#outran"' in html
    section = html[html.index('id="outran"') :]
    assert "Trump, REP: 70" in section and "Harris, DEM: 30" in section
    assert "No candidate on this ballot could be compared." in section


def test_primary_county_page_has_no_ahead_of_the_ticket_table(client):
    assert 'id="outran"' not in client.get("/results/gp26/county/garrett/").text


# --- results over time -------------------------------------------------------------------


@pytest.fixture
def history_client(data):
    """The fixture elections plus a GG22 general, so a county has two top-of-ticket points."""
    for county, cox, moore in (("Allegany", 60, 40), ("Garrett", 70, 30)):
        add(data, "GG22", county, "all", "Governor / Lt. Governor", "",
            [("Dan Cox", "REP", False, {"early": cox}), ("Wes Moore", "DEM", True, {"early": moore})])  # fmt: skip
        add(data, "GG22", county, "all", "Sheriff", "",
            [("Sal Sheriff", "REP", True, {"early": 50}), ("Dee Sheriff", "DEM", False, {"early": 30})])  # fmt: skip
    return TestClient(create_app())


def test_trends_index_lists_every_county_with_the_shift_and_the_map(history_client):
    html = history_client.get("/results/county/").text
    assert "<h1>Results by county, over time</h1>" in html
    assert 'href="/results/county/allegany/"' in html and 'href="/results/county/garrett/"' in html
    assert "data-sortable" in html
    # Allegany: Cox +20 in 2022 to Trump +40 in 2024 (of 101 votes with the write-in)
    table = html[html.index("<tbody>") :]
    row = table[table.index('href="/results/county/allegany/"') :]
    row = row[: row.index("</tr>")]
    assert "Republicans +39.6" in row
    assert "+19.6 Rep" in row  # the shifts name the party moved toward
    assert "−19.6" not in row
    # every county's first general is the same year, so it goes in the header
    assert "Shift since 2022" in html and "(since 2022)" not in row
    # each shift has a bar out from the centre, red to the left for a Republican shift
    assert '<span class="trend-bar-fill trend-bar-rep" style="right: 50%;' in row
    assert "Republicans +20.0" in row  # the latest governor's race
    # every county shares the years, so they go in the headers, not the cells
    assert "Latest governor, 2022" in html and "Latest president, 2024" in html
    assert "Shift, 2022 to 2024" in html and "(2022 to 2024)" not in row
    assert ">Generals<" not in html and ">Primaries<" not in html
    assert 'id="map-trends-shift"' in html and "map-defs" in html
    assert 'href="/results/county/montgomery/"' in html  # the map links every county


def test_trends_county_page_sections_and_links(history_client):
    html = history_client.get("/results/county/allegany/").text
    assert "<h1>Allegany: results over time</h1>" in html
    for anchor in ("lean", "ballot", "ballots", "disagreements", "more"):
        assert f'<h2 id="{anchor}">' in html, anchor
    # the page menu: the overview is current, and each page under it is linked
    assert '<a href="/results/county/allegany/" aria-current="page">Overview</a>' in html
    for part in ("offices", "voting", "primaries"):
        assert f'<a href="/results/county/allegany/{part}/">' in html, part
    offices = history_client.get("/results/county/allegany/offices/").text
    assert "<h1>Allegany: offices, over time</h1>" in offices
    assert '<a href="/results/county/allegany/offices/" aria-current="page">Offices</a>' in offices
    for anchor in ("federal", "state", "county", "ticket", "winners"):
        assert f'href="#{anchor}"' in offices, anchor
    for level in ("Federal", "State", "County"):
        assert f'<h2 id="{level.lower()}">{level}</h2>' in offices
    # the grid's office names lead to the offices page, where the same links stay in the page
    assert 'href="/results/county/allegany/offices/#sheriff"' in html
    assert 'href="#sheriff"' in offices
    assert history_client.get("/results/county/allegany/nope/").status_code == 404
    # the ballot grid links each margin cell to the election's county page
    grid = html[html.index('id="ballot"') :]
    assert '<a href="/results/gg22/county/allegany/#' in grid
    assert "R+20.0" in grid
    assert "R only" in grid  # the sheriff in 2024 had no Democrat
    assert "source-strip" in html and "elections.maryland.gov" in html
    assert 'href="/results/county/allegany/"' in html  # the county nav's own link
    assert 'href="/voters/county/allegany/"' in html


def test_trends_county_page_tables_carry_the_summary(history_client):
    html = history_client.get("/results/county/allegany/").text
    lean = html[html.index('id="lean"') : html.index('id="ballot"')]
    assert "2022" in lean and "2024" in lean
    offices = history_client.get("/results/county/allegany/offices/").text
    winners = offices[offices.index('id="winners"') :]
    assert "Sal Sheriff (REP)" in winners and "2022, 2024" in winners
    primaries = history_client.get("/results/county/allegany/primaries/").text
    assert "<h1>Allegany: primaries, over time</h1>" in primaries
    assert "Wes Moore" in primaries and "Dan Cox" in primaries
    assert '<h2 id="dem-primaries">Democratic primaries</h2>' in primaries
    assert 'href="#dem-primaries"' in primaries and 'href="#non-primaries"' not in primaries


def test_county_primaries_page_shows_the_newest_year_and_folds_the_rest(history_client, data):
    add(data, "GP22", "Allegany", "dem", "Governor / Lt. Governor", "",
        [("Wes Moore", "DEM", True, {"early": 50}), ("Tom Perez", "DEM", False, {"early": 40})])  # fmt: skip
    html = history_client.get("/results/county/allegany/primaries/").text
    dem = html[html.index('id="dem-primaries"') : html.index('id="rep-primaries"')]
    # 2026 is open under its own heading; 2022 is behind its year, with its contests counted
    assert dem.index("<h3>2026</h3>") < dem.index('<details class="primary-year">')
    assert dem.count('<details class="primary-year">') == 1
    folded = dem[dem.index('<details class="primary-year">') :]
    assert "<summary>2022" in folded and "1 contest</span>" in folded
    assert "Tom Perez" not in dem and folded.count("Wes Moore") == 1  # the winner, not the field
    rep = html[html.index('id="rep-primaries"') :]
    assert "<h3>2026</h3>" in rep and "primary-year" not in rep  # one year: nothing to fold


def test_county_disagreements_are_totalled_and_folded_by_kind_of_election(history_client):
    html = history_client.get("/results/county/garrett/").text
    part = " ".join(html[html.index('id="disagreements"') : html.index("source-strip")].split())
    part = part.replace("&#39;", "'")
    # Garrett led Trump in 2024, Cox in 2022 and Felber in the 2026 Democratic primary
    assert "3 times since 2008, Garrett's voters preferred a candidate who lost statewide" in part
    assert "2 in general elections and 1 in primaries." in part
    assert part.count('<details class="primary-year">') == 2 and "<details open" not in part
    general, primary = part.split('<details class="primary-year">')[1:]
    assert '<summary>General elections <span class="muted">2 contests, 2022 to 2024' in general
    assert "Dan Cox (REP) led here; Wes Moore (DEM) won statewide." in general
    assert '<summary>Primaries <span class="muted">1 contest, 2026</span>' in primary
    assert "2026 Democratic primary" in primary and "Eric Felber (DEM) led here" in primary
    # a county with none in a primary says so and folds only the generals
    allegany = history_client.get("/results/county/allegany/").text
    part = " ".join(allegany[allegany.index('id="disagreements"') :].split())
    assert "2 in general elections and none in primaries." in part
    assert part.count('<details class="primary-year">') == 1 and "<summary>Primaries" not in part


def test_county_overview_sends_an_old_section_link_to_its_page(history_client):
    html = history_client.get("/results/county/allegany/").text
    script = html[html.index("const moved = {") :]
    for old, page in (("winners", "offices"), ("rejections", "voting"), ("primaries", "primaries")):
        assert f'{old}: "{page}"' in script
    assert "location.replace(" in script
    # only the overview held those sections
    assert "const moved" not in history_client.get("/results/county/allegany/offices/").text


def test_trends_unknown_county_is_404(history_client):
    assert history_client.get("/results/county/atlantis/").status_code == 404


def test_trends_routes_are_not_read_as_an_election(client):
    assert client.get("/results/county/").status_code == 200
    assert client.get("/results/county/allegany/").status_code == 200
    assert client.get("/results/gp26/county/").status_code == 200
    assert client.get("/results/gp26/county/allegany/").status_code == 200


def test_results_pages_link_to_the_trends(client):
    assert 'href="/results/county/"' in client.get("/results/").text
    assert "County files start with the 2008 elections." in client.get("/results/").text
    county = client.get("/results/pg24/county/allegany/").text
    assert 'href="/results/county/allegany/">results over time</a>' in county


def test_source_links_can_carry_the_election(history_client, data):
    links = results_route.source_links(
        data,
        ["sbe-results-PG24-county-01-all", "sbe-results-GP26-county-11-dem"],
        with_election=True,
    )
    assert [x["label"] for x in links] == [
        "2024 general, Allegany",
        "2026 primary, Frederick, Democratic",
    ]
    plain = results_route.source_links(data, ["sbe-results-PG24-county-01-all"])
    assert [x["label"] for x in plain] == ["Allegany"]
    html = history_client.get("/results/county/allegany/").text
    strip = html[html.index("source-strip") :]
    assert "2022 general, Allegany" in strip and "2026 primary, Allegany, Democratic" in strip


def test_trends_county_page_draws_each_section_with_a_table_twin(history_client):
    html = history_client.get("/results/county/allegany/").text
    offices = history_client.get("/results/county/allegany/offices/").text
    primaries = history_client.get("/results/county/allegany/primaries/").text
    twin = '<details class="trend-table"><summary>Table</summary>'
    for page, sections in (
        (html, ["lean", "more", "ballot", "ballots", "disagreements"]),
        (offices, ["ticket", "split-tickets"]),
        (primaries, ["electorate", "dem-primaries"]),
    ):
        for a, b in zip(sections, sections[1:], strict=False):
            part = page[page.index(f'id="{a}"') : page.index(f'id="{b}"')]
            if a != "more":
                assert "<svg" in part and twin in part, a
    lean = html[html.index('id="lean"') : html.index('id="more"')]
    # the lead sentence and the hero figures: Cox +20 in 2022, Trump +39.6 in 2024
    flat = " ".join(lean.split())
    assert "Allegany has voted Republican for president or governor in 2 of 2 generals since 2022" in flat  # fmt: skip
    assert "its margin widened from R+20.0 in 2022 to R+39.6 in 2024" in flat
    assert '<p class="trend-hero"><strong>R+39.6</strong>' in lean
    assert "<strong>19.6 points</strong> toward Republicans since 2022" in lean
    assert 'class="trend-dot-rep"' in lean and "lean vs. the state" in lean
    assert "<title>2022 Governor: Allegany R+20.0, Maryland R+30.0, lean +10.0</title>" in lean
    grid = html[html.index('id="ballot"') : html.index('id="ballots"')]
    assert 'id="trend-hatch"' in grid and 'class="trend-cell trend-absent"' in grid
    assert 'class="trend-cell trend-only-rep"' in grid and ">R+20<" in grid
    assert "<title>2022 Sheriff: R+25.0</title>" in grid and "<title>2024 Sheriff: only a Republican on the ballot</title>" in grid  # fmt: skip
    # the federal level: the president has one point, so a table alone, no card
    federal = offices[offices.index('id="federal"') : offices.index('id="state"')]
    assert "<svg" not in federal and 'id="president"' in federal
    county = offices[offices.index('id="county"') : offices.index('id="ticket"')]
    assert '<article class="viz-card trend-card" id="sheriff">' in county
    assert (
        "trend-line-rep" in county
        and '<text x="' in county
        and ">100%<" in county
        and ">38%<" in county
    )  # the latest shares
    # the split tickets come from the committed cast vote records, not the fixture database
    ticket = offices[offices.index('id="ticket"') : offices.index('id="split-tickets"')]
    assert "2022, Governor" in ticket and "Sheriff: Dem share 37.5%, 2.5 points below the Democratic ticket" in ticket  # fmt: skip
    assert 'role="group" aria-label="2022, Governor:' in ticket and 'role="img"' not in ticket
    assert "Presidential years have no county offices on the ballot." in ticket
    voting = history_client.get("/results/county/allegany/voting/").text
    assert (
        sum(p.count('<div class="trend-scroll"><svg') for p in (html, offices, primaries, voting))
        == 8
    )  # every full-width figure scrolls, the three vote-method filters among them
    ballots = html[html.index('id="ballots"') : html.index('id="disagreements"')]
    assert (
        'class="trend-col trend-col-pres"' in ballots and ">101<" in ballots
    )  # the 2024 total, the max and latest
    assert ">D 73%<" in primaries  # 131 Democratic ballots of 180
    # the overview's lines about the pages under it
    more = html[html.index('id="more"') : html.index('id="ballot"')]
    assert "offices on its general ballots since 2022" in more
    assert "voted on the Democratic ballot" in more and "% Democratic." in more
    for page in (html, offices, primaries, voting):
        assert "None" not in page


def test_trends_county_page_marks_new_lines_on_a_redistricted_series(history_client, data):
    for code, name in (("GG18", "Dave Trone"), ("PG24", "April Delaney")):
        add(data, code, "Allegany", "all", "U.S. Congress", "6",
            [("Neil Parrott", "REP", False, {"early": 55}), (name, "DEM", True, {"early": 45})])  # fmt: skip
    offices = history_client.get("/results/county/allegany/offices/").text
    federal = offices[offices.index('id="federal"') : offices.index('id="state"')]
    assert 'id="us_house-6"' in federal and ">new lines<" in federal
    assert "Lines redrawn for 2022." in federal
    html = history_client.get("/results/county/allegany/").text
    # a general without a top-of-ticket contest leaves a gap, not a crash
    assert "2018" in html[html.index('id="lean"') : html.index('id="ballot"')]


def test_trends_baltimore_city_level_is_the_city(history_client, data):
    for code in ("GG22", "PG24"):
        office = "Governor / Lt. Governor" if code == "GG22" else "President - Vice Pres"
        add(data, code, "Baltimore City", "all", office, "",
            [("Rep R", "REP", False, {"early": 30}), ("Dem D", "DEM", True, {"early": 70})])  # fmt: skip
    add(data, "PG24", "Baltimore City", "all", "Mayor", "",
        [("Rep M", "REP", False, {"early": 20}), ("Dem M", "DEM", True, {"early": 80})])  # fmt: skip
    html = history_client.get("/results/county/baltimore-city/offices/").text
    assert '<h2 id="county">City</h2>' in html and '<a href="#county">City</a>' in html
    # the city elects its offices in presidential years, so the ticket caption does not deny it
    ticket = html[html.index('id="ticket"') : html.index('id="winners"')]
    assert "2024, President" in ticket and "Presidential years have no county offices" not in ticket
    allegany = history_client.get("/results/county/allegany/offices/").text
    assert '<h2 id="county">County</h2>' in allegany


def test_possessive_filter_follows_ap_style(history_client, data):
    from skipjack.web.app import possessive

    assert possessive("Prince George's") == "Prince George's"
    assert possessive("Allegany") == "Allegany's"
    add(data, "GG22", "Prince George's", "all", "Governor / Lt. Governor", "",
        [("Dan Cox", "REP", False, {"early": 30}), ("Wes Moore", "DEM", True, {"early": 70})])  # fmt: skip
    html = history_client.get("/results/county/prince-georges/").text.replace("&#39;", "'")
    assert "George's's" not in html and "Prince George's margin for president" in html


def test_every_trend_class_the_templates_emit_is_styled():
    from pathlib import Path

    root = Path(results.__file__).parent
    css = (root / "static" / "style.css").read_text()
    html = (root / "templates" / "_results_trends.html").read_text()
    classes = set(re.findall(r"trend-[a-z-]+[a-z]", html)) - {"trend-hatch"}  # the pattern's id
    assert classes >= {"trend-legend", "trend-table", "trend-hero", "trend-cell-unofficial"}
    missing = sorted(c for c in classes if f".{c}" not in css)
    assert missing == []


# --- results by precinct --------------------------------------------------------------------


def add_precinct(conn, election, county, party_file, office, district, precinct, name, party, total):  # fmt: skip
    """A results_precinct row, its district as the loader stores it (normalized: "01" is "1")."""
    code = {"Allegany": "01", "Garrett": "11"}[county]
    conn.execute(
        """INSERT INTO results_precinct (source_id, election, county, party_file, precinct,
           congressional, legislative, office, district, candidate, party, winner, write_in,
           total_votes, total_against)
           VALUES (?, ?, ?, ?, ?, '06', '01', ?, ?, ?, ?, 0, 0, ?, NULL)""",
        (f"sbe-results-{election}-precinct-{code}-{party_file}", election, county, party_file,
         precinct, office, district, name, party, total),
    )  # fmt: skip


def governor_precincts(db):
    for precinct, name, n in (("001-002", "Wes Moore", 41), ("001-001", "Wes Moore", 60),
                              ("001-001", "Eric Felber", 30)):  # fmt: skip
        add_precinct(db, "GP26", "Allegany", "dem", "Governor / Lt. Governor", "", precinct,
                     name, "DEM", n)  # fmt: skip


def picker_contests(html):
    """The contests the page hands its script, from the embedded JSON."""
    m = re.search(
        r'<script type="application/json" id="precinct-contests"[^>]*>(.*?)</script>', html, re.S
    )
    return json.loads(m.group(1))


def test_county_page_links_its_precinct_page_and_each_contest(client, db):
    governor_precincts(db)
    slug = results.contest_slug("Governor / Lt. Governor", "", "dem")
    html = client.get("/results/gp26/county/allegany/").text
    assert 'href="/results/gp26/county/allegany/precincts/"' in html
    assert f'href="/results/gp26/county/allegany/precincts/#{slug}"' in html
    # the Senate contest has no precinct rows here: no link under its card
    senate = _article(html, results.contest_slug("State Senator", "1", "dem"))
    assert "/precincts/" not in senate
    garrett = client.get("/results/gp26/county/garrett/").text  # no precinct rows there
    assert "/precincts/" not in garrett


def test_precinct_page_lists_contests_with_their_file_and_candidates(client, db):
    governor_precincts(db)
    slug = results.contest_slug("Governor / Lt. Governor", "", "dem")
    resp = client.get("/results/gp26/county/allegany/precincts/")
    assert resp.status_code == 200
    html = resp.text
    assert f'<option value="{slug}"' in html
    assert "/static/precincts.js" in html
    [contest] = picker_contests(html)
    assert contest["anchor"] == slug
    assert contest["file"] == "results/GP26/precinct/01-allegany-dem.csv.gz"
    assert (contest["office"], contest["district"]) == ("Governor / Lt. Governor", "")
    # the county page's order, each ballot line by name and party
    assert contest["candidates"][:2] == [
        {"name": "Wes Moore", "party": "DEM", "shown": "DEM"},
        {"name": "Eric Felber", "party": "DEM", "shown": "DEM"},
    ]
    assert contest["kind"] == "contest"
    assert contest["has_against"] is False
    assert "Election Day votes only" not in html  # GP26 counts every way of voting by precinct
    assert 'href="/downloads/results/GP26/precinct/01-allegany-dem.csv.gz"' in html
    assert 'data-downloads="/downloads/"' in html


def test_precinct_picker_leaves_out_contests_without_precinct_rows(db, data):
    governor_precincts(db)
    picker = results.precinct_picker(db, "GP26", "allegany")
    assert [c["office"] for c in picker["contests"]] == ["Governor / Lt. Governor"]
    assert picker["files"] == ["results/GP26/precinct/01-allegany-dem.csv.gz"]
    assert picker["election_night_only"] is False
    assert results.precinct_picker(db, "GP26", "garrett") is None
    assert results.precinct_picker(db, "GP26", "nowhere") is None


def test_precinct_picker_carries_the_districts_as_the_database_has_them(db, data):
    # the CSV prints "01"; the loader stores "1", as county_page does. The page's script
    # normalizes the CSV's district the same way before it filters (see precincts.js)
    add_precinct(db, "GP26", "Allegany", "dem", "State Senator", "1", "001-001", "Sen One",
                 "DEM", 5)  # fmt: skip
    picker = results.precinct_picker(db, "GP26", "allegany")
    [senate] = [c for c in picker["contests"] if c["office"] == "State Senator"]
    assert senate["district"] == "1"


def test_precinct_page_groups_a_primarys_contests_by_party_file(client, db):
    governor_precincts(db)
    add_precinct(db, "GP26", "Allegany", "rep", "Governor / Lt. Governor", "", "001-001",
                 "Dan Cox", "REP", 40)  # fmt: skip
    html = client.get("/results/gp26/county/allegany/precincts/").text
    assert '<optgroup label="Democratic">' in html and '<optgroup label="Republican">' in html
    assert html.index('label="Democratic"') < html.index('label="Republican"')
    assert "01-allegany-rep.csv.gz" in html


def test_a_generals_precinct_page_has_no_empty_optgroup(client, db):
    add_precinct(db, "PG24", "Allegany", "all", "President - Vice Pres", "", "001-001", "Trump",
                 "REP", 70)  # fmt: skip
    html = client.get("/results/pg24/county/allegany/precincts/").text
    assert "<optgroup" not in html
    assert '<option value="president-vice-pres' in html


@pytest.mark.parametrize(
    "url",
    [
        "/results/gp26/county/nowhere/precincts/",
        "/results/gp26/county/garrett/precincts/",  # a county without precinct rows
        "/results/zz99/county/allegany/precincts/",
    ],
)
def test_unknown_precinct_pages_are_404(client, db, url):
    governor_precincts(db)
    assert client.get(url).status_code == 404


def test_2018_precinct_pages_say_election_day_votes_only(client, db):
    add(db, "GG18", "Allegany", "all", "Governor / Lt. Governor", "",
        [("Larry Hogan", "REP", True, {"election_night": 50})])  # fmt: skip
    add_precinct(db, "GG18", "Allegany", "all", "Governor / Lt. Governor", "", "001-001",
                 "Larry Hogan", "REP", 50)  # fmt: skip
    html = client.get("/results/gg18/county/allegany/precincts/").text
    assert "Election Day votes only" in html


def test_precinct_pages_use_the_base_path(data):
    governor_precincts(data)
    app = create_app()
    configure_templates(app.state.templates, base="/skipjack", static_site=True)
    html = TestClient(app).get("/results/gp26/county/allegany/precincts/").text
    assert 'href="/skipjack/results/' in html and 'href="/results/' not in html
    assert 'src="/skipjack/static/precincts.js"' in html
    assert 'data-downloads="/skipjack/downloads/"' in html
    assert 'href="/skipjack/downloads/results/GP26/precinct/01-allegany-dem.csv.gz"' in html


def test_results_urls_include_one_precinct_page_per_county(db, data):
    from skipjack.web.static_site import results_urls

    governor_precincts(db)
    urls = results_urls(db)
    assert "/results/gp26/county/allegany/precincts/" in urls
    assert "/results/gp26/county/garrett/precincts/" not in urls
    under = [u for u in urls if u.startswith("/results/gp26/county/allegany/")]
    assert under == ["/results/gp26/county/allegany/", "/results/gp26/county/allegany/precincts/"]


def test_county_page_without_the_precinct_tables_has_no_precinct_links(client, db):
    db.execute("DROP TABLE results_precinct_votes")
    db.execute("DROP TABLE results_precinct")  # a database built before the precinct tables
    page = results.county_page(db, "GP26", "allegany")
    assert page["by_precinct"] is False
    resp = client.get("/results/gp26/county/allegany/")
    assert resp.status_code == 200 and "/precincts/" not in resp.text
    assert client.get("/results/gp26/county/allegany/precincts/").status_code == 404


def test_county_page_raises_other_database_errors(db, data, monkeypatch):
    real = db.execute

    class Wrapped:
        row_factory = db.row_factory

        def execute(self, sql, *args):
            if "results_precinct" in sql:
                raise sqlite3.OperationalError("database is locked")
            return real(sql, *args)

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        results.county_page(Wrapped(), "GP26", "allegany")


def test_an_unpublished_elections_precinct_page_is_404(client, db, monkeypatch):
    from skipjack.pipeline.results import RESULTS_ELECTIONS
    from skipjack.web.static_site import results_urls

    governor_precincts(db)
    monkeypatch.setattr(RESULTS_ELECTIONS["GP26"], "published", False)
    assert client.get("/results/gp26/county/allegany/precincts/").status_code == 404
    assert "/precincts/" not in client.get("/results/gp26/county/allegany/").text
    assert not [u for u in results_urls(db) if u.endswith("/precincts/")]


def test_an_unofficial_elections_precinct_page_is_404(client, db, monkeypatch):
    from skipjack.pipeline.results import RESULTS_ELECTIONS
    from skipjack.web.results_unofficial import is_unofficial, site_elections

    monkeypatch.setattr(RESULTS_ELECTIONS["GG26"], "published", False)
    assert is_unofficial("GG26")
    add(db, "GG26", "Allegany", "all", "Governor / Lt. Governor", "",
        [("Wes Moore", "DEM", True, {"early": 60})])  # fmt: skip
    add_precinct(db, "GG26", "Allegany", "all", "Governor / Lt. Governor", "", "001-001",
                 "Wes Moore", "DEM", 60)  # fmt: skip
    assert "GG26" in [e["code"] for e in site_elections(db)]  # the slug is known
    assert client.get("/results/gg26/county/allegany/precincts/").status_code == 404


# --- ballot questions -----------------------------------------------------------------------


def add_question(conn, election, county, geography, question, for_votes, against, precinct=None,
                 how_it_runs="State", third=None, vote_type="early"):  # fmt: skip
    """A results_questions row and its one vote type, as the loader stores them (the question
    number as the reader writes it: "1", not "01")."""
    code = {"Allegany": "01", "Garrett": "11"}[county]
    role = "question" if geography == "county" else "question-precinct"
    sid = f"sbe-results-{election}-{role}-{code}"
    conn.execute(
        "INSERT OR IGNORE INTO sources (source_id, source_url, source_name, fetch_date)"
        " VALUES (?, ?, 'sbe', '2026-10-15')",
        (sid, f"https://elections.maryland.gov/x/{sid}.csv"),
    )
    cur = conn.execute(
        """INSERT INTO results_questions (source_id, election, geography, county, precinct,
           congressional, legislative, question, how_it_runs, winner, total_votes, total_against,
           total_third)
           VALUES (?, ?, ?, ?, ?, '06', '01', ?, ?, 1, ?, ?, ?)""",
        (sid, election, geography, county, precinct, question, how_it_runs, for_votes, against,
         third),
    )  # fmt: skip
    conn.execute(
        "INSERT INTO results_question_votes VALUES (?, ?, ?, ?, ?)",
        (cur.lastrowid, vote_type, for_votes, against, third),
    )


def test_certified_county_page_lists_its_questions_with_a_precinct_link(client, db):
    # the data fixture already has PG24 rows in Allegany, so its county page exists
    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    add_question(db, "PG24", "Allegany", "precinct", "1", 70, 30, precinct="001-001")
    html = client.get("/results/pg24/county/allegany/").text
    card = _article(html, "question-1")
    assert "Question 1" in card and "70.0%" in card and "30.0%" in card
    assert 'href="/results/pg24/county/allegany/precincts/#question-1"' in card
    assert "Third choice" not in card  # no third choice: no third column
    assert 'href="#questions"' in html  # in the section links
    page = client.get("/results/pg24/county/allegany/precincts/")
    assert page.status_code == 200
    question = next(c for c in picker_contests(page.text) if c["kind"] == "question")
    assert question == {
        "kind": "question", "anchor": "question-1", "title": "Question 1",
        "question": "1", "how_it_runs": "State", "has_third": False,
        "file": "results/PG24/questions/precinct/01-allegany.csv.gz",
    }  # fmt: skip
    assert '<optgroup label="Ballot questions">' in page.text
    assert 'href="/downloads/results/PG24/questions/precinct/01-allegany.csv.gz"' in page.text


def test_a_county_page_question_without_precinct_rows_has_no_precinct_link(client, db):
    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    html = client.get("/results/pg24/county/allegany/").text
    assert "Question 1" in _article(html, "question-1")
    assert "/precincts/" not in html
    assert client.get("/results/pg24/county/allegany/precincts/").status_code == 404


def test_county_question_data_by_vote_type_and_local_questions_after(db, data):
    add_question(db, "PG24", "Allegany", "county", "A", 5, 15, how_it_runs="County")
    add_question(db, "PG24", "Allegany", "county", "B", 2, 2, how_it_runs="Ed")
    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    page = results.county_page(db, "PG24", "allegany")
    assert [(q["question"], q["kind"]) for q in page["questions"]] == [
        ("1", None), ("A", "county question"), ("B", "election district question"),
    ]  # fmt: skip
    q = page["questions"][0]
    assert [(c["label"], c["total"], c["votes"]["early"], c["votes"]["election_night"]) for c in q["choices"]] == [  # fmt: skip
        ("For", 70, 70, None), ("Against", 30, 30, None),  # no election-night row here
    ]  # fmt: skip
    assert q["choices"][0]["share"] == 70.0
    assert "sbe-results-PG24-question-01" in page["source_ids"]


def test_county_page_tags_local_questions_by_how_they_run(client, db):
    add_question(db, "PG24", "Allegany", "county", "A", 5, 15, how_it_runs="County")
    add_question(db, "PG24", "Allegany", "county", "B", 2, 2, how_it_runs="Ed")
    html = client.get("/results/pg24/county/allegany/").text
    assert '<span class="tag">county question</span>' in _article(html, "question-a")
    assert '<span class="tag">election district question</span>' in _article(html, "question-b")
    add_question(db, "PG24", "Allegany", "county", "C", 1, 1, how_it_runs="Town")
    html = client.get("/results/pg24/county/allegany/").text
    assert '<span class="tag">local question (Town)</span>' in _article(html, "question-c")


def test_a_third_choice_gets_its_own_column(client, db):
    add(db, "PG16", "Allegany", "all", "Sheriff", "", [("Sal Sheriff", "REP", True, {"early": 4})])
    add_question(db, "PG16", "Allegany", "county", "A", 20, 50, how_it_runs="County", third=30)
    add_question(db, "PG16", "Allegany", "county", "1", 7, 3)
    page = results.county_page(db, "PG16", "allegany")
    a = next(q for q in page["questions"] if q["question"] == "A")
    assert [(c["label"], c["total"], c["share"]) for c in a["choices"]] == [
        ("For", 20, 20.0), ("Against", 50, 50.0), ("Third choice", 30, 30.0),
    ]  # fmt: skip
    one = next(q for q in page["questions"] if q["question"] == "1")
    assert [c["label"] for c in one["choices"]] == ["For", "Against"]
    html = client.get("/results/pg16/county/allegany/").text
    assert "Third choice" in _article(html, "question-a")
    assert "Third choice" not in _article(html, "question-1")


def test_question_anchors_are_safe_for_garretts_numbers(client, db):
    add_question(db, "PG24", "Garrett", "county", "A 002 000", 9, 7, how_it_runs="County")
    add_question(db, "PG24", "Garrett", "precinct", "A 002 000", 9, 7, how_it_runs="County",
                 precinct="002-000")  # fmt: skip
    page = results.county_page(db, "PG24", "garrett")
    assert page["questions"][0]["anchor"] == "question-a-002-000"
    html = client.get("/results/pg24/county/garrett/").text
    assert 'id="question-a-002-000"' in html and "Question A 002 000" in html
    picker = results.precinct_picker(db, "PG24", "garrett")
    assert [c["anchor"] for c in picker["contests"]] == ["question-a-002-000"]
    assert picker["contests"][0]["question"] == "A 002 000"


def test_a_county_with_only_question_precincts_gets_a_precinct_page(client, db):
    from skipjack.web.static_site import results_urls

    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    add_question(db, "PG24", "Allegany", "precinct", "1", 70, 30, precinct="001-001")
    assert "/results/pg24/county/allegany/precincts/" in results_urls(db)
    picker = results.precinct_picker(db, "PG24", "allegany")
    assert [c["kind"] for c in picker["contests"]] == ["question"]
    assert picker["files"] == ["results/PG24/questions/precinct/01-allegany.csv.gz"]
    html = client.get("/results/pg24/county/allegany/").text
    assert 'href="/results/pg24/county/allegany/precincts/"' in html
    page = client.get("/results/pg24/county/allegany/precincts/").text
    assert (
        "each ballot question&#39;s votes" in page
        and '<label for="precinct-contest">Question<' in page
    )


def test_question_precincts_follow_the_candidates_on_the_picker(client, db):
    add_precinct(db, "PG24", "Allegany", "all", "President - Vice Pres", "", "001-001", "Trump",
                 "REP", 70)  # fmt: skip
    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    add_question(db, "PG24", "Allegany", "precinct", "1", 70, 30, precinct="001-001")
    picker = results.precinct_picker(db, "PG24", "allegany")
    assert [g["label"] for g in picker["groups"]] == ["", "Ballot questions"]
    assert [c["kind"] for c in picker["contests"]] == ["contest", "question"]
    html = client.get("/results/pg24/county/allegany/precincts/").text
    # the general's contests have no optgroup of their own; the questions do
    assert html.count("<optgroup") == 1
    assert "each contest&#39;s and ballot question&#39;s votes" in html
    assert '<label for="precinct-contest">Contest or question<' in html


def test_a_third_choice_question_says_so_to_the_picker(db, data):
    add(db, "PG16", "Allegany", "all", "Sheriff", "", [("Sal Sheriff", "REP", True, {"early": 4})])
    add_question(db, "PG16", "Allegany", "county", "A", 20, 50, how_it_runs="County", third=30)
    add_question(db, "PG16", "Allegany", "precinct", "A", 20, 50, how_it_runs="County",
                 third=30, precinct="001-001", vote_type="election_night")  # fmt: skip
    picker = results.precinct_picker(db, "PG16", "allegany")
    [q] = picker["contests"]
    assert q["has_third"] is True and q["how_it_runs"] == "County"
    assert picker["election_night_only"] is True


def test_question_precinct_pages_only_for_published_elections(client, db, monkeypatch):
    from skipjack.pipeline.results import RESULTS_ELECTIONS
    from skipjack.web.static_site import results_urls

    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    add_question(db, "PG24", "Allegany", "precinct", "1", 70, 30, precinct="001-001")
    monkeypatch.setattr(RESULTS_ELECTIONS["PG24"], "published", False)
    assert "/precincts/" not in client.get("/results/pg24/county/allegany/").text
    assert not [u for u in results_urls(db) if u.endswith("/precincts/")]


def test_county_page_without_the_question_tables(client, db):
    db.execute("DROP TABLE results_question_votes")
    db.execute("DROP TABLE results_questions")  # a database built before the question tables
    assert results.county_page(db, "PG24", "allegany")["questions"] == []
    assert client.get("/results/pg24/county/allegany/").status_code == 200


def test_one_question_number_run_two_ways_gets_two_anchors_and_two_picker_entries(client, db):
    # a county's own "1" beside the statewide "1": the statewide question comes first and keeps
    # question-1; the county's is question-1-2, on the county page and in the picker alike
    add_question(db, "PG24", "Allegany", "county", "1", 5, 15, how_it_runs="County")
    add_question(db, "PG24", "Allegany", "county", "1", 70, 30)
    add_question(db, "PG24", "Allegany", "precinct", "1", 5, 15, how_it_runs="County",
                 precinct="001-001")  # fmt: skip
    add_question(db, "PG24", "Allegany", "precinct", "1", 70, 30, precinct="001-001")
    page = results.county_page(db, "PG24", "allegany")
    assert [(q["anchor"], q["how_it_runs"]) for q in page["questions"]] == [
        ("question-1", "State"), ("question-1-2", "County"),
    ]  # fmt: skip
    html = client.get("/results/pg24/county/allegany/").text
    assert "70.0%" in _article(html, "question-1")
    county = _article(html, "question-1-2")
    assert "25.0%" in county and "county question" in county
    assert 'href="/results/pg24/county/allegany/precincts/#question-1-2"' in county
    picker = picker_contests(client.get("/results/pg24/county/allegany/precincts/").text)
    assert [(c["anchor"], c["question"], c["how_it_runs"]) for c in picker] == [
        ("question-1", "1", "State"), ("question-1-2", "1", "County"),
    ]  # fmt: skip


@pytest.mark.skipif(not _real_results(), reason="skipjack.db has no results rows")
def test_real_gg26_county_page_titles_its_questions():
    response = TestClient(create_app()).get("/results/gg26/county/howard/")
    assert response.status_code == 200
    text = response.text
    assert "Question 1: Constitutional Amendment" in text
    assert "Arbitration Reform for State Employees Act of 2026" in text
    assert "Question A: Charter Amendment" in text
    assert "Gender Neutrality" in text
    assert "gen_qtext_2026_C_1.html" in text


def test_a_nonpartisan_candidate_shows_no_party_code(client):
    """The board's "NON" is not a party: Bea Board's row and name carry no code."""
    for url in ("/results/gp26/county/garrett/", "/results/gp26/", "/results/county/garrett/"):
        html = client.get(url).text
        assert "(NON)" not in html and "<td>NON</td>" not in html, url
    assert "Bea Board" in client.get("/results/gp26/county/garrett/").text


def test_shown_party_drops_the_nonpartisan_and_judicial_codes():
    codes = ("DEM", "GRN", "NON", "JUD", None)
    assert [results.shown_party(c) for c in codes] == ["DEM", "GRN", "", "", ""]


def test_a_nonpartisan_contest_title_has_no_party_label(client):
    assert (
        results.contest_title("Board of Education", "1", "non") == "Board of Education, District 1"
    )
    assert results.contest_title("Sheriff", "", "dem") == "Sheriff (Democratic)"
    html = client.get("/results/gp26/county/garrett/").text
    assert "Board of Education, District 1" in html and "(Nonpartisan)" not in html
    card = html[html.index("Board of Education, District 1") :]
    card = card[: card.index("</table>")]
    assert ">Party<" not in card  # no party column when no candidate has one
    assert ">Party<" in html  # the partisan contests keep theirs
