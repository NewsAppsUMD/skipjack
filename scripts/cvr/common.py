"""Paths, election names and the cell grammar shared by the cast vote record scripts."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from skipjack.pipeline.results import COUNTY_CODES

ROOT = Path(__file__).resolve().parents[2]
CVR_DIR = ROOT / "cvr-data"
DERIVED = CVR_DIR / "derived"
RESULTS = ROOT / "data" / "results"
OUT = ROOT / "data" / "cvr"

# zip file -> (path prefix inside it -> election code)
ZIPS = {
    "PP24 CVRs.zip": {"PP24 CVRs/": "PP24"},
    "PG24 CVRs.zip": {"PG24 CVRs/": "PG24"},
    "2026.zip": {"2026/Primary/": "GP26", "2026/General/": "GG26"},
    # its "2022 General Reports/" folder (precinct and provisional reports) is not read
    "md_cvr_G22.zip": {"2022 General Election/2022 General CVRs/": "GG22"},
}
ELECTIONS = ("GG22", "PP24", "PG24", "GP26", "GG26")
GENERALS = ("GG22", "PG24", "GG26")

# "Governor / Lt. Governor (500001791)", "DEM Governor / Lt. Governor (5000017911)"
HEADER_RE = re.compile(r"^(?:(DEM|REP) )?(.*?) \((\d+)\)$")
# "Moore-Miller (10009009.0007160)"
CANDIDATE_RE = re.compile(r"^(.*) \((\d+\.\d+)\)$")
TOKENS = {"undervote": "undervote", "overvote": "overvote", "or write-in:": "write_in"}


def parse_header(text: str) -> tuple[str | None, str, str]:
    """(party prefix or None, contest name, contest code) from a contest's first column."""
    m = HEADER_RE.match(text.strip())
    if not m:
        raise ValueError(f"unreadable contest header: {text!r}")
    return m.group(1), m.group(2), m.group(3)


def county_of(member: str) -> tuple[str, str]:
    """(code, name) from a member's file name, which starts with the board's two-digit code."""
    code = Path(member).name[:2]
    if code not in COUNTY_CODES:
        raise ValueError(f"no county code at the start of {member!r}")
    return code, COUNTY_CODES[code]


def card_of(ballot_style: str) -> int:
    """GG26 prints a ballot's second and third cards as "001-001 [2]"; the first has no mark."""
    m = re.search(r"\[(\d+)\]\s*$", ballot_style)
    return int(m.group(1)) if m else 1


def write_provenance(election: str) -> None:
    """data/cvr/<E>/provenance.json: the workbooks every aggregate was built from."""
    manifest = json.loads((DERIVED / election / "manifest.json").read_text())
    files = sorted(manifest.values(), key=lambda m: m["member"])
    doc = {
        "source_id": f"sbe-cvr-{election}",
        "source_name": "Maryland State Board of Elections",
        "document_title": f"{election} cast vote records",
        "parse_date": datetime.now(UTC).isoformat(timespec="seconds"),
        "election": election,
        "family": "cvr",
        "geography": "county",
        "extraction_method": "xlsx (python-calamine), read from the zips in place",
        "notes": "Aggregates of the board's cast vote records; see data/cvr/README.md. "
        "reconciliation.csv compares the CVRs with the certified count.",
        "cards": sum(m["cards"] for m in files),
        "files": [
            {k: m[k] for k in ("zip", "member", "sha256", "bytes", "county", "cards")}
            for m in files
        ],
    }
    (OUT / election / "provenance.json").write_text(json.dumps(doc, indent=2) + "\n")
