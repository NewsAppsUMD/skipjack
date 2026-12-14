"""The Ballots pages: the State Board's cast vote records, read from the committed
aggregates in data/cvr (built by `make cvr`, scripts/cvr/) and the two analyses in
data/cvr/analyses. This module only reads those files: nothing here recomputes a
count, and each page is dated by the provenance.json of the run that wrote it.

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
# Exports from before the count finished, which run short of the certified count
# (data/cvr/README.md); reconciliation() measures by how much.
EARLY_EXPORTS = {("GG22", "Kent"), ("PG24", "Wicomico")}
# Generals whose ballots ran to more than one card, so splitting is measured on card 1.
MULTI_CARD = {"GG22", "GG26"}


# The files each analysis's page reads (ticket_gap, ticket_gap_totals, hogan_trump). The
# page, the hub's card and the static build all go by has_analysis(), so they cannot drift.
ANALYSIS_FILES = {
    "ticket_gap": ("cvr_flows.csv", "statewide.csv"),
    "hogan_trump": ("county.csv", "precinct_bands.csv"),
}


def has_analysis(name: str, analyses_dir: Path | None = None) -> bool:
    """True when every file the analysis's page reads is committed. analyses_dir defaults to
    ANALYSES_DIR as it stands at the call, so a test can point it elsewhere."""
    d = (ANALYSES_DIR if analyses_dir is None else analyses_dir) / name
    return all((d / f).is_file() for f in ANALYSIS_FILES[name])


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


def _office(o: str) -> str:
    return OFFICE_LABELS.get(o, o)


def _contest_name(contest: str) -> str:
    """The contest without the board's code: "Board of Education (1) (500002342)" reads
    "Board of Education (1)". The codes run to 7 digits or more, but for PG24's ballot
    questions ("Question F (80023)"), 5; a seat number is never so long."""
    return re.sub(r" \(\d{5,}\)$", "", contest)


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
                "first_office": a,
                "second_office": b,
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


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _crossing(crosstab: dict) -> dict:
    """The shares of a pair's cards that chose a Democrat for the first office and a
    Republican for the second, and the reverse."""

    def share(a: str, b: str) -> float:
        return sum(c["pct"] or 0 for c in crosstab["cells"] if (c["first"], c["second"]) == (a, b))

    dem_rep, rep_dem = share("DEM", "REP"), share("REP", "DEM")
    return {"total": crosstab["total"], "dem_rep": dem_rep, "rep_dem": rep_dem,
            "crossed": dem_rep + rep_dem}  # fmt: skip


def has_compare(cvr_dir: Path = CVR_DIR) -> bool:
    """Whether two or more generals have split tickets, so split_compare has a page."""
    if not cvr_dir.is_dir():
        return False
    return sum((d / "straight_ticket.csv").is_file() for d in cvr_dir.iterdir()) >= 2


def county_split(code: str, county: str, cvr_dir: Path = CVR_DIR) -> dict | None:
    """One county's split tickets in a general: its card-1 row and the state's, its rank by
    split share among the counties (1 the highest), and for each office pair on its cards the
    share that crossed parties each way, beside the state's. None for a primary or a county
    with no row."""
    t = split_tickets(code, cvr_dir)
    row = next((r for r in t["counties"] if r["county"] == county), None) if t else None
    if row is None:
        return None
    ranked = sorted(t["counties"], key=lambda r: -(r["split_pct"] or 0))
    rank = ranked.index(row) + 1
    pairs = []
    for p in office_pairs(code, cvr_dir):
        mine = next((c for c in p["counties"] if c["county"] == county), None)
        if mine and mine["total"]:
            pairs.append({"title": p["title"], "first": p["first"], "second": p["second"],
                          "first_office": p["first_office"], "second_office": p["second_office"],
                          **_crossing(mine), "state": _crossing(p["state"])})  # fmt: skip
    offices = tuple(sorted({o for p in pairs for o in (p["first_office"], p["second_office"])}))
    e = election(code, cvr_dir)
    return {
        "code": code,
        "slug": code.lower(),
        "year": int(e["election_day"][:4]) if e else None,
        "top": pairs[0]["first"] if pairs else None,
        "compare": has_compare(cvr_dir),  # the comparison page is built
        "one_card": code not in MULTI_CARD,
        "row": row,
        "state": t["state"],
        "rank": rank,
        "rank_label": _ordinal(rank),
        "of": len(t["counties"]),
        "pairs": pairs,
        "early_short": early_shortfall(code, county, offices or None, cvr_dir)
        if row["early_export"]
        else None,
    }


def county_split_history(county: str, cvr_dir: Path = CVR_DIR) -> list[dict]:
    """county_split for every general with records, oldest first."""
    out = [county_split(e["code"], county, cvr_dir) for e in elections(cvr_dir) if e["general"]]
    return [s for s in reversed(out) if s]


# A change smaller than this, in points, reads as no change: the shares print to one place.
FLAT_POINTS = 0.05


def _change(a: float | None, b: float | None) -> dict:
    """One share in two elections and its change in points, with the way it moved: "up",
    "down" or "flat" (under FLAT_POINTS either way, so it prints as 0.0)."""
    if a is None or b is None:
        return {"from": a, "to": b, "change": None, "way": None}
    d = b - a
    way = "flat" if abs(d) < FLAT_POINTS else ("up" if d > 0 else "down")
    return {"from": a, "to": b, "change": d, "way": way}


def _compare_row(county: str, a: dict, b: dict) -> dict:
    return {
        "county": county,
        "early_export": bool(a.get("early_export") or b.get("early_export")),
        **{
            k: _change(a[f"{k}_pct"], b[f"{k}_pct"])
            for k in ("split", "straight_dem", "straight_rep")
        },
    }


def split_compare(cvr_dir: Path = CVR_DIR) -> dict | None:
    """Every ordered pair of generals with split tickets, each county's split and straight
    shares in both and their change: {"elections": oldest first, "pairs": [{"from", "to",
    "state", "counties" (by split change, largest first)}]}. None with fewer than two."""
    gens = [e for e in reversed(elections(cvr_dir)) if e["general"]]
    data = {e["code"]: split_tickets(e["code"], cvr_dir) for e in gens}
    gens = [e for e in gens if data[e["code"]]]
    if len(gens) < 2:
        return None
    for e in gens:
        e["year"] = int(e["election_day"][:4])
        e["one_card"] = e["code"] not in MULTI_CARD
        e["early_exports"] = sorted(c for code, c in EARLY_EXPORTS if code == e["code"])
    pairs = []
    for a in gens:
        for b in gens:
            if a is b:
                continue
            sa, sb = data[a["code"]], data[b["code"]]
            by_b = {r["county"]: r for r in sb["counties"]}
            rows = [
                _compare_row(r["county"], r, by_b[r["county"]])
                for r in sa["counties"]
                if r["county"] in by_b
            ]
            # the largest rise in splitting first; a county missing a share last
            rows.sort(key=lambda r: (r["split"]["change"] is None, -(r["split"]["change"] or 0)))
            pairs.append({
                "from": a,
                "to": b,
                "key": f"{a['slug']}-{b['slug']}",
                "state": _compare_row(STATE, sa["state"], sb["state"]),
                "counties": rows,
            })  # fmt: skip
    return {"elections": gens, "pairs": pairs}


def contest_marks(code: str, cvr_dir: Path = CVR_DIR) -> dict:
    """The state's rows: each contest's undervotes, overvotes and write-in marks, highest
    undervote rate first, statewide and federal offices apart from the rest."""
    all_rows = _rows(cvr_dir / code / "contest_marks.csv")
    # Baltimore City's comptroller shares the state comptroller's office name: a
    # comptroller is the state's when it is on more than one county's ballots. (Other top
    # contests can sit in one county: the 8th district is all Montgomery.) The counties also
    # place a local contest, whose state row alone does not say where it was on the ballot.
    counties: dict[str, list[str]] = {}
    for r in all_rows:
        if r["county"] != STATE:
            counties.setdefault(r["contest"], []).append(r["county"])
    rows = []
    for r in all_rows:
        if r["county"] != STATE:
            continue
        rows.append(
            {
                "contest": r["contest"],
                "name": _contest_name(r["contest"]),
                # a primary's contest carries its party apart from its name ("DEM Comptroller"
                # is the DEM party's "Comptroller")
                "party": r["contest_party"] or None,
                "title": _contest_name(r["contest_name"]) or _contest_name(r["contest"]),
                "counties": sorted(counties.get(r["contest"], [])),
                "office": r["office"],
                "vote_for": _int(r["vote_for"]),
                "cards": _int(r["ballots_with_contest"]),
                "undervoted": _int(r["undervoted_ballots"]),
                "overvoted": _int(r["overvoted_ballots"]),
                "write_ins": _int(r["write_in_marks"]),
                "undervote_pct": 100 * float(r["undervote_rate"]),
                "overvote_pct": 100 * float(r["overvote_rate"]),
                "top": r["office"] in TOP_OFFICES
                and (r["office"] != "Comptroller" or len(counties.get(r["contest"], [])) > 1),
            }
        )
    rows.sort(key=lambda r: -r["undervote_pct"])
    return {
        "top": [r for r in rows if r["top"]],
        "rest": [r for r in rows if not r["top"]],
    }


def top_by_party(rows: list[dict]) -> list[dict]:
    """The top contests in ballot order (office, then district), one group per party: a
    general's one group has party None; a primary's are DEM, then REP, then any other."""
    order = {o: i for i, o in enumerate(TOP_OFFICES)}
    parties: dict[str | None, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (order.get(r["office"], len(order)), r["title"])):
        parties.setdefault(r["party"], []).append(r)
    rank = {"DEM": 0, "REP": 1}
    return [
        {"party": p, "rows": parties[p]}
        for p in sorted(parties, key=lambda p: (rank.get(p or "", 2), p or ""))
    ]


def _short_pct(rows: list[dict]) -> float | None:
    certified = sum(_int(r["certified_votes"]) for r in rows)
    if not certified:
        return None
    return 100 * (1 - sum(_int(r["cvr_votes"]) for r in rows) / certified)


def reconciliation(code: str, cvr_dir: Path = CVR_DIR) -> dict:
    """CVR votes against certified votes for each county and contest: how many match, and
    the ones that do not, largest gap first, early exports flagged. early_range gives each
    early export's shortfall as (least, most) percent short across its contests, since one
    pooled figure would hide how much the contests differ."""
    rows = _rows(cvr_dir / code / "reconciliation.csv")
    early_range = {}
    for code_, county in EARLY_EXPORTS:
        if code_ != code:
            continue
        shorts = [s for r in rows if r["county"] == county if (s := _short_pct([r])) is not None]
        if shorts:
            early_range[county] = (min(shorts), max(shorts))
    gaps = [
        {"county": r["county"], "contest": r["contest"], "name": _contest_name(r["contest"]),
         "cvr": _int(r["cvr_votes"]), "certified": _int(r["certified_votes"]),
         "difference": _int(r["difference"]),
         "early_export": (code, r["county"]) in EARLY_EXPORTS}
        for r in rows
        if _int(r["difference"]) != 0
    ]  # fmt: skip
    gaps.sort(key=lambda g: -abs(g["difference"]))
    return {
        "pairs": len(rows),
        "matched": len(rows) - len(gaps),
        "gaps": gaps,
        "early_range": early_range,
    }


def early_shortfall(
    code: str, county: str, offices: tuple[str, ...] | None = None, cvr_dir: Path | None = None
) -> float | None:
    """How far an early export runs short of the certified count, in percent, over the
    contests of the given offices (reconciliation.csv's office column, e.g. "U.S. Senator"),
    or over all its contests when offices is None. None when the county is not an early
    export, its reconciliation.csv is not committed, or no contest matches. cvr_dir defaults
    to CVR_DIR as it stands at the call, so a test can point it elsewhere."""
    path = (CVR_DIR if cvr_dir is None else cvr_dir) / code / "reconciliation.csv"
    if (code, county) not in EARLY_EXPORTS or not path.is_file():
        return None
    return _short_pct(
        [
            r
            for r in _rows(path)
            if r["county"] == county and (offices is None or r["office"] in offices)
        ]
    )


FLOW_INTS = (
    "cards", "moore", "down_dem", "lead", "minor_voters", "minor_in", "minor_to_rep",
    "minor_skip", "cox_in", "moore_out", "crossover_net", "blank_in", "blank_out", "blank_net",
)  # fmt: skip


def ticket_gap(analyses_dir: Path = ANALYSES_DIR) -> dict:
    """cvr_flows.csv: each Democrat's lead over Moore split ballot by ballot. state[code]
    [contest] and counties[contest] (GG26, A to Z), and the swing from GG22 to GG26 in the
    minor-ticket and crossover parts."""
    state: dict[str, dict] = {}
    counties: dict[str, list[dict]] = {}
    for r in _rows(analyses_dir / "ticket_gap" / "cvr_flows.csv"):
        row = {"county": r["county"], **{k: _int(r[k]) for k in FLOW_INTS}}
        row["minor_share_pct"] = _pct(row["minor_in"], row["lead"]) if row["lead"] > 0 else None
        if r["county"] == STATE:
            state.setdefault(r["election"], {})[r["contest"]] = row
        elif r["election"] == "GG26":
            counties.setdefault(r["contest"], []).append(row)
    for rows in counties.values():
        rows.sort(key=lambda r: r["county"])
    swing = {
        contest: {
            "lead": s26["lead"] - state["GG22"][contest]["lead"],
            "minor": s26["minor_in"] - state["GG22"][contest]["minor_in"],
            "crossover": s26["crossover_net"] - state["GG22"][contest]["crossover_net"],
            "blank": s26["blank_net"] - state["GG22"][contest]["blank_net"],
        }
        for contest, s26 in state["GG26"].items()
    }
    return {"state": state, "counties": counties, "swing": swing}


def _signed(v: str) -> int:
    return int(v.replace(",", "").replace("+", ""))


def ticket_gap_totals(analyses_dir: Path = ANALYSES_DIR) -> dict:
    """statewide.csv: each Democrat's certified lead over Moore from county totals and its
    parts, by election and contest. floor_pct is the least share of the lead the minor
    tickets can supply on net movement ("86% to 100%" gives 86); None when there was no
    lead to explain. minor_parties lists the minor tickets for governor that year, by
    party code ("GRN 48,826, WCP 43,863" gives GRN and WCP)."""
    out: dict[str, dict] = {}
    for r in _rows(analyses_dir / "ticket_gap" / "statewide.csv"):
        floor = re.match(r"(\d+)% to", r["Share minor tickets can explain"])
        out.setdefault(r["Election"], {})[r["Contest"]] = {
            "lead": _signed(r["Dem lead over Dem for governor"]),
            "minor": _signed(r["Minor tickets"]),
            "crossover": _signed(r["Rep for governor less this Rep"]),
            "floor_pct": int(floor[1]) if floor else None,
            "minor_parties": re.findall(r"([A-Z]+) [\d,]+", r["Minor tickets for governor"]),
        }
    return out


HT_SHARES = (
    "harris_voters_for_hogan", "trump_voters_for_hogan", "hogan_voters_from_harris",
    "harris_two_party", "hogan_two_party",
)  # fmt: skip


def _ht_row(r: dict, label: str) -> dict:
    row = {}
    for k, v in r.items():
        if k == label:
            row[k] = v
        elif k in HT_SHARES:
            row[f"{k}_pct"] = 100 * float(v)
        else:
            row[k] = _int(v)
    return row


def hogan_trump(analyses_dir: Path = ANALYSES_DIR) -> dict:
    """county.csv and precinct_bands.csv: who split their 2024 ballots between Trump and
    Hogan. The state row, the counties A to Z, and the precinct bands by Harris's share."""
    d = analyses_dir / "hogan_trump"
    rows = [_ht_row(r, "county") for r in _rows(d / "county.csv")]
    return {
        "state": next(r for r in rows if r["county"] == STATE),
        "counties": sorted((r for r in rows if r["county"] != STATE), key=lambda r: r["county"]),
        "bands": [_ht_row(r, "band") for r in _rows(d / "precinct_bands.csv")],
    }
