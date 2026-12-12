"""The Ballots pages: the State Board's cast vote records, read from the committed
aggregates in data/cvr (built by `make cvr`, scripts/cvr/) and the two analyses in
data/cvr/analyses. This module only reads those files: nothing here recomputes a CVR
figure, and each page is dated by the provenance.json of the run that wrote it.

Design: docs/plans/2026-12-11-cvr-pages-design.md.
"""

from __future__ import annotations

import csv
import json
import re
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


OFFICE_LABELS = {
    "Governor / Lt. Governor": "Governor",
    "President - Vice Pres": "President",
    "U.S. Senator": "U.S. Senator",
    "U.S. Congress": "Congress",
}
TOP_OFFICES = (
    "President - Vice Pres", "Governor / Lt. Governor", "Attorney General", "Comptroller",
    "U.S. Senator", "U.S. Congress",
)  # fmt: skip
CHOICE_ORDER = ("DEM", "REP")  # then the rest A to Z


def _office(o: str) -> str:
    return OFFICE_LABELS.get(o, o)


def _contest_name(contest: str) -> str:
    """The contest without the board's code: "Board of Education (1) (500002342)" reads
    "Board of Education (1)"."""
    return re.sub(r" \(\d+\)$", "", contest)


def _crosstab(rows: list[dict]) -> dict:
    total = sum(_int(r["cards"]) for r in rows)
    cells = [
        {"first": r["first_choice"], "second": r["second_choice"], "cards": _int(r["cards"]),
         "pct": _pct(_int(r["cards"]), total)}
        for r in rows
    ]  # fmt: skip
    cells.sort(key=lambda c: -c["cards"])
    return {"total": total, "cells": cells}


def office_pairs(code: str, cvr_dir: Path = CVR_DIR) -> list[dict]:
    """For each pair of offices crossed on one card: the state's crosstab of choices (party
    codes, write-in, undervote, overvote) and each county's. Shares are of the cards with
    both contests, which the rows of one county and pair add up to."""
    path = cvr_dir / code / "split_pairs.csv"
    if not path.is_file():
        return []
    groups: dict[tuple[str, str], dict[str, list[dict]]] = {}
    for r in _rows(path):
        key = (r["first_office"], r["second_office"])
        groups.setdefault(key, {}).setdefault(r["county"], []).append(r)
    pairs = []
    for (a, b), by_county in groups.items():
        pairs.append(
            {
                "first": _office(a),
                "second": _office(b),
                "title": f"{_office(a)} and {_office(b)}",
                "state": _crosstab(by_county.pop(STATE)),
                "counties": [
                    {"county": c, **_crosstab(rows)} for c, rows in sorted(by_county.items())
                ],
            }
        )
    return pairs


def contest_marks(code: str, cvr_dir: Path = CVR_DIR) -> dict:
    """The state's rows: each contest's undervotes, overvotes and write-in marks, highest
    undervote rate first, statewide and federal offices apart from the rest."""
    all_rows = _rows(cvr_dir / code / "contest_marks.csv")
    # Baltimore City's comptroller shares the state comptroller's office name: a
    # comptroller is the state's when it is on more than one county's ballots. (Other top
    # contests can sit in one county: the 8th district is all Montgomery.)
    counties: dict[str, int] = {}
    for r in all_rows:
        if r["county"] != STATE:
            counties[r["contest"]] = counties.get(r["contest"], 0) + 1
    rows = []
    for r in all_rows:
        if r["county"] != STATE:
            continue
        rows.append(
            {
                "contest": r["contest"],
                "name": _contest_name(r["contest"]),
                "office": r["office"],
                "vote_for": _int(r["vote_for"]),
                "cards": _int(r["ballots_with_contest"]),
                "undervoted": _int(r["undervoted_ballots"]),
                "overvoted": _int(r["overvoted_ballots"]),
                "write_ins": _int(r["write_in_marks"]),
                "undervote_pct": 100 * float(r["undervote_rate"]),
                "overvote_pct": 100 * float(r["overvote_rate"]),
                "top": r["office"] in TOP_OFFICES
                and (r["office"] != "Comptroller" or counties.get(r["contest"], 0) > 1),
            }
        )
    rows.sort(key=lambda r: -r["undervote_pct"])
    return {
        "top": [r for r in rows if r["top"]],
        "rest": [r for r in rows if not r["top"]],
    }


def reconciliation(code: str, cvr_dir: Path = CVR_DIR) -> dict:
    """CVR votes against certified votes for each county and contest: how many match, and
    the ones that do not, largest gap first, early exports flagged."""
    rows = _rows(cvr_dir / code / "reconciliation.csv")
    gaps = [
        {"county": r["county"], "contest": r["contest"], "name": _contest_name(r["contest"]),
         "cvr": _int(r["cvr_votes"]), "certified": _int(r["certified_votes"]),
         "difference": _int(r["difference"]),
         "early_export": (code, r["county"]) in EARLY_EXPORTS}
        for r in rows
        if _int(r["difference"]) != 0
    ]  # fmt: skip
    gaps.sort(key=lambda g: -abs(g["difference"]))
    return {"pairs": len(rows), "matched": len(rows) - len(gaps), "gaps": gaps}
