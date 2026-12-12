"""The Ballots pages: the State Board's cast vote records, read from the committed
aggregates in data/cvr (built by `make cvr`, scripts/cvr/) and the two analyses in
data/cvr/analyses. This module only reads those files: nothing here recomputes a CVR
figure, and each page is dated by the provenance.json of the run that wrote it.

Design: docs/plans/2026-12-11-cvr-pages-design.md.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from skipjack.pipeline.results import RESULTS_ELECTIONS
from skipjack.web.paths import DATA_DIR

CVR_DIR = DATA_DIR / "cvr"
ANALYSES_DIR = CVR_DIR / "analyses"
STATE = "Maryland"
# Exports from before the count finished; they run 3-4% short (data/cvr/README.md).
EARLY_EXPORTS = {("GG22", "Kent"), ("PG24", "Wicomico")}


def _rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _int(v: str) -> int:
    return int(float(v))


def _pct(part: int, whole: int) -> float | None:
    return 100 * part / whole if whole else None


def elections(cvr_dir: Path = CVR_DIR) -> list[dict]:
    """Every election with aggregates (a folder with provenance.json), newest first."""
    out = []
    for d in cvr_dir.iterdir() if cvr_dir.is_dir() else []:
        prov = d / "provenance.json"
        if not prov.is_file():
            continue
        code = d.name
        meta = json.loads(prov.read_text())
        e = RESULTS_ELECTIONS[code]
        out.append(
            {
                "code": code,
                "slug": code.lower(),
                "name": e.name,
                "election_day": e.election_day,
                "general": e.kind == "general",
                "as_of": meta["parse_date"][:10],
                "cards": meta.get("cards"),
            }
        )
    return sorted(out, key=lambda e: e["election_day"], reverse=True)


def election(code: str, cvr_dir: Path = CVR_DIR) -> dict | None:
    return next((e for e in elections(cvr_dir) if e["code"] == code), None)


def _split_row(r: dict) -> dict:
    two = _int(r["cards_two_plus_contests"])
    row = {"county": r["county"], "cards": _int(r["cards"]), "two_plus": two}
    for k in ("straight_dem", "straight_rep", "split", "other"):
        row[k] = _int(r[k])
        row[f"{k}_pct"] = _pct(row[k], two)
    return row


def split_tickets(code: str, cvr_dir: Path = CVR_DIR) -> dict | None:
    """Card 1's straight and split tickets: the state row and the counties A to Z. None for
    a primary (no straight_ticket.csv). GG22 and GG26 ballots run to more cards with nothing
    tying them together, so card 1 (the one with governor) is the measure."""
    path = cvr_dir / code / "straight_ticket.csv"
    if not path.is_file():
        return None
    rows = [_split_row(r) for r in _rows(path) if r["card"] == "1"]
    state = next(r for r in rows if r["county"] == STATE)
    counties = sorted((r for r in rows if r["county"] != STATE), key=lambda r: r["county"])
    for r in counties:
        r["early_export"] = (code, r["county"]) in EARLY_EXPORTS
    return {"state": state, "counties": counties}
