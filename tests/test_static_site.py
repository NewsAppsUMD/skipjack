"""Tests for the static site generator, against the built skipjack.db."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from skipjack.pipeline.results import RESULTS_ELECTIONS
from skipjack.web import static_site
from skipjack.web.bulk import BULK_FILES
from skipjack.web.db import DB_PATH
from skipjack.web.downloads import DOWNLOAD_SUFFIXES, download_files
from skipjack.web.paths import DATA_DIR, STATIC_DIR
from skipjack.web.static_site import SiteBuildError, build_site, check_links, page_urls
from skipjack.web.urls import normalize_base_path, resolve_slug, slugify


def _built() -> bool:
    if not DB_PATH.exists():
        return False
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute("SELECT COUNT(*) FROM voter_registration").fetchone()[0] > 0
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


needs_db = pytest.mark.skipif(not _built(), reason="skipjack.db not built")


# --- helpers (no database needed) ----------------------------------------------------


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Prince George's", "prince-georges"),
        ("St. Mary's", "st-marys"),
        ("Queen Anne's", "queen-annes"),
        ("Baltimore City", "baltimore-city"),
        ("Baltimore County", "baltimore-county"),
        ("Queen Anne’s", "queen-annes"),
    ],
)
def test_slugify(name, slug):
    assert slugify(name) == slug


def test_resolve_slug():
    names = ["Baltimore City", "Baltimore County", "St. Mary's"]
    assert resolve_slug("st-marys", names) == "St. Mary's"
    assert resolve_slug("atlantis", names) is None


@pytest.mark.parametrize(
    ("given", "expected"),
    [(None, ""), ("", ""), ("/", ""), ("skipjack", "/skipjack"), ("/skipjack/", "/skipjack"),
     (" /a/b/ ", "/a/b")],
)  # fmt: skip
def test_normalize_base_path(given, expected):
    assert normalize_base_path(given) == expected


def test_check_links_finds_missing_files_and_missing_prefix(tmp_path):
    (tmp_path / "voters").mkdir()
    (tmp_path / "voters" / "index.html").write_text("ok")
    (tmp_path / "index.html").write_text(
        '<a href="/site/voters/">ok</a> <a href="/site/nowhere/">bad</a> '
        '<a href="/voters/">unprefixed</a> <a href="https://example.com/">external</a> '
        '<a href="#top">anchor</a> <a href="relative.html">relative</a> '
        '<script>import x from "/site/static/missing.js"</script>'
    )
    problems = check_links(tmp_path, "/site")
    assert len(problems) == 4
    joined = "\n".join(problems)
    assert "/site/nowhere/" in joined and "missing the base path" in joined
    assert "relative" in joined and "missing.js" in joined


def test_prepare_output_refuses_a_folder_that_is_not_a_built_site(tmp_path):
    (tmp_path / "precious.txt").write_text("keep me")
    with pytest.raises(SiteBuildError, match="not empty"):
        static_site.prepare_output(tmp_path)
    assert (tmp_path / "precious.txt").exists()
    with pytest.raises(SiteBuildError, match="Refusing"):
        static_site.prepare_output(static_site.PROJECT_ROOT)


def test_downloads_are_only_aggregates():
    files = download_files(DATA_DIR)
    # gzipped CSVs (the precinct files) under results/ only
    assert all(
        f.suffix in DOWNLOAD_SUFFIXES or (f.name.endswith(".csv.gz") and f.parts[0] == "results")
        for f in files
    )
    assert all(
        f.parts[0]
        in {
            "voter_registration",
            "voter_file",
            "turnout",
            "results",
            "results_unofficial",
            "turnout_model",
            "cvr",
            "reports",
        }
        for f in files
    )


def test_the_tile_markup_is_styled():
    """The .tiles headline markup is shared by the turnout pages and the voter-file
    county pages; once it shipped with no CSS at all, so the tiles collapsed into
    unstyled stacked text on the published site."""
    css = (STATIC_DIR / "style.css").read_text()
    for selector in (".tiles", ".tile .v", ".tile .l", ".tile .v.small"):
        assert selector in css


def test_download_files_drops_unofficial_tallies_of_certified_elections(tmp_path):
    """A previous election's downloads carry its figures of record; its unofficial
    early-voting tallies are neither linked nor downloadable. Its same-day counts, which
    no certified report replaces, are."""
    (tmp_path / "turnout" / "GP26" / "early-voting" / "county").mkdir(parents=True)
    (tmp_path / "turnout" / "GP26" / "same-day" / "county").mkdir(parents=True)
    (tmp_path / "turnout" / "GP26" / "requests" / "county").mkdir(parents=True)
    (tmp_path / "turnout" / "GG26" / "sent-returned" / "county").mkdir(parents=True)
    (tmp_path / "voter_registration" / "monthly").mkdir(parents=True)
    for path, text in [
        ("turnout/GP26/early-voting/county/2026-06-23.csv", "x"),
        ("turnout/GP26/early-voting/county/2026-06-23_provenance.json", "{}"),
        ("turnout/GP26/same-day/county/2026-06-23.csv", "x"),
        ("turnout/GP26/requests/county/2026-06-19.csv", "x"),
        ("turnout/GG26/sent-returned/county/2026-10-09.csv", "x"),
        ("voter_registration/monthly/2026-08.csv", "x"),
        ("voter_registration/notes.txt", "not a download"),
    ]:
        (tmp_path / path).write_text(text)
    assert download_files(tmp_path) == [
        Path("turnout/GG26/sent-returned/county/2026-10-09.csv"),
        Path("turnout/GP26/requests/county/2026-06-19.csv"),
        Path("turnout/GP26/same-day/county/2026-06-23.csv"),
        Path("voter_registration/monthly/2026-08.csv"),
    ]


def test_download_files_offers_results_only_for_published_elections(tmp_path, monkeypatch):
    """An unpublished election's files (GG26's, before its certified results) are neither
    listed nor copied."""
    monkeypatch.setattr(RESULTS_ELECTIONS["GG26"], "published", False)
    for code in ("GP26", "GG26", "ZZ99"):
        (tmp_path / "results" / code / "county").mkdir(parents=True)
        (tmp_path / "results" / code / "county" / "01-allegany-dem.csv").write_text("x")
        (tmp_path / "results" / code / "county" / "01-allegany-dem_provenance.json").write_text(
            "{}"
        )
    assert download_files(tmp_path) == [
        Path("results/GP26/county/01-allegany-dem.csv"),
        Path("results/GP26/county/01-allegany-dem_provenance.json"),
    ]


@needs_db
def test_page_urls_include_every_results_page_per_election():
    from skipjack.web.db import get_db
    from skipjack.web import results_trends
    from skipjack.web.results import contest_slugs, county_slugs, elections

    urls = set(page_urls())
    assert "/results/" in urls
    with get_db() as conn:
        found = elections(conn)
        assert found
        for e in found:
            base = f"/results/{e['slug']}/"
            assert {base, base + "county/"} <= urls
            for c in county_slugs(conn, e["code"]):
                assert f"{base}county/{c}/" in urls
            for c in contest_slugs(conn, e["code"]):
                assert f"{base}{c}/" in urls
        assert "/results/county/" in urls
        assert "/results/methods/" in urls
        for slug in results_trends.county_slugs(conn):
            # a county's overview and the pages under it
            for part in ("", "offices/", "voting/", "primaries/"):
                assert f"/results/county/{slug}/{part}" in urls


@needs_db
def test_page_urls_include_the_ballots_pages():
    assert set(static_site.ballots_urls()) <= set(page_urls())


@needs_db
def test_page_urls_include_the_reports_pages():
    from skipjack.web.db import get_db
    from skipjack.web.reports import available

    with get_db() as conn:
        if not available(conn):
            pytest.skip("skipjack.db has no reports tables")
    assert {"/reports/", "/reports/precincts/", "/reports/wait-times/"} <= set(page_urls())


def test_page_urls_have_no_results_pages_when_the_tables_are_empty(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from skipjack.models import SCHEMA_SQL

    @contextmanager
    def fake_db():
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO voter_registration (report_date, county, party, party_name, active_voters)"
            " VALUES ('2026-01-01', 'Allegany', 'DEM', 'Democratic', 1)"
        )
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(static_site, "get_db", fake_db)
    assert not [u for u in page_urls() if u.startswith("/results")]

    @contextmanager
    def bare_db():  # a database from before the results tables existed
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            "CREATE TABLE voter_registration (report_date, county, party, active_voters);"
            "INSERT INTO voter_registration VALUES ('2026-01-01', 'Allegany', 'DEM', 1);"
            "CREATE TABLE voter_file_snapshots (snapshot_date, meta_json);"
            "CREATE TABLE turnout_counts (election);"
        )
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(static_site, "get_db", bare_db)
    assert not [u for u in page_urls() if u.startswith("/results")]


# --- full build ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def root_site(tmp_path_factory):
    out = tmp_path_factory.mktemp("site-root")
    return out, build_site(out)


@pytest.fixture(scope="module")
def project_site(tmp_path_factory):
    out = tmp_path_factory.mktemp("site-project") / "skipjack"
    return out, build_site(out, base_path="/skipjack", include_db=True)


@needs_db
def test_every_page_in_the_plan_is_written(root_site):
    out, report = root_site
    urls = list(dict.fromkeys(page_urls()))
    assert report.pages == len(urls) > 250
    for url in urls:
        rel = url.strip("/")
        assert (out / rel / "index.html").is_file(), url
    assert (out / "voters" / "month" / "2019-06" / "index.html").is_file()
    assert (out / "voters" / "county" / "prince-georges" / "index.html").is_file()
    assert (out / "voters" / "file" / "districts" / "legislative" / "index.html").is_file()


@needs_db
def test_the_turnout_pages_and_downloads_are_published(root_site, project_site):
    """The published artifacts cover the committed snapshots — read from the db's own
    latest day, since the in-flight files move daily (a pinned day went red on the
    next snapshot)."""
    from skipjack.web.db import get_db
    from skipjack.web.turnout import headline as turnout_headline

    with get_db() as conn:
        headline = turnout_headline(conn, "GG26")
    as_of = headline["requests"]["as_of"]
    csv_stem = f"turnout/GG26/requests/county/{as_of}"
    for out, _ in (root_site, project_site):
        assert (out / "turnout" / "index.html").is_file()
        assert (out / "turnout" / "gg26" / "index.html").is_file()
        assert (out / "static" / "turnout.js").is_file()
        assert (out / "downloads" / f"{csv_stem}.csv").is_file()
        assert (out / "downloads" / f"{csv_stem}_provenance.json").is_file()
    html = (project_site[0] / "turnout" / "gg26" / "index.html").read_text()
    assert f"{headline['requests']['requests_total']:,}" in html  # requests statewide
    assert 'src="/skipjack/static/turnout.js"' in html
    assert f'href="/skipjack/downloads/{csv_stem}.csv"' in html


@needs_db
def test_the_turnout_forecast_and_its_files_are_published(root_site, project_site):
    for out, _ in (root_site, project_site):
        assert (out / "turnout" / "forecast" / "index.html").is_file()
        assert (out / "turnout" / "forecast" / "report" / "index.html").is_file()
        assert (out / "downloads" / "turnout_model" / "gg26" / "forecast_county.csv").is_file()
        # the draw files are .csv.gz and are left out of the static site
        assert not list((out / "downloads" / "turnout_model").rglob("*.gz"))
    html = (project_site[0] / "turnout" / "forecast" / "index.html").read_text()
    assert 'href="/skipjack/downloads/turnout_model/gg26/forecast_county.csv"' in html
    assert 'href="/skipjack/turnout/forecast/"' in html  # the nav dropdown


@needs_db
def test_the_results_pages_and_downloads_are_published(root_site, project_site):
    from skipjack.web.db import get_db
    from skipjack.web.results import contest_slugs, county_slugs

    with get_db() as conn:
        contest = contest_slugs(conn, "GP26")[0]
        county = county_slugs(conn, "GP26")[0]
    for out in (root_site[0], project_site[0]):
        for rel in (
            "results",
            "results/gp26",
            "results/gp26/county",
            f"results/gp26/county/{county}",
            f"results/gp26/{contest}",
        ):
            assert (out / rel / "index.html").is_file(), rel
        assert (out / "downloads/results/GP26/county/01-allegany-dem.csv").is_file()
        assert (out / "downloads/results/GP26/county/01-allegany-dem_provenance.json").is_file()
        statewide = (out / "downloads/statewide/GP26-governor-dem.csv").read_text()
        assert statewide.startswith("jurisdiction,") and ",others,total\n" in statewide
    html = (project_site[0] / "data" / "index.html").read_text()
    assert 'href="/skipjack/downloads/results/GP26/county/01-allegany-dem.csv"' in html
    assert 'href="/skipjack/downloads/statewide/GP26-governor-dem.csv"' in html
    about = (project_site[0] / "about" / "index.html").read_text()
    assert "elections/2026/election_data/index.html" in about
    assert "elections/archive/2024/election_data/index.html" in about
    assert "sbe-results-" not in about


@needs_db
def test_the_turnout_geography_pages_are_published_per_grain():
    """Each election's geography subpage is planned only where that grain has figures:
    GP26 gets its county page only, GG26 congressional and legislative pages too (its
    by-party sheet is read from its prints; the workbooks were unposted through 2026-12-07), and the 2024 election's certified CD sheet
    gets a congressional page."""
    urls = page_urls()
    assert "/turnout/gg26/county/" in urls
    assert "/turnout/gg26/congressional/" in urls
    assert "/turnout/gp26/county/" in urls
    assert "/turnout/gp26/congressional/" not in urls
    assert "/turnout/pg24/county/" in urls
    assert "/turnout/pg24/congressional/" in urls
    # the official turnout sheets' legislative grain: GG26's print, the earlier workbooks
    assert "/turnout/gg26/legislative/" in urls
    assert "/turnout/pg24/legislative/" in urls
    assert "/turnout/gp26/legislative/" not in urls


@needs_db
def test_trend_pages_scripts_and_combined_downloads_are_published(root_site, project_site):
    for out, _ in (root_site, project_site):
        for page in ("voters/methods", "voters/removals", "voters/party-switching", "errata"):
            assert (out / page / "index.html").is_file(), page
        for script in ("breakdown.js", "switching.js", "home.js", "charthelpers.js", "charts.css"):
            assert (out / "static" / script).is_file(), script
        for name in BULK_FILES:
            assert (out / "downloads" / "combined" / name).stat().st_size > 100_000, name
    # Module scripts and downloads carry the base path, like every other internal link.
    html = (project_site[0] / "voters" / "methods" / "index.html").read_text()
    assert 'src="/skipjack/static/breakdown.js"' in html
    assert 'href="/skipjack/downloads/combined/registration_summary_all.csv"' in html


@needs_db
def test_the_catalog_and_county_documents_are_published(root_site):
    downloads = root_site[0] / "downloads"
    catalog = json.loads((downloads / "index.json").read_text())
    assert catalog["version"] == 1
    # every path the catalog names exists in the build
    for table in catalog["registration"]["tables"].values():
        assert (downloads / table).is_file()
    for month in catalog["registration"]["months"]:
        path = downloads / "voter_registration" / "monthly" / f"{month}.csv"
        assert path.is_file(), path
    for election in catalog["results"].values():
        assert election["files"] and all((downloads / f).is_file() for f in election["files"])
    for code, election in catalog["turnout"].items():
        for family, geographies in election["families"].items():
            for geography, dates in geographies.items():
                for as_of in dates:
                    path = downloads / "turnout" / code / family / geography / f"{as_of}.csv"
                    assert path.is_file(), path
    for county in catalog["counties"]:
        path = downloads / catalog["county_history"].format(slug=county["slug"])
        doc = json.loads(path.read_text())
        assert doc["county"] == county["name"]


@needs_db
def test_the_snapshot_comparison_is_published_once_per_newest_pair(root_site, project_site):
    urls = list(dict.fromkeys(page_urls()))
    assert urls.count("/voters/file/compare/") == 1
    for out, _ in (root_site, project_site):
        html = (out / "voters" / "file" / "compare" / "index.html").read_text()
        assert "This compares totals, not people." in html
        assert (out / "static" / "compare.js").is_file()
    # The newest pair is the comparison page; each earlier consecutive pair has its own address.
    assert [u for u in urls if re.match(r"/voters/file/compare/\d{4}-", u)] == [
        "/voters/file/compare/2024-09-11/2025-02-13/"
    ]
    html = (project_site[0] / "voters" / "file" / "compare" / "index.html").read_text()
    assert 'src="/skipjack/static/compare.js"' in html
    assert 'href="/skipjack/voters/file/county/kent/"' in html


@needs_db
def test_the_young_voters_page_is_published_with_its_script(root_site, project_site):
    assert "/voters/young/" in page_urls()
    for out, _ in (root_site, project_site):
        assert (out / "voters" / "young" / "index.html").is_file()
        assert (out / "static" / "young.js").is_file()
        assert (out / "downloads" / "voter_file" / "2026-08-12" / "new_registrants.json").is_file()
    html = (project_site[0] / "voters" / "young" / "index.html").read_text()
    assert 'src="/skipjack/static/young.js"' in html
    assert 'href="/skipjack/voters/file/county/calvert/"' in html
    assert 'href="/voters/young/">Young voters' in (root_site[0] / "index.html").read_text()


@needs_db
def test_county_maps_ship_their_script_and_styles_under_the_base_path(root_site, project_site):
    for out, _ in (root_site, project_site):
        assert (out / "static" / "maps.js").is_file()
        assert (out / "static" / "maps.css").is_file()
    home = (project_site[0] / "index.html").read_text()
    assert 'src="/skipjack/static/maps.js"' in home
    assert 'href="/skipjack/static/maps.css"' in home
    # the lead's map links each county: to its trends in the registration lead, to the
    # election's county table while an election is under way, to the contest's county row
    # once its unofficial count is the lead
    assert (
        'href="/skipjack/voters/county/montgomery/"' in home
        or 'href="/skipjack/turnout/gg26/county/#county-montgomery"' in home
        or 'href="/skipjack/results/gg26/governor-lt-governor-all/#county-montgomery"' in home
    )
    assert '<use href="#md-031"' in home


@needs_db
def test_build_has_no_broken_links(root_site, project_site):
    assert root_site[1].problems == []
    assert project_site[1].problems == []


@needs_db
def test_support_files_for_github_pages(root_site):
    out, _ = root_site
    assert (out / ".nojekyll").is_file()
    assert "Page not found" in (out / "404.html").read_text()
    assert (out / "static" / "linechart.js").is_file()
    assert (out / "static" / "sortable.js").is_file()
    assert (out / "downloads" / "voter_registration" / "monthly" / "2026-08.csv").is_file()


@needs_db
def test_base_path_prefixes_every_internal_link(project_site):
    out, report = project_site
    assert report.base_path == "/skipjack"
    html = (out / "voters" / "file" / "index.html").read_text()
    assert 'href="/skipjack/static/style.css"' in html
    assert 'from "/skipjack/static/linechart.js"' in html
    assert 'href="/skipjack/voters/file/county/kent/"' in html
    assert 'value="/skipjack/voters/file/county/kent/"' in html
    unprefixed = re.findall(r'(?:href|src)="(/(?!skipjack/)[^"]*)"', html)
    assert unprefixed == []


@needs_db
def test_database_is_only_included_when_asked(root_site, project_site):
    assert not (root_site[0] / "downloads" / "skipjack.db").exists()
    assert (project_site[0] / "downloads" / "skipjack.db").is_file()
    assert "skipjack.db" in (project_site[0] / "data" / "index.html").read_text()
    assert "skipjack.db" not in (root_site[0] / "data" / "index.html").read_text()


@needs_db
def test_no_raw_or_personal_files_are_published(root_site):
    out, _ = root_site
    suffixes = {p.suffix for p in out.rglob("*") if p.is_file()}
    # '' is .nojekyll; .webp is the logo in static/img and the brand icons derived for it (.ico, .png).
    # .gz is a results precinct file (.csv.gz), and only there. .woff2 is PT Sans, in static/fonts.
    assert suffixes <= {
        ".html", ".js", ".css", ".csv", ".json", ".webp", ".ico", ".png", ".gz", ".woff2", "",
    }  # fmt: skip
    gzipped = [p.relative_to(out) for p in out.rglob("*.gz")]
    assert all(
        p.name.endswith(".csv.gz") and p.parts[:2] == ("downloads", "results") for p in gzipped
    )
    # Every published JSON: the voter-file summaries, the catalog and the county documents.
    published = "".join(p.read_text() for p in (out / "downloads").rglob("*.json"))
    for forbidden in ("VTR_ID", "LastName", "FirstName", "BirthDate"):
        assert forbidden not in published
    assert not list(out.rglob("*.pdf")) and not list(out.rglob("*.txt"))


@needs_db
def test_pages_keep_their_content_and_the_turnout_notice(root_site):
    out, _ = root_site
    html = (out / "voters" / "file" / "index.html").read_text()
    assert "These are not official turnout figures" in html
    assert "Participation among current voters" in html
    month = (out / "voters" / "month" / "2026-08" / "index.html").read_text()
    assert "as of 2026-08" in month and "data-sortable" in month
    data = json.loads(
        re.search(
            r'<script id="county-data" type="application/json">(.*?)</script>',
            (out / "voters" / "county" / "index.html").read_text(),
            re.S,
        ).group(1)
    )
    assert data["totals"][data["dates"].index("2026-08")] == 4_322_671


@needs_db
def test_rebuilding_replaces_the_previous_build_and_restores_the_live_app(tmp_path, monkeypatch):
    from skipjack.web.app import app

    # the home page alone: what is checked here does not depend on how many pages are built,
    # and two builds of every page took most of the suite's time
    monkeypatch.setattr(static_site, "page_urls", lambda: ["/"])
    out = tmp_path / "site"
    build_site(out, base_path="/x")
    (out / "stale.html").write_text("old")
    build_site(out)
    assert not (out / "stale.html").exists()
    # The shared app is left exactly as the live server expects it.
    assert app.state.templates.env.globals["base"] == ""
    assert app.state.templates.env.globals["static_site"] is False
