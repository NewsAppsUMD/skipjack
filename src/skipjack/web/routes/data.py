"""Data downloads page: the CSV and JSON files behind the charts."""

from __future__ import annotations

import csv as csvlib
import json
from collections import defaultdict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from skipjack.pipeline.turnout import may_publish
from skipjack.web.bulk import BULK_FILES, DESCRIPTIONS
from skipjack.web import cvr, statewide_csv
from skipjack.web.db import get_db
from skipjack.pipeline.results import RESULTS_ELECTIONS
from skipjack.pipeline.results_unofficial import UNOFFICIAL_RESULTS
from skipjack.pipeline.provenance import sidecar_path
from skipjack.web.downloads import (
    data_stem,
    download_files,
    downloadable,
    media_type,
    results_published,
    unofficial_offered,
    unofficial_snapshot,
)
from skipjack.web.paths import DATA_DIR

router = APIRouter()

MONTHLY_DATASETS = [
    {
        "folder": "voter_registration/monthly",
        "title": "Active registration by county and party",
        "description": "One file per monthly report from the State Board of Elections, 2010 onward. "
        "Active voters in each of the 24 counties by party.",
        "columns": "report_date, county, party, active_voters, party_name",
    },
    {
        "folder": "voter_registration/activity",
        "title": "County activity",
        "description": "Address and name changes, party affiliation changes, confirmation "
        "mailings and inactive voters, by county.",
        "columns": "report_date, county, measure, party, value",
    },
    {
        "folder": "voter_registration/summary",
        "title": "Statewide new registrations and removals",
        "description": "New registrations by method and party, and removals by reason and party, "
        "statewide. A blank value means the report printed NA.",
        "columns": "report_date, section, category, party, value",
    },
]


def monthly_listing(data_dir: Path, folder: str) -> list[dict]:
    """Files in a monthly folder grouped by year, newest first."""
    by_year: dict[str, list[dict]] = defaultdict(list)
    for csv in sorted((data_dir / folder).glob("*.csv")):
        by_year[csv.stem[:4]].append({"month": csv.stem, "path": f"{folder}/{csv.name}"})
    return [{"year": y, "files": by_year[y]} for y in sorted(by_year, reverse=True)]


@router.get("/downloads/turnout/{relative:path}")
async def turnout_download(relative: str):
    """Serve a turnout snapshot's CSV or provenance file, gated per family: the
    unofficial tallies of a certified election are not published."""
    parts = Path(relative).parts
    if (
        parts
        and not any(p in ("..", ".") for p in parts)
        and len(parts) >= 3
        and may_publish(parts[0], parts[1])
    ):
        target = DATA_DIR / "turnout" / relative
        if target.is_file() and downloadable(target, "turnout"):
            return FileResponse(target, media_type=media_type(target))
    raise HTTPException(404)


@router.get("/downloads/results/{relative:path}")
async def results_download(relative: str):
    """Serve a results CSV or provenance file, only for elections the registry publishes."""
    parts = Path(relative).parts
    if len(parts) >= 2 and not any(p in ("..", ".") for p in parts) and results_published(parts[0]):
        target = DATA_DIR / "results" / relative
        if target.is_file() and downloadable(target, "results"):
            return FileResponse(target, media_type=media_type(target))
    raise HTTPException(404)


@router.get("/downloads/statewide/{file}")
async def statewide_download(file: str):
    """Serve one statewide race's wide CSV (a column per candidate), built from the database."""
    with get_db() as conn:
        text = statewide_csv.csv_for(conn, file)
    if text is None:
        raise HTTPException(404)
    return PlainTextResponse(text, media_type="text/csv")


@router.get("/downloads/results_unofficial/{relative:path}")
async def results_unofficial_download(relative: str):
    """Serve an unofficial-results CSV or provenance file: only the newest snapshot, and only
    while the count runs (until the certified results are published)."""
    parts = Path(relative).parts
    if not any(p in ("..", ".") for p in parts) and unofficial_offered(DATA_DIR, parts):
        target = DATA_DIR / "results_unofficial" / relative
        if target.is_file() and downloadable(target, "results_unofficial"):
            return FileResponse(target, media_type=media_type(target))
    raise HTTPException(404)


def _file(data_dir: Path, path: Path, name: str | None = None) -> dict:
    """A data file (.csv or .csv.gz) with the provenance sidecar beside it."""
    return {
        "name": name or data_stem(path),
        "path": path.relative_to(data_dir).as_posix(),
        "provenance": sidecar_path(path).relative_to(data_dir).as_posix(),
    }


def results_unofficial_listing(data_dir: Path) -> list[dict]:
    """One block per live unofficial count: its newest snapshot's canvass status and county
    CSVs, with the board's refreshed time."""
    from skipjack.web.results_unofficial import _as_of

    blocks: list[dict] = []
    for code in sorted(UNOFFICIAL_RESULTS):
        snapshot = unofficial_snapshot(data_dir, code)
        if snapshot is None:
            continue
        snap_dir = data_dir / "results_unofficial" / code / snapshot
        counties = sorted((snap_dir / "county").glob("*.csv"))
        if not counties:
            continue
        with counties[0].open(newline="") as f:
            refreshed = next(csvlib.DictReader(f))["last_refreshed"]
        files = [_file(data_dir, c, c.stem) for c in counties]
        status = snap_dir / "canvass-status.csv"
        if status.is_file():
            files.insert(0, _file(data_dir, status, status.stem))
        blocks.append(
            {
                "code": code,
                "name": RESULTS_ELECTIONS[code].name,
                "snapshot": snapshot,
                "as_of": _as_of(refreshed),
                "files": files,
            }
        )
    return blocks


def results_listing(data_dir: Path) -> list[dict]:
    """One block per published election with county files: each county results CSV with the
    provenance file beside it, in county order, then the gzipped precinct files and the
    ballot-question files (by county, then by precinct)."""
    blocks: list[dict] = []
    root = data_dir / "results"
    if not root.exists():
        return blocks
    for code, election in sorted(
        RESULTS_ELECTIONS.items(), key=lambda kv: (-kv[1].year, kv[1].kind != "general")
    ):
        county_dir = root / code / "county"
        if not election.published or not county_dir.is_dir():
            continue
        files = [_file(data_dir, csv) for csv in sorted(county_dir.glob("*.csv"))]
        if not files:
            continue
        precinct = sorted((root / code / "precinct").glob("*.csv.gz"))
        questions = [
            p
            for level in ("county", "precinct")
            for p in sorted((root / code / "questions" / level).glob("*.csv*"))
            if downloadable(p, "results")
        ]
        blocks.append(
            {
                "code": code,
                "name": election.name,
                "files": files,
                "precinct_files": [_file(data_dir, p) for p in precinct],
                "question_files": [_file(data_dir, p) for p in questions],
            }
        )
    return blocks


def statewide_listing() -> list[dict]:
    """One block per election with statewide CSVs, newest first: each file with its contest
    title, and whether it is the unofficial count."""
    with get_db() as conn:
        found = statewide_csv.downloads(conn)
    blocks: list[dict] = []
    for d in found:
        if not blocks or blocks[-1]["code"] != d["code"]:
            blocks.append(
                {
                    "code": d["code"],
                    "name": d["election"]["name"],
                    "slug": d["election"]["slug"],
                    "unofficial": d["unofficial"],
                    "files": [],
                }
            )
        blocks[-1]["files"].append({"file": d["file"], "title": d["title"], "slug": d["slug"]})
    return blocks


def turnout_listing(data_dir: Path) -> list[dict]:
    """Turnout snapshot CSVs, grouped by election, report family and geography (newest first)."""
    blocks: list[dict] = []
    root = data_dir / "turnout"
    if not root.exists():
        return blocks
    for election_dir in sorted((p for p in root.iterdir() if p.is_dir())):
        for family_dir in sorted(p for p in election_dir.iterdir() if p.is_dir()):
            if not may_publish(election_dir.name, family_dir.name):
                continue
            for geo_dir in sorted(p for p in family_dir.iterdir() if p.is_dir()):
                files = [
                    {
                        "date": csv.stem,
                        "path": csv.relative_to(data_dir).as_posix(),
                        "provenance": csv.with_name(csv.stem + "_provenance.json")
                        .relative_to(data_dir)
                        .as_posix(),
                    }
                    for csv in sorted(geo_dir.glob("*.csv"), reverse=True)
                ]
                if files:
                    names = {
                        "requests": "mail-in ballot requests",
                        "sent-returned": "ballots sent and returned",
                        "same-day": "same-day registrations and address changes (unofficial)",
                        "election-night": "ballots cast so far (unofficial)",
                    }
                    blocks.append(
                        {
                            "election": election_dir.name,
                            "family": names.get(family_dir.name, family_dir.name),
                            "geography": geo_dir.name,
                            "files": files,
                        }
                    )
    return blocks


CVR_ANALYSES = {
    "ticket_gap": ("The ticket gap, 2026 general", "ticket-gap-2026"),
    "hogan_trump": ("Hogan and Trump, 2024 general", "hogan-trump-2024"),
}


def cvr_listing(data_dir: Path) -> list[dict]:
    """The cast vote record aggregates: one block per election (newest first) with its CSVs
    and the provenance.json of the run that wrote them, then one per analysis folder. The CSVs
    have no sidecars of their own: an election's provenance.json covers its folder."""

    def files(csvs: list[Path]) -> list[dict]:
        return [{"name": c.name, "path": c.relative_to(data_dir).as_posix()} for c in csvs]

    cvr_dir = data_dir / "cvr"
    blocks: list[dict] = []
    for e in cvr.elections(cvr_dir):
        d = cvr_dir / e["code"]
        blocks.append(
            {
                "code": e["code"],
                "name": e["name"],
                "slug": e["slug"],
                "files": files(sorted(d.glob("*.csv"))),
                "provenance": (d / "provenance.json").relative_to(data_dir).as_posix(),
            }
        )
    for name, (title, slug) in CVR_ANALYSES.items():
        csvs = sorted((cvr_dir / "analyses" / name).glob("*.csv"))
        if csvs:
            blocks.append(
                {
                    "analysis": name,
                    "name": title,
                    "slug": slug if cvr.has_analysis(name, cvr_dir / "analyses") else None,
                    "files": files(csvs),
                }
            )
    return blocks


def voter_file_listing(data_dir: Path) -> list[dict]:
    snapshots = []
    root = data_dir / "voter_file"
    for snapshot in sorted((p for p in root.glob("*") if p.is_dir()), reverse=True):
        meta_path = snapshot / "snapshot.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text())
        files = [
            {"name": p.name, "path": f"voter_file/{snapshot.name}/{p.name}"}
            for p in sorted(snapshot.glob("*.json"))
            if not p.name.startswith("snapshot")
        ]
        snapshots.append(
            {
                "date": snapshot.name,
                "files": files,
                "meta": f"voter_file/{snapshot.name}/snapshot.json",
                "provenance": f"voter_file/{snapshot.name}/snapshot_provenance.json",
                "suppress_below": meta.get("suppress_below"),
            }
        )
    return snapshots


@router.get("/data/")
async def data_page(request: Request):
    available = {p.as_posix() for p in download_files(DATA_DIR)}
    datasets = [
        {**d, "years": monthly_listing(DATA_DIR, d["folder"])}
        for d in MONTHLY_DATASETS
        if any(a.startswith(d["folder"]) for a in available)
    ]
    return request.app.state.templates.TemplateResponse(
        request,
        "data.html",
        {
            "datasets": datasets,
            "combined": [{"name": n, "description": DESCRIPTIONS[n]} for n in BULK_FILES],
            "snapshots": voter_file_listing(DATA_DIR),
            "turnout_sections": turnout_listing(DATA_DIR),
            "results_sections": results_listing(DATA_DIR),
            "unofficial_sections": results_unofficial_listing(DATA_DIR),
            "statewide_sections": statewide_listing(),
            "cvr_sections": cvr_listing(DATA_DIR),
            "report_files": sorted(a for a in available if a.startswith("reports/")),
            "discrepancies": "voter_registration/source_discrepancies.csv" in available,
        },
    )
