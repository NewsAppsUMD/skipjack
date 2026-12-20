"""Pre-render the whole site into plain files for static hosting such as GitHub Pages.

The live app and the static site share the same routes and templates. This module walks
the list of pages the database implies, asks the app for each one, and writes the HTML to
``<out>/<path>/index.html``. It then copies the static assets and the downloadable data,
and checks that every internal link in the result points at a file that exists.

Nothing here reads the raw archives or the raw voter file. The site is built only from
``skipjack.db`` and the aggregated files under ``data/``.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from fastapi.testclient import TestClient

from skipjack.web import cvr
from skipjack.web.app import app, configure_templates
from skipjack.web.bulk import BULK_FILES, bulk_csv
from skipjack.web.catalog import build_catalog
from skipjack.web.compare import snapshot_pairs
from skipjack.web.county_history import county_document
from skipjack.web.forecast import available as forecast_available
from skipjack.web.forecast import report_available
from skipjack.web.reports import DATA_PAGES, has_data
from skipjack.web.reports import available as reports_available
from skipjack.web.db import get_db
from skipjack.web.downloads import SQLITE_NAME, download_files, results_published
from skipjack.web.paths import DATA_DIR, PROJECT_ROOT, STATIC_DIR
from skipjack.web.results_trends import county_slugs
from skipjack.web import rejections, vote_methods
from skipjack.web.results_unofficial import contest_slugs_for, county_slugs_for, site_elections
from skipjack.web import results as qr
from skipjack.web import statewide_csv
from skipjack.web.turnout import elections as turnout_elections
from skipjack.web.turnout import publishable_geographies, same_day_statewide
from skipjack.web.race import snapshots_with_race
from skipjack.web.young import snapshots_with_young
from skipjack.web.urls import normalize_base_path, slugify

logger = logging.getLogger(__name__)

DISTRICT_TYPES = ("congressional", "legislative")
EXTERNAL_PREFIXES = ("#", "http://", "https://", "//", "mailto:", "javascript:", "data:")
LINK_RE = re.compile(r'(?:href|src|action)="([^"]*)"|from "(/[^"]*)"')


class SiteBuildError(RuntimeError):
    """The site could not be built."""


@dataclass
class SiteReport:
    out_dir: Path
    base_path: str
    pages: int = 0
    files: int = 0
    bytes: int = 0
    problems: list[str] = field(default_factory=list)


def _precinct_counties(conn: sqlite3.Connection, code: str) -> set[str]:
    """The counties with precinct rows, for a contest or a ballot question, in a certified,
    published election (none from a table an older database lacks)."""
    if not results_published(code):
        return set()  # the precinct page would point at files not offered
    found: set[str] = set()
    for sql in (
        "SELECT DISTINCT county FROM results_precinct WHERE election = ?",
        "SELECT DISTINCT county FROM results_questions "
        "WHERE election = ? AND geography = 'precinct'",
    ):
        try:
            found |= {slugify(r[0]) for r in conn.execute(sql, (code,))}
        except sqlite3.OperationalError as err:
            if "no such table" not in str(err):
                raise
            # a database built before the precinct or question tables
    return found


def results_urls(conn: sqlite3.Connection) -> list[str]:
    """The results pages: each election's hub, county index, county pages and their precinct
    pages (certified elections only), contest pages, and the county histories."""
    urls: list[str] = []
    for e in site_elections(conn):
        base = f"/results/{e['slug']}/"
        urls += [base, base + "county/"]
        with_precincts = set() if e.get("unofficial") else _precinct_counties(conn, e["code"])
        for c in county_slugs_for(conn, e["code"]):
            urls.append(f"{base}county/{c}/")
            # the page exists only where a contest or question on the county page has
            # precinct rows
            if c in with_precincts and qr.precinct_picker(conn, e["code"], c):
                urls.append(f"{base}county/{c}/precincts/")
        urls += [f"{base}{c}/" for c in contest_slugs_for(conn, e["code"])]
    if urls:
        urls.append("/results/county/")
        methods = vote_methods.load(conn)
        if methods is not None:
            urls.append("/results/methods/")
        try:
            rejected = rejections.load(conn)
        except sqlite3.OperationalError:  # an older database's turnout table
            rejected = None
        for c in county_slugs(conn):
            # a county's overview and the pages under it; the voting page needs figures
            urls += [f"/results/county/{c}/", f"/results/county/{c}/offices/"]
            if (methods and vote_methods.place(methods, c)) or (
                rejected and rejections.place(rejected, c)
            ):
                urls.append(f"/results/county/{c}/voting/")
            urls.append(f"/results/county/{c}/primaries/")
    return urls


def ballots_urls() -> list[str]:
    """The Ballots pages: the hub, each election with cast vote record aggregates, and the
    two analyses when their files are committed. They read data/cvr, not skipjack.db."""
    elections = cvr.elections()
    if not elections:
        return []
    urls = ["/results/ballots/"] + [f"/results/ballots/{e['slug']}/" for e in elections]
    if cvr.split_compare() is not None:
        urls.append("/results/ballots/compare/")
    if cvr.has_analysis("ticket_gap"):
        urls.append("/results/ballots/ticket-gap-2026/")
    if cvr.has_analysis("hogan_trump"):
        urls.append("/results/ballots/hogan-trump-2024/")
    return urls


def page_urls() -> list[str]:
    """Every page of the site, as the URL the live app serves it at."""
    with get_db() as conn:
        dates = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT report_date FROM voter_registration ORDER BY report_date DESC"
            )
        ]
        counties = [
            r[0]
            for r in conn.execute("SELECT DISTINCT county FROM voter_registration ORDER BY county")
        ]
        latest_snapshot = conn.execute(
            "SELECT meta_json FROM voter_file_snapshots ORDER BY snapshot_date DESC LIMIT 1"
        ).fetchone()
        snapshot_dates = [
            r[0] for r in conn.execute("SELECT snapshot_date FROM voter_file_snapshots")
        ]
        has_young_page = bool(snapshots_with_young(conn))
        has_race_page = bool(snapshots_with_race(conn))
        turnout_codes = [
            r[0]
            for r in conn.execute("SELECT DISTINCT election FROM turnout_counts ORDER BY election")
        ]
        # The geography subpages are also planned from the counts, so they use this same
        # connection: an election gets only the pages its figures reach.
        turnout_urls: list[str] = []
        page_codes = {e["code"] for e in turnout_elections(conn)}
        for code in turnout_codes:
            if code not in page_codes:  # read only for the rejected-ballot pages
                continue
            turnout_urls.append(f"/turnout/{code.lower()}/")
            turnout_urls += [
                f"/turnout/{code.lower()}/{g}/" for g in publishable_geographies(conn, code)
            ]
            if same_day_statewide(conn, code) is not None:
                turnout_urls.append(f"/turnout/{code.lower()}/same-day/")
        try:
            rejection_kinds = rejections.slugs(conn)
        except sqlite3.OperationalError:  # an older database's turnout table
            rejection_kinds = []
        report_pages = (
            ["/reports/"] + [f"/reports/{p}/" for p in DATA_PAGES if has_data(conn, p)]
            if reports_available(conn)
            else []
        )
        try:
            results_pages = results_urls(conn)
        except sqlite3.OperationalError:  # no results tables in an older database
            results_pages = []
    if not dates:
        raise SiteBuildError("skipjack.db has no registration data. Run `skipjack build-db` first.")

    urls = [
        "/",
        "/about",
        "/data/",
        "/errata/",
        "/voters/",
        "/voters/methods/",
        "/voters/removals/",
        "/voters/party-switching/",
    ]
    if turnout_urls:
        urls.append("/turnout/")
        urls += turnout_urls
    if rejection_kinds:
        urls.append("/turnout/rejections/")
        urls += [f"/turnout/rejections/{k}/" for k in rejection_kinds]
    if forecast_available():
        urls.append("/turnout/forecast/")
        if report_available():
            urls.append("/turnout/forecast/report/")
    if results_pages:
        urls.append("/results/")
        urls += results_pages
        urls += ballots_urls()  # they link back to /results/, so they come with it
    urls += report_pages
    urls += [f"/voters/month/{d}/" for d in dates]
    urls += ["/voters/county/"] + [f"/voters/county/{slugify(c)}/" for c in counties]
    if latest_snapshot:
        meta = json.loads(latest_snapshot[0])
        urls += ["/voters/file/"]
        urls += [f"/voters/file/county/{slugify(c)}/" for c in meta["counties"]]
        urls += [f"/voters/file/districts/{kind}/" for kind in DISTRICT_TYPES]
    if has_young_page:
        urls.append("/voters/young/")
    if has_race_page:
        urls.append("/voters/race/")
    # The comparison of the two newest snapshots lives at /voters/file/compare/; older pairs
    # get their own addresses.
    pairs = snapshot_pairs(snapshot_dates)
    if pairs:
        urls.append("/voters/file/compare/")
        urls += [f"/voters/file/compare/{a}/{b}/" for a, b in pairs[:-1]]
    return urls


def page_path(out_dir: Path, url: str) -> Path:
    rel = url.strip("/")
    return out_dir / rel / "index.html" if rel else out_dir / "index.html"


def prepare_output(out_dir: Path) -> None:
    """Create an empty output folder, clearing a previous build but nothing else."""
    if (
        out_dir == PROJECT_ROOT
        or out_dir in PROJECT_ROOT.parents
        or PROJECT_ROOT / "src"
        in (
            out_dir,
            *out_dir.parents,
        )
    ):
        raise SiteBuildError(f"Refusing to build the site into {out_dir}")
    if out_dir.exists():
        entries = list(out_dir.iterdir())
        if entries and not (out_dir / ".nojekyll").exists():
            raise SiteBuildError(
                f"{out_dir} is not empty and does not look like a built site; "
                "choose another folder or empty it yourself."
            )
        for entry in entries:
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)


def check_links(out_dir: Path, base_path: str) -> list[str]:
    """Internal links that do not lead to a file in the built site."""
    problems = []
    for page in sorted(out_dir.rglob("*.html")):
        shown = "/" + page.relative_to(out_dir).as_posix()
        for match in LINK_RE.finditer(page.read_text(encoding="utf-8")):
            link = match.group(1) if match.group(1) is not None else match.group(2)
            if not link or link.startswith(EXTERNAL_PREFIXES) or link.startswith("?"):
                continue
            if not link.startswith("/"):
                problems.append(f"{shown}: relative link {link!r} breaks at other depths")
                continue
            target = link.split("#")[0].split("?")[0]
            if base_path:
                if target != base_path and not target.startswith(base_path + "/"):
                    problems.append(f"{shown}: {link!r} is missing the base path {base_path!r}")
                    continue
                target = target[len(base_path) :] or "/"
            rel = target.lstrip("/")
            candidates = [out_dir / rel]
            if not rel or target.endswith("/") or "." not in Path(rel).name:
                candidates.append(out_dir / rel / "index.html")
            if not any(c.is_file() for c in candidates):
                problems.append(f"{shown}: {link!r} does not exist")
    return problems


def build_site(
    out_dir: Path | str,
    base_path: str = "",
    include_db: bool = False,
    data_dir: Path | None = None,
) -> SiteReport:
    """Render the site into ``out_dir``.

    base_path: URL prefix when the site is not served from the root, for example "/skipjack"
        for https://<user>.github.io/skipjack/.
    include_db: also offer skipjack.db as a download (about 1 GB since the precinct results).
    """
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per page is just noise
    out_dir = Path(out_dir).expanduser().resolve()
    base = normalize_base_path(base_path)
    data_dir = data_dir or DATA_DIR
    urls = page_urls()
    prepare_output(out_dir)
    report = SiteReport(out_dir=out_dir, base_path=base)

    templates = app.state.templates
    previous = {
        "base": templates.env.globals.get("base", ""),
        "static_site": templates.env.globals.get("static_site", False),
        "db_download": templates.env.globals.get("db_download", False),
    }
    configure_templates(templates, base=base, static_site=True, db_download=include_db)
    try:
        client = TestClient(app, follow_redirects=False)
        failures = []
        for url in dict.fromkeys(urls):  # drop duplicates, keep order
            response = client.get(url)
            if response.status_code != 200:
                failures.append(f"{url}: HTTP {response.status_code}")
                continue
            path = page_path(out_dir, url)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(response.text, encoding="utf-8")
            report.pages += 1
        if failures:
            raise SiteBuildError("Pages failed to render:\n  " + "\n  ".join(failures))
        (out_dir / "404.html").write_text(
            templates.env.get_template("not_found.html").render(), encoding="utf-8"
        )
    finally:
        configure_templates(templates, **previous)

    shutil.copytree(STATIC_DIR, out_dir / "static")
    for relative in download_files(data_dir):
        target = out_dir / "downloads" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(data_dir / relative, target)
    with get_db() as conn:
        (out_dir / "downloads" / "combined").mkdir(parents=True, exist_ok=True)
        for name in BULK_FILES:
            (out_dir / "downloads" / "combined" / name).write_text(
                bulk_csv(conn, name), encoding="utf-8"
            )
        statewide = out_dir / "downloads" / "statewide"
        for d in statewide_csv.downloads(conn):
            text = statewide_csv.csv_for(conn, d["file"])
            if text is not None:
                statewide.mkdir(exist_ok=True)
                (statewide / d["file"]).write_text(text, encoding="utf-8")
        catalog = build_catalog(data_dir)
        (out_dir / "downloads" / "index.json").write_text(
            json.dumps(catalog, indent=1), encoding="utf-8"
        )
        counties = out_dir / "downloads" / "county"
        counties.mkdir(exist_ok=True)
        trends_cache: dict = {}
        for county in catalog["counties"]:
            doc = county_document(conn, county["slug"], trends_cache)
            if doc is None:
                raise SiteBuildError(f"no county document for {county['name']}")
            (counties / f"{county['slug']}.json").write_text(
                json.dumps(doc, separators=(",", ":")), encoding="utf-8"
            )
    if include_db:
        database = PROJECT_ROOT / SQLITE_NAME
        if not database.exists():
            raise SiteBuildError(f"{database} does not exist")
        (out_dir / "downloads").mkdir(exist_ok=True)
        shutil.copy2(database, out_dir / "downloads" / SQLITE_NAME)
    (out_dir / ".nojekyll").write_text("")  # tell GitHub Pages not to run Jekyll

    report.problems = check_links(out_dir, base)
    files = [p for p in out_dir.rglob("*") if p.is_file()]
    report.files = len(files)
    report.bytes = sum(p.stat().st_size for p in files)
    return report
