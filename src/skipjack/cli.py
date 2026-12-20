"""CLI entry point for Skipjack data pipeline."""

from __future__ import annotations

import argparse
import importlib.util
import logging
import sys
from datetime import date
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

# The top-level modules of the optional extras (pyproject.toml), to the extra that installs them
_EXTRAS = {
    "natural_pdf": "pdf",
    "rapidocr": "pdf",
    "llm": "pdf",
    "llm_anthropic": "pdf",
    "fastapi": "web",
    "uvicorn": "web",
    "jinja2": "web",
    "aiosqlite": "web",
    "openpyxl": "web",
    "xlrd": "web",
}


def cmd_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.fetch import fetch_vrar

    count = 0
    for year in range(args.start_year, args.end_year + 1):
        for month in range(1, 13):
            if date(year, month, 1) > date.today():
                break
            record = fetch_vrar(year, month, force=args.force)
            if record:
                count += 1
    print(f"Fetched/verified {count} VRAR reports")


def cmd_parse(args: argparse.Namespace) -> None:
    from skipjack.pipeline.clean import normalize_parties
    from skipjack.pipeline.fetch import MANIFEST_PATH, resolve_archived
    from skipjack.pipeline.provenance import ProvenanceSidecar, read_manifest
    from skipjack.pipeline.vrar import VrarParseError, parse_vrar

    out_dirs = {
        "registration": Path("data/voter_registration/monthly"),
        "activity": Path("data/voter_registration/activity"),
        "summary": Path("data/voter_registration/summary"),
    }
    for d in out_dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    # Latest manifest entry wins when a report was re-fetched.
    records = {
        r.source_id: r for r in read_manifest(MANIFEST_PATH) if r.source_id.startswith("sbe-vrar-")
    }

    count = 0
    failed: list[str] = []
    for source_id, record in sorted(records.items()):
        year, month = (int(x) for x in source_id.removeprefix("sbe-vrar-").split("-"))
        if args.month and f"{year}-{month:02d}" not in args.month:
            continue
        pdf_path = resolve_archived(record)
        if not pdf_path.exists():
            logging.warning("Missing file: %s", pdf_path)
            continue

        stem = f"{year}-{month:02d}"
        if (out_dirs["summary"] / f"{stem}.csv").exists() and not args.force:
            continue

        try:
            report = parse_vrar(pdf_path, year, month)
        except VrarParseError as e:
            logging.error("FAILED %s: %s", pdf_path.name, e)
            failed.append(f"{stem}: {e}")
            continue

        frames = {
            "registration": normalize_parties(report.registration),
            "activity": report.activity,
            "summary": report.summary,
        }
        for kind, df in frames.items():
            csv_path = out_dirs[kind] / f"{stem}.csv"
            df.write_csv(csv_path)
            ProvenanceSidecar.from_source(
                record,
                extraction_method=report.extraction_method,
                checks=report.checks,
                notes=f"VRAR {kind} table parsed with natural-pdf. {len(df)} rows.",
            ).write(csv_path)
        count += 1

    print(f"Parsed {count} VRAR reports -> data/voter_registration/")
    if failed:
        print(f"{len(failed)} reports failed and were not written:")
        for line in failed:
            print(f"  {line}")
        sys.exit(1)


def cmd_turnout_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.turnout import ELECTIONS, turnout_fetch

    if args.election and args.election not in ELECTIONS:
        print(f"known elections: {', '.join(ELECTIONS)}", file=sys.stderr)
        sys.exit(1)
    records = turnout_fetch(force=args.force, election=args.election)
    print(f"Fetched {len(records)} new turnout snapshots")


def cmd_turnout_backfill(args: argparse.Namespace) -> None:
    from pathlib import Path

    from skipjack.pipeline.turnout import turnout_backfill

    records = turnout_backfill(Path(args.repo_dir), folder=args.folder, repo=args.repo)
    print(f"Backfilled {len(records)} turnout snapshots; run turnout-parse to write them")


def cmd_results_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.results import RESULTS_ELECTIONS, results_fetch

    if args.election and args.election not in RESULTS_ELECTIONS:
        print(f"known elections: {', '.join(RESULTS_ELECTIONS)}", file=sys.stderr)
        sys.exit(1)
    for e in RESULTS_ELECTIONS.values():
        if (not args.election or args.election == e.code) and not e.published:
            print(f"{e.code}: not published")
    failures: list[str] = []
    records = results_fetch(
        election=args.election, force=args.force, failures=failures, level=args.level
    )
    print(f"Fetched {len(records)} new results files")
    if failures:
        print(f"{len(failures)} downloads failed (not the same as unpublished):")
        for line in failures:
            print(f"  {line}")
        sys.exit(1)


def cmd_results_parse(args: argparse.Namespace) -> None:
    from skipjack.pipeline.results import RESULTS_ELECTIONS, results_parse

    if args.election and args.election not in RESULTS_ELECTIONS:
        print(f"known elections: {', '.join(RESULTS_ELECTIONS)}", file=sys.stderr)
        sys.exit(1)
    written, failed = results_parse(election=args.election, force=args.force, level=args.level)
    print(f"Parsed {written} results files -> data/results/")
    if failed:
        print(f"{len(failed)} failed (nothing written for that election and level):")
        for line in failed:
            print(f"  {line}")
        sys.exit(1)


def cmd_unofficial_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.results_unofficial import (
        UNOFFICIAL_RESULTS,
        UnofficialFetchError,
        is_live,
        unofficial_fetch,
    )

    if args.election not in UNOFFICIAL_RESULTS:
        print(f"known elections: {', '.join(UNOFFICIAL_RESULTS)}", file=sys.stderr)
        sys.exit(1)
    if not is_live(args.election):
        print(f"{args.election}: certified results are published; no unofficial count to fetch")
        return
    try:
        snap = unofficial_fetch(args.election)
    except UnofficialFetchError as err:
        print(f"{args.election}: {err}", file=sys.stderr)
        sys.exit(1)
    print(f"Archived snapshot {snap}" if snap else "Nothing new: the board has not refreshed")


def cmd_unofficial_parse(args: argparse.Namespace) -> None:
    from skipjack.pipeline.results_unofficial import UNOFFICIAL_RESULTS, unofficial_parse

    if args.election not in UNOFFICIAL_RESULTS:
        print(f"known elections: {', '.join(UNOFFICIAL_RESULTS)}", file=sys.stderr)
        sys.exit(1)
    written, failed = unofficial_parse(args.election, snapshot=args.snapshot, force=args.force)
    print(f"Parsed {len(written)} snapshots -> data/results_unofficial/{args.election}/")
    if failed:
        print(f"{len(failed)} snapshots failed their checks and were not written:")
        for line in failed:
            print(f"  {line}")
        sys.exit(1)


def cmd_turnout_parse(args: argparse.Namespace) -> None:
    from skipjack.pipeline.turnout import turnout_parse

    written, failed = turnout_parse(as_of=args.as_of, force=args.force)
    print(f"Parsed {written} turnout snapshots -> data/turnout/")
    if failed:
        print(f"{len(failed)} snapshots failed and were not written:")
        for line in failed:
            print(f"  {line}")
        sys.exit(1)


def cmd_voterfile(args: argparse.Namespace) -> None:
    from skipjack.pipeline.voterfile import VoterFileError, run

    try:
        checks = run(
            args.path,
            args.out,
            snapshot_date=args.snapshot_date,
            suppress_below=args.suppress_below,
            force=args.force,
            race_predictions=args.race_predictions,
        )
    except VoterFileError as e:
        print(f"voterfile: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Wrote {checks['metrics']} metrics to {checks['out_dir']}")
    print(
        f"  {checks['rows_valid']:,} voters kept of {checks['rows_read']:,} read "
        f"(readme: {checks['readme_total_records'] or 'none'}); {checks['rows_rejected']} malformed rows "
        f"rejected; {checks['parts']} parts, {checks['duplicates_skipped']} duplicate skipped"
    )


def cmd_race_input(args: argparse.Namespace) -> None:
    from skipjack.pipeline.race import build_input
    from skipjack.pipeline.voterfile import VoterFileError

    try:
        summary = build_input(args.path, args.out, snapshot_date=args.snapshot_date)
    except VoterFileError as e:
        print(f"race-input: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Wrote {summary['rows_written']:,} voters to {summary['input_path']}")
    print(
        f"  {summary['blank_surname']:,} without a surname, {summary['blank_zcta']:,} without a "
        "ZIP code. This file is personal data: keep it outside the repository."
    )
    print("Next: Rscript scripts/race/predict_race.R", Path(summary["input_path"]).parent)


def cmd_build_site(args: argparse.Namespace) -> None:
    from skipjack.web.static_site import SiteBuildError, build_site

    try:
        report = build_site(args.out, base_path=args.base_path, include_db=args.include_db)
    except SiteBuildError as e:
        print(f"build-site: {e}", file=sys.stderr)
        sys.exit(1)

    print(
        f"Built {report.pages} pages ({report.files} files, {report.bytes / 1e6:.1f} MB) "
        f"in {report.out_dir}"
    )
    if report.base_path:
        print(f"  Links are prefixed with {report.base_path}")
    if report.problems:
        print(f"{len(report.problems)} broken links:", file=sys.stderr)
        for problem in report.problems[:20]:
            print(f"  {problem}", file=sys.stderr)
        sys.exit(1)


def cmd_officials_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.officials import DEFAULT_REF, fetch_officials

    dest = fetch_officials(args.ref or DEFAULT_REF)
    if dest is None:
        print(f"Could not download the roster at {args.ref}", file=sys.stderr)
        sys.exit(1)
    print(f"Wrote {dest}")


def cmd_congress_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.officials import CONGRESS_REF, fetch_congress

    dest = fetch_congress(args.ref or CONGRESS_REF)
    if dest is None:
        print(f"Could not download the members of Congress at {args.ref}", file=sys.stderr)
        sys.exit(1)
    print(f"Wrote {dest}")


def cmd_reports_fetch(args: argparse.Namespace) -> None:
    from skipjack.pipeline.reports import fetch

    records = fetch(force=args.force)
    print(f"Archived {len(records)} files from the board's Recent Reports page")


def cmd_reports_parse(args: argparse.Namespace) -> None:
    from skipjack.pipeline.reports_data import precincts, wait_times

    checks = precincts()
    print(f"Wrote {checks['precincts']} precincts and {checks['polling_places']} polling places")
    checks = wait_times()
    print(f"Wrote {checks['table_7_rows'] + checks['observed_rows']} wait-time rows")


def cmd_reports_check(args: argparse.Namespace) -> None:
    from skipjack.pipeline.reports import PAGE_URL, check

    found = check()
    if not found["new"] and not found["gone"]:
        print(f"The registry matches {PAGE_URL}")
        return
    for label, urls in (
        ("New on the page", found["new"]),
        ("No longer on the page", found["gone"]),
    ):
        for url in urls:
            print(f"{label}: {url}")
    sys.exit(1)


def cmd_build_db(args: argparse.Namespace) -> None:
    from skipjack.pipeline.build_db import build

    db_path = build()
    print(f"Built {db_path}")


def cmd_serve(args: argparse.Namespace) -> None:
    import os

    import uvicorn

    port = int(os.environ.get("PORT", args.port))
    uvicorn.run(
        "skipjack.web.app:app",
        host=args.host,
        port=port,
        reload=args.reload,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="skipjack",
        description="Maryland elections data: the pipeline, and list/get to pull the published data",
    )
    sub = parser.add_subparsers(dest="command")

    fetch_p = sub.add_parser("fetch", help="Download VRAR PDFs from SBE")
    fetch_p.add_argument("--start-year", type=int, default=2010)
    fetch_p.add_argument("--end-year", type=int, default=date.today().year)
    fetch_p.add_argument("--force", action="store_true")

    parse_p = sub.add_parser("parse", help="Parse archived PDFs into CSVs")
    parse_p.add_argument("--force", action="store_true")
    parse_p.add_argument(
        "--month", action="append", metavar="YYYY-MM", help="Only parse these months"
    )

    turnout_fetch_p = sub.add_parser("turnout-fetch", help="Download turnout stat files from SBE")
    turnout_fetch_p.add_argument("--force", action="store_true")
    turnout_fetch_p.add_argument("--election", help="Only one election's files (e.g. GG26)")

    turnout_backfill_p = sub.add_parser(
        "turnout-backfill",
        help="Archive the daily mail-in sent/returned workbooks a scraper saved to git",
    )
    turnout_backfill_p.add_argument(
        "repo_dir", help="A local clone of the scraper's repository (e.g. maryland_git_scraping)"
    )
    turnout_backfill_p.add_argument("--folder", default="absentee")
    turnout_backfill_p.add_argument(
        "--repo", default="dwillis/maryland_git_scraping", help="owner/name, for the raw urls"
    )

    results_fetch_p = sub.add_parser(
        "results-fetch", help="Download county election results CSVs from SBE"
    )
    results_fetch_p.add_argument("--force", action="store_true")
    results_fetch_p.add_argument("--election", help="Only one election's files (e.g. GP26)")
    results_fetch_p.add_argument(
        "--level",
        choices=["county", "precinct", "questions", "all"],
        default="all",
        help="Which files: the county files, the precinct files, the ballot questions, or all",
    )

    results_parse_p = sub.add_parser(
        "results-parse", help="Check and parse archived results into CSVs"
    )
    results_parse_p.add_argument("--force", action="store_true")
    results_parse_p.add_argument("--election", help="Only one election (e.g. GP26)")
    results_parse_p.add_argument(
        "--level",
        choices=["county", "precinct", "questions", "all"],
        default="all",
        help="Which files: the county files, the precinct files (checked against the county "
        "files), a general's ballot questions, or all (an election's precinct files are skipped "
        "when its county files fail)",
    )

    unofficial_fetch_p = sub.add_parser(
        "unofficial-fetch", help="Archive a snapshot of the board's unofficial results pages"
    )
    unofficial_fetch_p.add_argument("--election", default="GG26")

    unofficial_parse_p = sub.add_parser(
        "unofficial-parse", help="Check and parse archived unofficial results snapshots"
    )
    unofficial_parse_p.add_argument("--election", default="GG26")
    unofficial_parse_p.add_argument("--snapshot", help="Only this snapshot (2026-11-04T092122)")
    unofficial_parse_p.add_argument("--force", action="store_true", help="Re-parse every snapshot")

    turnout_parse_p = sub.add_parser("turnout-parse", help="Parse archived turnout files into CSVs")
    turnout_parse_p.add_argument(
        "--as-of", dest="as_of", metavar="YYYY-MM-DD", help="Only this snapshot"
    )
    turnout_parse_p.add_argument("--force", action="store_true")

    vf_p = sub.add_parser("voterfile", help="Aggregate a statewide voter file into JSON")
    vf_p.add_argument(
        "--path",
        required=True,
        type=Path,
        help="Directory of voter file parts, or one voter file (then give --snapshot-date)",
    )
    vf_p.add_argument("--snapshot-date", metavar="YYYY-MM-DD", help="Override the readme date")
    vf_p.add_argument("--out", type=Path, default=Path("data/voter_file"))
    vf_p.add_argument("--suppress-below", type=int, default=10)
    vf_p.add_argument("--force", action="store_true", help="Rebuild an existing snapshot")
    vf_p.add_argument(
        "--race-predictions",
        type=Path,
        metavar="DIR",
        help="Directory holding predictions.csv and run.json from scripts/race/predict_race.R",
    )

    race_p = sub.add_parser(
        "race-input", help="Write the names and ZIP codes for race estimation, outside the repo"
    )
    race_p.add_argument("--path", required=True, type=Path, help="Voter file directory or file")
    race_p.add_argument("--snapshot-date", metavar="YYYY-MM-DD", help="Override the readme date")
    race_p.add_argument("--out", required=True, type=Path, help="Directory outside this repository")

    site_p = sub.add_parser("build-site", help="Render the site as static files")
    site_p.add_argument("--out", type=Path, default=Path("site"))
    site_p.add_argument(
        "--base-path",
        default="",
        help='URL prefix when not served from the root, e.g. "/skipjack" for a project site',
    )
    site_p.add_argument("--include-db", action="store_true", help="Offer skipjack.db to download")

    officials_p = sub.add_parser(
        "officials-fetch", help="Copy the Maryland Manual officeholder roster (2026 incumbents)"
    )
    officials_p.add_argument(
        "--ref", default=None, help="Commit of NewsAppsUMD/maryland-manual (default: pinned)"
    )

    congress_p = sub.add_parser(
        "congress-fetch", help="Copy the current members of Congress (2026 House incumbents)"
    )
    congress_p.add_argument(
        "--ref",
        default=None,
        help="gh-pages commit of unitedstates/congress-legislators (default: pinned)",
    )

    reports_fetch_p = sub.add_parser(
        "reports-fetch", help="Archive the files on the board's Recent Reports page"
    )
    reports_fetch_p.add_argument("--force", action="store_true", help="Fetch again")
    sub.add_parser(
        "reports-parse", help="Parse the precinct reference and wait-time tables into CSVs"
    )

    sub.add_parser(
        "reports-check", help="List documents new to or gone from the board's Recent Reports page"
    )

    sub.add_parser("build-db", help="Build SQLite database from CSVs")

    serve_p = sub.add_parser("serve", help="Run the web server")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)
    serve_p.add_argument("--reload", action="store_true")

    from skipjack.client import commands as client_commands

    client_commands.register(sub)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command in ("list", "get"):
        client_commands.run(args)
        return

    commands = {
        "fetch": cmd_fetch,
        "parse": cmd_parse,
        "turnout-fetch": cmd_turnout_fetch,
        "turnout-backfill": cmd_turnout_backfill,
        "turnout-parse": cmd_turnout_parse,
        "results-fetch": cmd_results_fetch,
        "results-parse": cmd_results_parse,
        "unofficial-fetch": cmd_unofficial_fetch,
        "unofficial-parse": cmd_unofficial_parse,
        "voterfile": cmd_voterfile,
        "race-input": cmd_race_input,
        "build-site": cmd_build_site,
        "officials-fetch": cmd_officials_fetch,
        "congress-fetch": cmd_congress_fetch,
        "reports-fetch": cmd_reports_fetch,
        "reports-parse": cmd_reports_parse,
        "reports-check": cmd_reports_check,
        "build-db": cmd_build_db,
        "serve": cmd_serve,
    }
    try:
        commands[args.command](args)
    except ModuleNotFoundError as err:
        top = (err.name or "").split(".")[0]
        if top not in _EXTRAS or importlib.util.find_spec(top) is not None:
            # not a missing extra (or the extra is there and a submodule moved): a genuine
            # bug keeps its traceback
            raise
        print(
            f"error: `skipjack {args.command}` needs {top}, which is not installed. "
            f"In a checkout: uv sync. Otherwise: install skipjack[{_EXTRAS[top]}]",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
