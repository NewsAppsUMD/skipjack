"""Rejected mail-in and provisional ballots across elections, statewide and by county.

The figures are the State Board's certified "mail-in voting" and "provisional voting"
reports, as the turnout pipeline parsed them into turnout_counts: per county, mail ballots
received and rejected, and provisional ballots cast, accepted in full, accepted in part and
rejected. Each election's latest snapshot of each report is read, as on its turnout page.
Statewide figures are the counties added up. The board prints why ballots were rejected for
the state only, so the reasons are statewide; REASON_GROUPS folds each printed label into a
group that keeps its meaning from one election to the next, and a label it does not know
raises, so a new election's reasons have to be placed before the page will build.

The layout follows ``vote_methods``: Python computes every coordinate, label and ``<title>``;
templates/_rejections.html emits plain inline SVG with a table twin under each figure. Every
figure is laid out once per filter (generals, primaries, every election); the page shows the
first and static/vote_methods.js switches between them.
"""

from __future__ import annotations

import re
import sqlite3

from skipjack.pipeline.results import COUNTY_CODES
from skipjack.web.results import slugify

MAIL, PROVISIONAL = "mail-voting", "provisional"
FAMILIES = (MAIL, PROVISIONAL)
FAMILY_LABELS = {MAIL: "mail-in ballots", PROVISIONAL: "provisional ballots"}
# the measure each family's rejection rate is taken against
BASE = {MAIL: "received", PROVISIONAL: "cast"}
BASE_WORD = {MAIL: "received", PROVISIONAL: "cast"}
FILTERS = (
    ("general", "Generals"),
    ("primary", "Primaries"),
    ("all", "All elections"),
)
STATEWIDE = "Maryland"
PLURAL = {"general": "generals", "primary": "primaries", "all": "elections"}
# a county-election with fewer ballots than this is drawn muted and left out of the words
# comparing a county with the state: a handful of rejections swings its rate too far
SMALL_BASE = 50
# a county's rate within this fraction of the state's counts as about the same
CLOSE = 0.25

# --- the reasons -------------------------------------------------------------------------

# Each group, in the order the figures stack them; the label names it on the page.
REASON_ORDER = {
    MAIL: (
        ("late", "Arrived late"),
        ("signature", "No signature"),
        ("board", "Board action"),
        ("mark", "Ballot or envelope problem"),
        ("id", "ID not received or not sufficient"),
        ("voted", "Voted another ballot"),
        ("eligible", "No application or not eligible"),
    ),
    PROVISIONAL: (
        ("not_registered", "Not registered"),
        ("not_eligible", "Not eligible for a provisional ballot"),
        ("wrong_party", "Wrong party's primary ballot"),
        ("already_voted", "Already voted"),
        ("id", "ID or proof of residency"),
        ("application", "Application unsigned or incomplete"),
        ("envelope", "Ballot or envelope problem"),
        ("other", "Other"),
    ),
}
# The printed labels, normalized by ``reason_key``: the number the board prints before a
# provisional reason is dropped (it renumbered them: 2018's "15 - Proof of residency..." is
# later "16 - ..."), and "absentee" reads as "mail-in" (the board's word until 2020).
REASON_GROUPS = {
    MAIL: {
        "late for election": "late",
        "no signature": "signature",
        "board action": "board",
        "identifying mark on ballot": "mark",
        "used agent and ballot envelope not sealed": "mark",
        "returned by fax/email": "mark",
        "identification of dl# or ss# was not timely received": "id",
        "identification was received but did not satisfy the identification requirements": "id",
        "voted more than one ballot": "voted",
        "surrendered mail-in ballot at polls": "voted",
        "original state mail-in ballot received (fwab rejected)": "voted",
        "no mail-in ballot application": "eligible",
        "not registered voter": "eligible",
        "voter cancelled": "eligible",
        # 2010-2016's wordings
        "used agent & ballot envelope not sealed": "mark",
        "identifying mark on the ballot": "mark",
        "voter deceased": "eligible",
        "voter is convicted felon": "eligible",
        "not a registered voter": "eligible",
        "id was received but did not satisfy requirements": "id",
        "id or dl# or ss# was not timely received": "id",
        "identification was received but did not satisfy the identification": "id",
        "original state mail-in ballot received (fwab only)": "voted",
        "voted ballot returned by fax or email": "mark",
        "voted wrong ballot style (fwab & primary election only)": "mark",
    },
    PROVISIONAL: {
        "applicant is not registered to vote": "not_registered",
        "applicant not eligible to receive a provisional ballot": "not_eligible",
        "applicant is not 18 years old by the general election": "not_eligible",
        "applicant voted the wrong party primary ballot": "wrong_party",
        "applicant returned a voted mail-in ballot or already voted": "already_voted",
        "no signature on application": "application",
        "incomplete information was provided on the application": "application",
        "identification or dl# or ss# was not timely received": "id",
        "dl# or ss# was received but was not verified": "id",
        "identification was received but did not satisfy the identification requirements": "id",
        "proof of residency was not timely received": "id",
        "proof of residency was timely received but did not satisfy the requirements": "id",
        "no provisional ballot or more than one provisional ballot in envelope": "envelope",
        "identifying mark on the ballot": "envelope",
        "no evidence to support voting unit malfunction": "other",
        "other rejection": "other",
        # 2010-2016's wordings
        "not registered to vote": "not_registered",
        "not eligible to receive provisional ballot": "not_eligible",
        "voter will not be 18 by general election": "not_eligible",
        "underage": "not_eligible",
        "voted wrong primary ballot": "wrong_party",
        "voted mail-in or already voted": "already_voted",
        "incomplete information on application": "application",
        "id or dl# or ss# not timely received": "id",
        "dl# or ss# received but not verified": "id",
        "id received but not acceptable": "id",
        "proof of residency was received but did not satisfy the requirements": "id",
        "no ballot or more than one ballot": "envelope",
        "identifying mark on ballot": "envelope",
        "no evidence to support unit malfunction": "other",
        "identity challenge upheld": "other",
        "identity challenge was upheld": "other",
        "order extending voting hours invalidated": "other",
    },
}


class UnknownReason(ValueError):
    pass


# the number before a reason, after a hyphen, an en dash or the 2012 sheets' Unicode hyphen
_CODE = re.compile(r"^\s*\d+\s*[-\u2010\u2013\u2014]\s*")
# "GP26 Other Rejection": the board's catch-all, printed under the election it was added in
_ELECTION_PREFIX = re.compile(r"^[GP][GP]\d\d\s+", re.IGNORECASE)


def reason_key(label: str) -> str:
    """A printed reason as REASON_GROUPS keys it."""
    key = _ELECTION_PREFIX.sub("", _CODE.sub("", label)).strip().lower()
    return re.sub(r"\babsentee\b", "mail-in", re.sub(r"\s+", " ", key))


def reason_group(family: str, label: str) -> str:
    try:
        return REASON_GROUPS[family][reason_key(label)]
    except KeyError:
        raise UnknownReason(
            f"{family} rejection reason {label!r} is not placed in rejections.REASON_GROUPS"
        ) from None


# --- loading -----------------------------------------------------------------------------


def _kind(code: str) -> str:
    return "general" if code[1] == "G" else "primary"


def _order(code: str) -> tuple[int, int]:
    """Oldest first: by year, a primary before that year's general."""
    return (int(code[2:]), 0 if _kind(code) == "primary" else 1)


def _latest(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """The latest snapshot of each family of each election."""
    return {
        (e, f): a
        for e, f, a in conn.execute(
            f"""SELECT election, family, MAX(as_of) FROM turnout_counts
                WHERE family IN ({",".join("?" * len(FAMILIES))}) GROUP BY 1, 2""",
            FAMILIES,
        )
    }


def _row(family: str, m: dict[str, int] | None) -> dict | None:
    if not m:
        return None
    base = m.get(BASE[family], 0)
    if not base:
        return None
    row = {
        "rejected": m.get("rejected", 0),
        "base": base,
        "rate": 100 * m.get("rejected", 0) / base,
        "small": base < SMALL_BASE,
    }
    if family == PROVISIONAL:
        row["full"] = m.get("accepted-in-full", 0)
        row["part"] = m.get("accepted-in-part", 0)
    return row


def _add(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {k: a.get(k, 0) + b.get(k, 0) for k in a.keys() | b.keys()}


def load(conn: sqlite3.Connection) -> dict | None:
    """Every election's rejections, per county and statewide:
    ``{"elections": [{code, year, kind, label}], "places": [{name, slug, mail-voting: [row],
    provisional: [row]}], "reasons": {family: [{group: n} | None]}}``, oldest election first,
    Maryland first and then the counties in the board's order. Each row is
    ``{rejected, base, rate, small}`` (provisional rows add ``full`` and ``part``), or None
    where the report has no such row. None when no election has either report."""
    latest = _latest(conn)
    if not latest:
        return None
    cells: dict[tuple[str, str, str], dict[str, int]] = {}
    reasons: dict[tuple[str, str], dict[str, int]] = {}
    for (code, family), as_of in latest.items():
        for county, category, measure, value in conn.execute(
            """SELECT county, category, measure, SUM(value) FROM turnout_counts
               WHERE election = ? AND family = ? AND as_of = ? AND geography = 'county'
                 AND district = '' AND party = 'ALL'
               GROUP BY 1, 2, 3""",
            (code, family, as_of),
        ):
            if county and category == "ALL":
                cells.setdefault((code, family, county), {})[measure] = value or 0
            elif not county and category != "ALL" and measure == "rejected":
                g = reason_group(family, category)
                cell = reasons.setdefault((code, family), {})
                cell[g] = cell.get(g, 0) + (value or 0)
    codes = sorted({code for code, _ in latest}, key=_order)
    elections = [
        {
            "code": c,
            "year": 2000 + int(c[2:]),
            "kind": _kind(c),
            "label": f"{2000 + int(c[2:])} {_kind(c)}",
        }
        for c in codes
    ]
    state: dict[str, list] = {}
    for f in FAMILIES:
        rows = []
        for c in codes:
            total: dict[str, int] = {}
            for (code, fam, _), m in cells.items():
                if code == c and fam == f:
                    total = _add(total, m)
            rows.append(_row(f, total))
        state[f] = rows
    places = [{"name": STATEWIDE, "slug": None, **state}]
    for county in COUNTY_CODES.values():
        p = {f: [_row(f, cells.get((c, f, county))) for c in codes] for f in FAMILIES}
        if any(r for f in FAMILIES for r in p[f]):
            places.append({"name": county, "slug": slugify(county), **p})
    return {
        "elections": elections,
        "places": places,
        "reasons": {f: [reasons.get((c, f)) for c in codes] for f in FAMILIES},
    }


def sources(conn: sqlite3.Connection, only: str | None = None) -> list[dict]:
    """The report behind each election's figures, oldest first: ``{label, url}``; with
    ``only``, one family's."""
    latest = _latest(conn)
    out = []
    for (code, family), as_of in sorted(
        latest.items(), key=lambda kv: (_order(kv[0][0]), kv[0][1])
    ):
        if only and family != only:
            continue
        for (url,) in conn.execute(
            """SELECT DISTINCT source_url FROM turnout_sources
               WHERE election = ? AND family = ? AND as_of = ? ORDER BY 1""",
            (code, family, as_of),
        ):
            word = "mail-in" if family == MAIL else "provisional"
            out.append({"label": f"{2000 + int(code[2:])} {_kind(code)}, {word}", "url": url})
    return out


def place(data: dict, slug: str | None) -> dict | None:
    return next((p for p in data["places"] if p["slug"] == slug), None)


def rate_text(v: float) -> str:
    """A rejection rate as the page prints it: two decimals under 1%, one above."""
    return f"{v:.2f}%" if v < 0.995 else f"{v:.1f}%"


def _selected(elections: list[dict], which: str) -> list[int]:
    return [i for i, e in enumerate(elections) if which == "all" or e["kind"] == which]


# --- the statewide figures ---------------------------------------------------------------


# the rate bars: narrow enough that a phone shows them near full size
BAR_W, BAR_LABEL, BAR_TEXT, BAR_TOP = 440, 104, 52, 4
BAR_ROW, BAR_H = 24, 16


def rate_plot(rows: list[dict]) -> dict:
    """Horizontal bars from zero, one per ``{label, rate, title, muted}``, each rate printed
    past its bar. A muted row is the state's, drawn gray beside the county's."""
    top = max((r["rate"] for r in rows if r["rate"] is not None), default=1.0) or 1.0
    span = BAR_W - BAR_LABEL - BAR_TEXT
    out = []
    for k, r in enumerate(rows):
        y = BAR_TOP + BAR_ROW * k
        if r["rate"] is None:  # the election's other report is on file, but not this one
            out.append(
                {**r, "y": y, "w": 0, "text": "No report on file", "gap": True,
                 "text_x": BAR_LABEL + 6, "text_y": round(y + BAR_H * 0.75, 1)}
            )  # fmt: skip
            continue
        w = round(span * r["rate"] / top, 1)
        out.append(
            {
                **r,
                "y": y,
                "w": max(w, 0.5),
                "gap": False,
                "text": rate_text(r["rate"]),
                "text_x": round(BAR_LABEL + w + 6, 1),
                "text_y": round(y + BAR_H * 0.75, 1),
            }
        )
    return {
        "width": BAR_W,
        "height": BAR_TOP * 2 + BAR_ROW * len(rows) - (BAR_ROW - BAR_H),
        "x0": BAR_LABEL,
        "label_x": BAR_LABEL - 8,
        "bar": BAR_H,
        "rows": out,
    }


def rate_bars(elections: list[dict], rows: list, family: str, which: str) -> dict | None:
    """The state's rejection rate, a bar per election, oldest at the top. An election whose
    other report is on file but not this one keeps its row, marked as a gap."""
    picked = [
        {
            "label": elections[i]["label"],
            "rate": rows[i]["rate"] if rows[i] else None,
            "muted": False,
            "title": (
                f"{elections[i]['label']}: {rate_text(rows[i]['rate'])} "
                f"({rows[i]['rejected']:,} of {rows[i]['base']:,} {BASE_WORD[family]})"
                if rows[i]
                else f"{elections[i]['label']}: no report on file"
            ),
        }
        for i in _selected(elections, which)
    ]
    return rate_plot(picked) if any(r["rate"] is not None for r in picked) else None


# the stacked bars: a row per election, a bar across from 0 to 100%
STACK_W, STACK_LABEL, STACK_RIGHT, STACK_TOP = 440, 96, 12, 22
STACK_ROW, STACK_BAR = 30, 20
SEGMENT_GAP = 2
LABEL_MIN_W = 30  # a segment narrower than this carries no share inside it


def pct(v: float) -> str:
    if 0 < v < 0.5:
        return "<1%"
    return f"{round(v)}%"


def stacked(rows: list[tuple[str, list[tuple[str, str, int]]]], noun: str) -> dict:
    """Horizontal 100% bars: ``rows`` is ``[(label, [(key, name, count)])]``, the segments
    left to right. A segment with no count is skipped; each is shortened by the surface gap."""
    pw = STACK_W - STACK_LABEL - STACK_RIGHT

    def x(v: float) -> float:
        return STACK_LABEL + pw * v / 100

    out = []
    for j, (label, parts) in enumerate(rows):
        total = sum(n for _, _, n in parts)
        top = STACK_TOP + STACK_ROW * j + (STACK_ROW - STACK_BAR) / 2
        segs, acc = [], 0.0
        for key, name, n in parts:
            if not n:
                continue
            s = 100 * n / total
            left, w = x(acc), pw * s / 100
            segs.append(
                {
                    "key": key,
                    "x": round(left, 1),
                    "y": round(top, 1),
                    "w": round(max(w - SEGMENT_GAP, 0.5), 1),
                    "h": STACK_BAR,
                    "title": f"{label}, {name.lower()}: {pct(s)} ({n:,} of {total:,} {noun})",
                    "label": (
                        {
                            "x": round(left + (w - SEGMENT_GAP) / 2, 1),
                            "y": round(top + STACK_BAR / 2 + 4, 1),
                            "text": pct(s),
                        }
                        if w >= LABEL_MIN_W
                        else None
                    ),
                }
            )
            acc += s
        out.append({"label": label, "label_y": round(top + STACK_BAR / 2 + 4, 1), "segments": segs})
    bottom = STACK_TOP + STACK_ROW * len(rows)
    return {
        "width": STACK_W,
        "height": bottom + 4,
        "label_x": STACK_LABEL - 8,
        "top": STACK_TOP - 6,
        "bottom": bottom,
        "x_ticks": [{"x": round(x(v), 1), "label": f"{v}%"} for v in (0, 25, 50, 75, 100)],
        "rows": out,
    }


DISPOSITIONS = (
    ("full", "Accepted in full"),
    ("part", "Accepted in part"),
    ("rejected", "Rejected"),
)


def dispositions(elections: list[dict], rows: list, which: str) -> dict | None:
    """What became of the state's provisional ballots, a bar per election."""
    idx = [i for i in _selected(elections, which) if rows[i]]
    if not idx:
        return None
    return stacked(
        [(elections[i]["label"], [(k, name, rows[i][k]) for k, name in DISPOSITIONS]) for i in idx],
        "provisional ballots",
    )


def reason_bars(elections: list[dict], reasons: list, family: str, which: str) -> dict | None:
    """Why the state's ballots were rejected: a bar per election, split by reason group."""
    idx = [i for i in _selected(elections, which) if reasons[i]]
    if not idx:
        return None
    return stacked(
        [
            (
                elections[i]["label"],
                [(g, name, reasons[i].get(g, 0)) for g, name in REASON_ORDER[family]],
            )
            for i in idx
        ],
        f"rejected {FAMILY_LABELS[family]}",
    )


def reason_table(elections: list[dict], reasons: list, family: str) -> list[dict]:
    """The reasons' table twin, newest first: each group's count and share of the rejections."""
    out = []
    for e, r in zip(elections, reasons, strict=True):
        if not r:
            continue
        total = sum(r.values())
        out.append(
            {
                **e,
                "total": total,
                "cells": [
                    {"n": r.get(g, 0), "share": 100 * r.get(g, 0) / total}
                    for g, _ in REASON_ORDER[family]
                ],
            }
        )
    return out[::-1]


def reason_members(family: str) -> list[dict]:
    """Which printed reasons make up each group, for the page's notes."""
    return [
        {
            "label": name,
            "printed": sorted(k for k, v in REASON_GROUPS[family].items() if v == g),
        }
        for g, name in REASON_ORDER[family]
    ]


# --- a county against the state ----------------------------------------------------------


def compare_words(pairs: list[tuple[float, float]], noun: str = "elections") -> str | None:
    """How a county's rejection rate compares with the state's over a run of elections, given
    ``(county rate, state rate)`` for each: an election counts as more or less often when
    the county's rate is at least CLOSE (a quarter) above or below the state's."""
    n = len(pairs)
    if not n:
        return None
    hi = sum(c >= s * (1 + CLOSE) for c, s in pairs)
    lo = sum(c <= s * (1 - CLOSE) for c, s in pairs)
    if n == 1:
        return (
            "Rejected more often than statewide"
            if hi
            else "Rejected less often than statewide"
            if lo
            else "Rejected about as often as statewide"
        )
    if hi and lo:
        return f"Rejected more often than statewide in {hi} of {n} {noun}, less often in {lo}"
    if hi:
        return f"Rejected more often than statewide in {hi} of {n} {noun}"
    if lo:
        return f"Rejected less often than statewide in {lo} of {n} {noun}"
    return "Rejected about as often as statewide"


def _pairs(p: dict, state: dict, family: str, idx: list[int]) -> list[tuple[float, float]]:
    return [
        (p[family][i]["rate"], state[family][i]["rate"])
        for i in idx
        if p[family][i] and not p[family][i]["small"] and state[family][i]
    ]


# a small multiple: a column per election, the state's rate a tick across it
SMALL_W, SMALL_H, SMALL_TOP = 150, 64, 4


def small(data: dict, p: dict, family: str, which: str) -> dict | None:
    """A county's rate per election against the state's, on the county's own scale: the
    rates fell so far after 2018 that a scale shared by every county would flatten the rest.
    The dot charts compare the counties on one scale."""
    elections, state = data["elections"], data["places"][0]
    idx = [i for i in _selected(elections, which) if p[family][i]]
    if not idx:
        return None
    scale = (
        max(
            [p[family][i]["rate"] for i in idx]
            + [state[family][i]["rate"] for i in idx if state[family][i]]
        )
        or 1.0
    )
    ph = SMALL_H - SMALL_TOP

    def y(v: float) -> float:
        return SMALL_TOP + ph - ph * v / scale

    step = SMALL_W / len(idx)
    w = step * 0.6
    cols = []
    for j, i in enumerate(idx):
        r, s = p[family][i], state[family][i]
        x = step * j + (step - w) / 2
        top = y(r["rate"])
        cols.append(
            {
                "x": round(x, 1),
                "y": round(top, 1),
                "w": round(w, 1),
                "h": round(max(SMALL_H - top, 0.5), 1),
                "small": r["small"],
                "state_y": round(y(s["rate"]), 1) if s else None,
                "tick_x1": round(x - 2, 1),
                "tick_x2": round(x + w + 2, 1),
                "title": (
                    f"{elections[i]['label']}: {rate_text(r['rate'])} "
                    f"({r['rejected']:,} of {r['base']:,})"
                    + (f"; statewide {rate_text(s['rate'])}" if s else "")
                ),
            }
        )
    return {
        "width": SMALL_W,
        "height": SMALL_H,
        "columns": cols,
        "words": compare_words(_pairs(p, state, family, idx)),
    }


# the dot chart of every county in one election
DOT_W, DOT_LABEL_X, DOT_LEFT, DOT_RIGHT = 440, 112, 124, 424
DOT_TOP, DOT_ROW, DOT_BOTTOM = 30, 20, 8


def _nice(v: float) -> float:
    for step in (0.5, 1, 2, 5, 10, 20, 25, 50):
        if v <= step * 5:
            return step * -(-v // step) if v else step
    return 100.0


def _ticks(top: float) -> list[float]:
    for step in (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 25):
        if top / step <= 6:
            n = int(round(top / step))
            return [round(step * k, 2) for k in range(n + 1)]
    return [0, top]


def cutoffs(state_rate: float) -> dict:
    """The rates at which a county counts as rejecting more or less often than the state:
    CLOSE (a quarter) above or below the state's rate, as the page prints them."""
    return {
        "state": rate_text(state_rate),
        "hi": rate_text(state_rate * (1 + CLOSE)),
        "lo": rate_text(state_rate * (1 - CLOSE)),
    }


def example(data: dict, family: str) -> dict | None:
    """The cutoffs in the latest general with the family's report, to show what "a quarter
    above or below" means: ``{label, state, hi, lo}``."""
    state = data["places"][0][family]
    for e, r in zip(reversed(data["elections"]), reversed(state), strict=True):
        if r and e["kind"] == "general":
            return {"label": e["label"], **cutoffs(r["rate"])}
    return None


def county_dots(data: dict, family: str, i: int, top: float) -> dict | None:
    """Every county's rejection rate in election ``i``, highest first, with the state's as a
    line down the chart. Counties with too few ballots to compare are drawn hollow."""
    e, state = data["elections"][i], data["places"][0][family][i]
    rows = [(p, p[family][i]) for p in data["places"][1:] if p[family][i]]
    if not rows or not state:
        return None
    rows.sort(key=lambda pr: (-pr[1]["rate"], pr[0]["name"]))

    def x(v: float) -> float:
        return round(DOT_LEFT + (DOT_RIGHT - DOT_LEFT) * min(v, top) / top, 1)

    height = DOT_TOP + DOT_ROW * len(rows) + DOT_BOTTOM
    out = []
    for k, (p, r) in enumerate(rows):
        cy = DOT_TOP + DOT_ROW * k + DOT_ROW / 2
        if r["small"]:
            side = "small"
        elif r["rate"] >= state["rate"] * (1 + CLOSE):
            side = "above"
        elif r["rate"] <= state["rate"] * (1 - CLOSE):
            side = "below"
        else:
            side = "close"
        out.append(
            {
                "name": p["name"],
                "slug": p["slug"],
                "y": round(cy, 1),
                "x": x(r["rate"]),
                "side": side,
                "rate": r["rate"],
                "rate_text": rate_text(r["rate"]),
                "rejected": r["rejected"],
                "base": r["base"],
                "title": (
                    f"{p['name']}, {e['label']}: {rate_text(r['rate'])} "
                    f"({r['rejected']:,} of {r['base']:,} {BASE_WORD[family]})"
                ),
            }
        )
    return {
        "width": DOT_W,
        "height": height,
        "label_x": DOT_LABEL_X,
        "left": DOT_LEFT,
        "right": DOT_RIGHT,
        "top": DOT_TOP,
        "bottom": height - DOT_BOTTOM,
        "state_x": x(state["rate"]),
        "state_text": f"Statewide {rate_text(state['rate'])}",
        "cut": cutoffs(state["rate"]),
        "ticks": [{"x": x(v), "label": f"{v:g}%"} for v in _ticks(top)],
        "rows": out,
    }


def _lead(e: dict, family: str, plot: dict) -> str:
    noun = FAMILY_LABELS[family]
    rows = [r for r in plot["rows"] if r["side"] != "small"]
    top = rows[0] if rows else plot["rows"][0]
    above = sum(r["side"] == "above" for r in plot["rows"])
    below = sum(r["side"] == "below" for r in plot["rows"])
    many = lambda n: "One county" if n == 1 else f"{n} counties"  # noqa: E731
    cut = plot["cut"]
    return (
        f"In the {e['label']}, {top['name']} rejected the largest share of its {noun}, "
        f"{top['rate_text']} ({top['rejected']:,} of {top['base']:,}), against "
        f"{plot['state_text'].removeprefix('Statewide ')} statewide. "
        f"{many(above) if above else 'No county'} rejected {cut['hi']} or more, a quarter "
        f"above the state's share; {many(below).lower() if below else 'none'} rejected "
        f"{cut['lo']} or less, a quarter below."
    )


def differences(data: dict, family: str) -> list[dict]:
    """Every election's dot chart for one family, newest first, each on its own scale: the
    rates moved too far between elections for one scale to serve them all. A county with too
    few ballots to compare does not set the scale; its dot stops at the edge."""
    out = []
    for i, e in enumerate(data["elections"]):
        rates = [
            p[family][i]["rate"]
            for p in data["places"]
            if p[family][i] and not p[family][i]["small"]
        ]
        top = _nice(max(rates, default=1.0))
        plot = county_dots(data, family, i, top)
        if plot is None:
            continue
        out.append(
            {
                **e,
                "key": f"{family}-{e['code'].lower()}",
                "lead": _lead(e, family, plot),
                "plot": plot,
            }
        )
    return out[::-1]


# --- the page ----------------------------------------------------------------------------


def headline(data: dict, family: str, which: str = "general") -> str | None:
    """One sentence on how the state's rate moved from the first election to the last of a
    kind; None for every election together, which mixes primaries with generals."""
    if which == "all":
        return None
    rows = data["places"][0][family]
    idx = [i for i in _selected(data["elections"], which) if rows[i]]
    if len(idx) < 2:
        return None
    a, b = rows[idx[0]], rows[idx[-1]]
    ea, eb = data["elections"][idx[0]], data["elections"][idx[-1]]
    if b["rate"] >= a["rate"] * (1 + CLOSE):
        move = "rose"
    elif b["rate"] <= a["rate"] * (1 - CLOSE):
        move = "fell"
    else:
        move = "held about steady"
    noun = FAMILY_LABELS[family]
    return (
        f"The share of {noun} rejected {move} across the {PLURAL[which]} on file: "
        f"{rate_text(a['rate'])} in {ea['year']} ({a['rejected']:,} of {a['base']:,} "
        f"{BASE_WORD[family]}), {rate_text(b['rate'])} in {eb['year']} "
        f"({b['rejected']:,} of {b['base']:,})."
    )


def table(elections: list[dict], rows: list, state_rows: list | None = None) -> list[dict]:
    """A rates table, newest first; with ``state_rows``, the state's rate beside each."""
    out = []
    for i, (e, r) in enumerate(zip(elections, rows, strict=True)):
        if not r:
            continue
        s = state_rows[i] if state_rows else None
        out.append(
            {
                **e,
                **r,
                "rate_text": rate_text(r["rate"]),
                "state_text": rate_text(s["rate"]) if s else None,
            }
        )
    return out[::-1]


def family_section(data: dict, family: str) -> dict:
    elections, state = data["elections"], data["places"][0]
    return {
        "family": family,
        "noun": FAMILY_LABELS[family],
        "base_word": BASE_WORD[family],
        "example": example(data, family),
        "rates": [
            {
                "key": k,
                "label": label,
                "plot": rate_bars(elections, state[family], family, k),
                "headline": headline(data, family, k),
            }
            for k, label in FILTERS
        ],
        "table": table(elections, state[family]),
        "dispositions": (
            [
                {"key": k, "label": label, "plot": dispositions(elections, state[family], k)}
                for k, label in FILTERS
            ]
            if family == PROVISIONAL
            else None
        ),
        "disposition_keys": [{"key": k, "label": n} for k, n in DISPOSITIONS],
        "reasons": [
            {
                "key": k,
                "label": label,
                "plot": reason_bars(elections, data["reasons"][family], family, k),
            }
            for k, label in FILTERS
        ],
        "reason_keys": [{"key": g, "label": n} for g, n in REASON_ORDER[family]],
        "reason_table": reason_table(elections, data["reasons"][family], family),
        "reason_members": reason_members(family),
        "differ": differences(data, family),
        "smalls": [
            {
                "name": p["name"],
                "slug": p["slug"],
                "variants": [{"key": k, "plot": small(data, p, family, k)} for k, _ in FILTERS],
            }
            for p in data["places"][1:]
        ],
    }


# each family's address under /turnout/rejections/
SLUGS = {MAIL: "mail", PROVISIONAL: "provisional"}
FAMILY_OF = {v: k for k, v in SLUGS.items()}


def _has(data: dict, family: str) -> bool:
    return any(data["places"][0][family])


def _link(family: str) -> dict:
    return {"family": family, "slug": SLUGS[family], "noun": FAMILY_LABELS[family]}


def landing(conn: sqlite3.Connection) -> dict | None:
    """What /turnout/rejections/ shows: for each family on file, the state's rate in the
    generals and its headline, linking to the family's own page. None when no election has
    either report."""
    data = load(conn)
    if data is None:
        return None
    elections, state = data["elections"], data["places"][0]
    families = [
        {
            **_link(f),
            "base_word": BASE_WORD[f],
            "plot": rate_bars(elections, state[f], f, "general"),
            "headline": headline(data, f, "general"),
        }
        for f in FAMILIES
        if _has(data, f)
    ]
    if not families:
        return None
    return {"elections": elections, "families": families, "small_base": SMALL_BASE}


def family_page(conn: sqlite3.Connection, slug: str) -> dict | None:
    """Everything /turnout/rejections/<slug>/ shows. None for an unknown slug or a family
    with no report on file."""
    family = FAMILY_OF.get(slug)
    data = load(conn) if family else None
    if data is None or not _has(data, family):
        return None
    return {
        "elections": data["elections"],
        "filters": FILTERS,
        "f": family_section(data, family),
        "others": [_link(o) for o in FAMILIES if o != family and _has(data, o)],
        "small_base": SMALL_BASE,
        "close": round(CLOSE * 100),
    }


def slugs(conn: sqlite3.Connection) -> list[str]:
    """The family pages that exist, for the static build."""
    data = load(conn)
    return [] if data is None else [SLUGS[f] for f in FAMILIES if _has(data, f)]


def county_figures(conn: sqlite3.Connection, county_slug: str) -> dict | None:
    """A county's rates against the state's, per family and filter, for its results-over-time
    page; None without data for it."""
    data = load(conn)
    if data is None:
        return None
    p = place(data, county_slug)
    if p is None:
        return None
    elections, state = data["elections"], data["places"][0]
    families = []
    for f in FAMILIES:
        variants = []
        for k, label in FILTERS:
            idx = [i for i in _selected(elections, k) if p[f][i] and state[f][i]]
            rows = [
                {
                    "label": elections[i]["label"] if where is p else "statewide",
                    "rate": where[f][i]["rate"],
                    "muted": where is state,
                    "title": (
                        f"{elections[i]['label']}, {where['name']}: "
                        f"{rate_text(where[f][i]['rate'])} ({where[f][i]['rejected']:,} of "
                        f"{where[f][i]['base']:,} {BASE_WORD[f]})"
                    ),
                }
                for i in idx
                for where in (p, state)
            ]
            variants.append(
                {
                    "key": k,
                    "label": label,
                    "plot": rate_plot(rows) if rows else None,
                    "words": compare_words(_pairs(p, state, f, idx)),
                }
            )
        families.append(
            {
                "family": f,
                "noun": FAMILY_LABELS[f],
                "base_word": BASE_WORD[f],
                "variants": variants,
                "table": table(elections, p[f], state[f]),
            }
        )
    return {
        "name": p["name"],
        "slug": p["slug"],
        "filters": FILTERS,
        "families": families,
        "example": example(data, MAIL),
    }
