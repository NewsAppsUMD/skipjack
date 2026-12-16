"""How each county's votes for the top of the ticket were cast: on Election Day, during early
voting, by mail or on a provisional ballot, in every certified general election.

The figures are the votes for president or governor in results_votes, the board's own split
of each county row by vote type. Votes, not ballots: a voter who skipped the top contest is
not counted, so the shares can differ a little from a turnout report's. The statewide row is
the county rows added up, as on every results page. Unofficial counts are left out: the
board's unofficial pages do not split the votes the same way.

The board renamed its vote-type columns over the years (pipeline/results.py's VOTE_TYPES
lists); METHOD_OF_STEM folds each into one of the four methods. A stem it does not know
raises, so a new label has to be placed here before the pages will build.

The layout follows ``results_trends_plot``: Python computes every coordinate, label and
``<title>``, and templates/_vote_methods.html emits plain inline SVG. Each figure is laid out
three times, for every general and for the presidential or gubernatorial ones alone; the
page shows the first and static/vote_methods.js switches between them.
"""

from __future__ import annotations

import sqlite3

from skipjack.pipeline.results import COUNTY_CODES
from skipjack.web.results import slugify

TOP_OFFICES = {"president": "President - Vice Pres", "governor": "Governor / Lt. Governor"}
METHODS = ("election_day", "early", "mail", "provisional")
METHOD_LABELS = {
    "election_day": "Election Day",
    "early": "Early voting",
    "mail": "Mail",
    "provisional": "Provisional",
}
# the board's vote-type stems, every spelling from 2008 on
METHOD_OF_STEM = {
    "election_night": "election_day",
    "election_day": "election_day",
    "early": "early",
    "early_voting": "early",
    "absentees": "mail",
    "absentees_2": "mail",
    "absentees_3": "mail",
    "by_mail": "mail",
    "by_mail_2": "mail",
    "mail_in_1": "mail",
    "mail_in_2": "mail",
    "provisional": "provisional",
    "prov": "provisional",
}
FILTERS = (
    ("all", "All generals"),
    ("president", "President"),
    ("governor", "Governor"),
)
STATEWIDE = "Maryland"

# the large figure
WIDTH, HEIGHT = 680, 300
LEFT, RIGHT, TOP, BOTTOM = 44, 132, 10, 40
SEGMENT_GAP = 2  # the surface gap between stacked segments
LABEL_MIN_H = 18  # a segment shorter than this carries no share inside it
END_GAP = 14  # the least distance between two end labels
# the large figure on a phone: a bar per election, stacked across, oldest at the top
NARROW_W, NARROW_LEFT, NARROW_RIGHT, NARROW_TOP = 340, 62, 16, 22
NARROW_ROW, NARROW_BAR = 28, 20
LABEL_MIN_W = 28  # a segment narrower than this carries no share inside it
# a small multiple
SMALL_W, SMALL_H, SMALL_TOP, SMALL_BOTTOM = 150, 70, 4, 4


class UnknownVoteType(ValueError):
    pass


def method_of(stem: str) -> str:
    try:
        return METHOD_OF_STEM[stem]
    except KeyError:
        raise UnknownVoteType(
            f"vote type {stem!r} is not placed in vote_methods.METHOD_OF_STEM"
        ) from None


def _race(code: str) -> str:
    return "president" if code.startswith("PG") else "governor"


def load(conn: sqlite3.Connection) -> dict | None:
    """Every certified general's top-contest votes by method, per county and statewide:
    ``{"elections": [{code, year, race}], "places": [{name, slug, rows}]}``, oldest election
    first, Maryland first and then the counties in the board's order. Each row is the
    election's ``{votes: {method: n}, total}``, or None where the county has no row. None when
    no general has a top contest."""
    sql = """
        SELECT c.election, c.county, v.vote_type, SUM(v.votes)
        FROM results_county c JOIN results_votes v ON v.result_id = c.id
        WHERE c.party_file = 'all'
          AND ((c.election LIKE 'PG%' AND c.office = ?) OR (c.election LIKE 'GG%' AND c.office = ?))
        GROUP BY 1, 2, 3
    """
    found: dict[tuple[str, str], dict[str, int]] = {}
    for code, county, stem, votes in conn.execute(
        sql, (TOP_OFFICES["president"], TOP_OFFICES["governor"])
    ):
        cell = found.setdefault((code, county), dict.fromkeys(METHODS, 0))
        cell[method_of(stem)] += votes or 0
    if not found:
        return None
    codes = sorted({code for code, _ in found}, key=lambda c: int(c[2:]))
    elections = [{"code": c, "year": 2000 + int(c[2:]), "race": _race(c)} for c in codes]

    def row(votes: dict[str, int] | None) -> dict | None:
        if votes is None or not sum(votes.values()):
            return None
        return {"votes": votes, "total": sum(votes.values())}

    places = []
    statewide = []
    for code in codes:
        cells = [v for (c, _), v in found.items() if c == code]
        statewide.append(row({m: sum(v[m] for v in cells) for m in METHODS}))
    places.append({"name": STATEWIDE, "slug": None, "rows": statewide})
    for county in COUNTY_CODES.values():
        rows = [row(found.get((code, county))) for code in codes]
        if any(rows):
            places.append({"name": county, "slug": slugify(county), "rows": rows})
    return {"elections": elections, "places": places}


def source_ids(conn: sqlite3.Connection) -> list[str]:
    """The county files behind the figures, oldest election first."""
    rows = conn.execute(
        """SELECT DISTINCT election, source_id FROM results_county
           WHERE party_file = 'all'
             AND ((election LIKE 'PG%' AND office = ?) OR (election LIKE 'GG%' AND office = ?))""",
        (TOP_OFFICES["president"], TOP_OFFICES["governor"]),
    ).fetchall()
    return [sid for _, sid in sorted(rows, key=lambda r: (int(r[0][2:]), r[1]))]


def place(data: dict, slug: str | None) -> dict | None:
    """One place of ``load``'s data: a county by slug, or the state for None."""
    return next((p for p in data["places"] if p["slug"] == slug), None)


def share(row: dict, method: str) -> float:
    return 100 * row["votes"][method] / row["total"]


def method_word(m: str) -> str:
    """A method's label inside a sentence: lower case, but Election Day keeps its capitals
    (AP style)."""
    return METHOD_LABELS[m] if m == "election_day" else METHOD_LABELS[m].lower()


def pct(v: float) -> str:
    """A share as the figures print it: whole numbers, "<1%" for a sliver above zero."""
    if 0 < v < 0.5:
        return "<1%"
    return f"{round(v)}%"


def _selected(elections: list[dict], which: str) -> list[int]:
    return [i for i, e in enumerate(elections) if which == "all" or e["race"] == which]


def _segments(row: dict, y, x: float, w: float, title_head: str, labels: bool) -> list[dict]:
    """The column's stacked segments, Election Day at the bottom. Each is shortened by the
    surface gap (never below half a pixel, so a sliver still shows)."""
    out, acc = [], 0.0
    for m in METHODS:
        s = share(row, m)
        if not row["votes"][m]:
            acc += s
            continue
        top, bottom = y(acc + s), y(acc)
        h = bottom - top
        seg = {
            "method": m,
            "x": round(x, 1),
            "y": round(top, 1),
            "w": round(w, 1),
            "h": round(max(h - SEGMENT_GAP, 0.5), 1),
            # the large figure's titles carry the count; a small multiple's only the share,
            # which keeps the 72 small figures of /results/methods/ light
            "title": (
                f"{title_head}, {method_word(m)}: {pct(s)} "
                f"({row['votes'][m]:,} of {row['total']:,} votes)"
                if labels
                else f"{title_head}, {method_word(m)}: {pct(s)}"
            ),
            "label": None,
        }
        if labels and m != "provisional" and h >= LABEL_MIN_H:
            seg["label"] = {
                "x": round(x + w / 2, 1),
                "y": round(top + h / 2 + 4, 1),
                "text": pct(s),
            }
        out.append(seg)
        acc += s
    return out


def _end_labels(row: dict, y, x: float) -> list[dict]:
    """The last column's methods named beside it, at each segment's middle, pushed down where
    two would collide."""
    out, acc, prev = [], 0.0, None
    for m in METHODS:
        s = share(row, m)
        if row["votes"][m]:
            ly = y(acc + s / 2) + 4
            out.append({"method": m, "y": ly, "text": f"{METHOD_LABELS[m]} {pct(s)}"})
        acc += s
    # the labels run top to bottom in reading order, so space them from the top down
    out.sort(key=lambda lb: lb["y"])
    for lb in out:
        if prev is not None and lb["y"] - prev < END_GAP:
            lb["y"] = prev + END_GAP
        prev = lb["y"]
        lb["y"] = round(lb["y"], 1)
        lb["x"] = round(x, 1)
    return out


def figure(elections: list[dict], p: dict, which: str) -> dict | None:
    """The large figure for one place and filter. None when no selected election has a row."""
    idx = [i for i in _selected(elections, which) if p["rows"][i]]
    if not idx:
        return None
    pw, ph = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM

    def y(v: float) -> float:
        return TOP + ph - ph * v / 100

    step = pw / len(idx)
    w = min(56.0, step * 0.7)
    columns, ticks = [], []
    for j, i in enumerate(idx):
        e, row = elections[i], p["rows"][i]
        cx = LEFT + step * j + step / 2
        head = f"{e['year']} {e['race']}"
        columns.append(_segments(row, y, cx - w / 2, w, head, labels=True))
        ticks.append(
            {
                "x": round(cx, 1),
                "year": e["year"],
                "race": "Pres" if e["race"] == "president" else "Gov",
            }
        )
    last = p["rows"][idx[-1]]
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "left": LEFT,
        "right": WIDTH - RIGHT,
        "y_ticks": [{"y": round(y(v), 1), "label": f"{v}%"} for v in (0, 25, 50, 75, 100)],
        "columns": columns,
        "x_ticks": ticks,
        "end_labels": _end_labels(last, y, LEFT + step * (len(idx) - 1) + step / 2 + w / 2 + 10),
        "year_y": HEIGHT - 22,
        "race_y": HEIGHT - 7,
        "narrow": narrow_figure(elections, p, idx),
    }


def _bar(row: dict, x, y: float, title_head: str) -> list[dict]:
    """One election's bar for the narrow figure, Election Day at the left. Each segment is
    shortened by the surface gap, as in the columns; provisional carries no share."""
    out, acc = [], 0.0
    for m in METHODS:
        s = share(row, m)
        if not row["votes"][m]:
            acc += s
            continue
        left, right = x(acc), x(acc + s)
        w = right - left
        seg = {
            "method": m,
            "x": round(left, 1),
            "y": round(y, 1),
            "w": round(max(w - SEGMENT_GAP, 0.5), 1),
            "h": NARROW_BAR,
            "title": (
                f"{title_head}, {method_word(m)}: {pct(s)} "
                f"({row['votes'][m]:,} of {row['total']:,} votes)"
            ),
            "label": None,
        }
        if m != "provisional" and w >= LABEL_MIN_W:
            seg["label"] = {
                "x": round(left + (w - SEGMENT_GAP) / 2, 1),
                "y": round(y + NARROW_BAR / 2 + 4, 1),
                "text": pct(s),
            }
        out.append(seg)
        acc += s
    return out


def narrow_figure(elections: list[dict], p: dict, idx: list[int]) -> dict:
    """The large figure turned on its side for a phone: a row per election, read down in
    time, each a bar from 0 to 100% of its votes, so every election fits the screen's width
    and the shares stay legible. The legend above names the methods."""
    pw = NARROW_W - NARROW_LEFT - NARROW_RIGHT

    def x(v: float) -> float:
        return NARROW_LEFT + pw * v / 100

    rows = []
    for j, i in enumerate(idx):
        e = elections[i]
        top = NARROW_TOP + NARROW_ROW * j + (NARROW_ROW - NARROW_BAR) / 2
        rows.append(
            {
                "label": f"{e['year']} {'Pres' if e['race'] == 'president' else 'Gov'}",
                "label_y": round(top + NARROW_BAR / 2 + 4, 1),
                "segments": _bar(p["rows"][i], x, top, f"{e['year']} {e['race']}"),
            }
        )
    bottom = NARROW_TOP + NARROW_ROW * len(idx)
    return {
        "width": NARROW_W,
        "height": bottom + 4,
        "label_x": NARROW_LEFT - 8,
        "top": NARROW_TOP - 6,
        "bottom": bottom,
        "x_ticks": [{"x": round(x(v), 1), "label": f"{v}%"} for v in (0, 25, 50, 75, 100)],
        "rows": rows,
    }


# how many points a county's fall in its Election Day share may differ from the state's, over
# the same elections, and still count as moving with the state
SHIFT_CLOSE = 5


def shift_words(county_drop: float, state_drop: float) -> str:
    """A few words on how fast a county moved off Election Day against the state, given each
    one's fall in the Election Day share, in points, over the same elections."""
    if county_drop <= 0 < state_drop:
        return "Election Day voting didn't fall, unlike statewide"
    diff = county_drop - state_drop
    if diff >= SHIFT_CLOSE:
        return "Election Day voting fell faster than statewide"
    if diff <= -SHIFT_CLOSE:
        return "Election Day voting fell slower than statewide"
    return "Election Day voting fell about as fast as statewide"


def small(elections: list[dict], p: dict, which: str, state: dict) -> dict | None:
    """A small multiple for one place and filter: the columns alone, with the Election Day
    share in the first and the last election it shows, the state's in those two, and words
    for how the place's shift compares with the state's."""
    idx = [i for i in _selected(elections, which) if p["rows"][i]]
    if not idx:
        return None
    ph = SMALL_H - SMALL_TOP - SMALL_BOTTOM

    def y(v: float) -> float:
        return SMALL_TOP + ph - ph * v / 100

    step = SMALL_W / len(idx)
    w = step * 0.66
    columns = []
    for j, i in enumerate(idx):
        e = elections[i]
        x = step * j + (step - w) / 2
        columns.append(_segments(p["rows"][i], y, x, w, f"{e['year']} {e['race']}", labels=False))
    first, last = p["rows"][idx[0]], p["rows"][idx[-1]]
    s_first, s_last = state["rows"][idx[0]], state["rows"][idx[-1]]
    drop = share(first, "election_day") - share(last, "election_day")
    state_drop = share(s_first, "election_day") - share(s_last, "election_day")
    return {
        "width": SMALL_W,
        "height": SMALL_H,
        "columns": columns,
        "from_year": elections[idx[0]]["year"],
        "to_year": elections[idx[-1]]["year"],
        "from_share": pct(share(first, "election_day")),
        "to_share": pct(share(last, "election_day")),
        "state_from_share": pct(share(s_first, "election_day")),
        "state_to_share": pct(share(s_last, "election_day")),
        "shift": shift_words(drop, state_drop) if len(idx) > 1 else None,
    }


def table(elections: list[dict], p: dict) -> list[dict]:
    """The figure's table twin: one row per election the place has, newest first."""
    rows = []
    for e, row in zip(elections, p["rows"], strict=True):
        if row is None:
            continue
        rows.append(
            {
                **e,
                "total": row["total"],
                "cells": [{"votes": row["votes"][m], "share": share(row, m)} for m in METHODS],
            }
        )
    return rows[::-1]


def place_figures(data: dict, p: dict) -> dict:
    """A place's large figure under each filter, and its table."""
    return {
        "name": p["name"],
        "slug": p["slug"],
        "variants": [
            {"key": key, "label": label, "plot": figure(data["elections"], p, key)}
            for key, label in FILTERS
        ],
        "table": table(data["elections"], p),
        "methods": [{"key": m, "label": METHOD_LABELS[m]} for m in METHODS],
    }


# --- where counties differ from the state ------------------------------------------------

# A county "differs" when at least this many points of its votes would have to change method
# for its mix to match the state's (the gap, rounded as printed).
GAP_THRESHOLD = 10
# the average gap runs over the elections with every method, from Maryland's first early voting
AVERAGE_FROM = 2010
# the dot chart
DIFF_LABEL_X, DIFF_GAP_X, DIFF_LEFT, DIFF_RIGHT = 136, 172, 196, 664
DIFF_TOP, DIFF_ROW, DIFF_BOTTOM = 40, 22, 8
DIFF_STEP = 5  # the axis ticks, in points
MINUS = "−"


def gap(row: dict, state_row: dict) -> float:
    """The share of a county's votes that would have to change method for its mix to match
    the state's: half the summed absolute differences in share, 0 to 100."""
    return sum(abs(share(row, m) - share(state_row, m)) for m in METHODS) / 2


def signed(v: float) -> str:
    """Whole points with a sign: "+17", "−6", "0"."""
    r = round(v)
    if r > 0:
        return f"+{r}"
    if r < 0:
        return f"{MINUS}{-r}"
    return "0"


def points(v: float) -> str:
    """Whole points, unsigned: "1 point", "17 points"."""
    r = abs(round(v))
    return f"{r} point" if r == 1 else f"{r} points"


def _difference_rows(data: dict, i: int) -> list[dict]:
    """Each county's gap and per-method difference from the state in election ``i``, the
    largest gap first (then by name)."""
    elections, state = data["elections"], data["places"][0]
    s_row = state["rows"][i]
    averaged = [
        j for j, e in enumerate(elections) if e["year"] >= AVERAGE_FROM and state["rows"][j]
    ]
    rows = []
    for p in data["places"][1:]:
        row = p["rows"][i]
        if row is None:
            continue
        gaps = [gap(p["rows"][j], state["rows"][j]) for j in averaged if p["rows"][j]]
        g = gap(row, s_row)
        rows.append(
            {
                "name": p["name"],
                "slug": p["slug"],
                "gap": g,
                "gap_text": str(round(g)),
                "differs": round(g) >= GAP_THRESHOLD,
                "average": sum(gaps) / len(gaps) if gaps else None,
                "methods": [
                    {
                        "method": m,
                        "share": share(row, m),
                        "state": share(s_row, m),
                        "diff": share(row, m) - share(s_row, m),
                    }
                    for m in METHODS
                ],
            }
        )
    rows.sort(key=lambda r: (-round(r["gap"]), -r["gap"], r["name"]))
    return rows


def _lead(e: dict, rows: list[dict]) -> str:
    """One sentence on the county furthest from the state and how many differ."""
    top = rows[0]
    big = max(top["methods"], key=lambda d: abs(d["diff"]))
    direction = "more" if big["diff"] > 0 else "fewer"
    how = {
        "election_day": "on Election Day",
        "early": "during early voting",
        "mail": "by mail",
        "provisional": "on provisional ballots",
    }[big["method"]]
    n = sum(r["differs"] for r in rows)
    count = (
        "No county differed"
        if n == 0
        else ("One county differed" if n == 1 else f"{n} counties differed")
    )
    return (
        f"In {e['year']}, {top['name']} was furthest from the state's mix: "
        f"{points(big['diff'])} {direction} of its votes were cast {how}. "
        f"{count} from the state by {GAP_THRESHOLD} points or more."
    )


def _difference_plot(e: dict, rows: list[dict], scale: float) -> dict:
    """The dot chart: a row per county, a dot per method at its share minus the state's."""
    height = DIFF_TOP + DIFF_ROW * len(rows) + DIFF_BOTTOM
    mid = (DIFF_LEFT + DIFF_RIGHT) / 2
    half = (DIFF_RIGHT - DIFF_LEFT) / 2

    def x(v: float) -> float:
        return round(mid + half * v / scale, 1)

    ticks = []
    v = -scale
    while v <= scale:
        ticks.append({"x": x(v), "label": signed(v) if v else "0", "zero": v == 0})
        v += DIFF_STEP
    out = []
    for k, r in enumerate(rows):
        cy = DIFF_TOP + DIFF_ROW * k + DIFF_ROW / 2
        dots = []
        for d in r["methods"]:
            dots.append(
                {
                    "method": d["method"],
                    "x": x(d["diff"]),
                    "title": (
                        f"{r['name']}, {e['year']}: {method_word(d['method'])} "
                        f"{d['share']:.1f}% (state {d['state']:.1f}%)"
                    ),
                }
            )
        # the larger differences drawn last, on top
        dots.sort(key=lambda d: abs(mid - d["x"]))
        out.append(
            {
                "name": r["name"],
                "slug": r["slug"],
                "gap": r["gap_text"],
                "differs": r["differs"],
                "y": round(cy, 1),
                "band_y": round(cy - DIFF_ROW / 2, 1),
                "dots": dots,
            }
        )
    return {
        "width": WIDTH,
        "height": height,
        "label_x": DIFF_LABEL_X,
        "gap_x": DIFF_GAP_X,
        "left": DIFF_LEFT,
        "right": DIFF_RIGHT,
        "mid": round(mid, 1),
        "top": DIFF_TOP,
        "bottom": height - DIFF_BOTTOM,
        "row_h": DIFF_ROW,
        "ticks": ticks,
        "rows": out,
    }


def differences(data: dict) -> dict:
    """The "where counties differ" section: per election, newest first, the lead, the dot
    chart and its table. Every election's chart shares one scale, so switching between them
    does not rescale the axis."""
    per = [(i, e, _difference_rows(data, i)) for i, e in enumerate(data["elections"])]
    per = [(i, e, rows) for i, e, rows in per if rows]
    widest = max(abs(d["diff"]) for _, _, rows in per for r in rows for d in r["methods"])
    scale = max(DIFF_STEP, DIFF_STEP * -(-widest // DIFF_STEP))
    elections = []
    for _, e, rows in reversed(per):
        elections.append(
            {
                **e,
                "key": e["code"].lower(),
                "label": f"{e['year']} {e['race']}",
                "lead": _lead(e, rows),
                "plot": _difference_plot(e, rows, scale),
                "rows": [
                    {
                        **r,
                        "diffs": [signed(d["diff"]) for d in r["methods"]],
                        "average_text": None if r["average"] is None else str(round(r["average"])),
                    }
                    for r in rows
                ],
            }
        )
    return {
        "elections": elections,
        "threshold": GAP_THRESHOLD,
        "average_from": AVERAGE_FROM,
        "methods": [{"key": m, "label": METHOD_LABELS[m]} for m in METHODS],
    }


def page(conn: sqlite3.Connection) -> dict | None:
    """Everything /results/methods/ shows: the state's figure and table, where the counties
    differ from it, and a small multiple per county under each filter. None without any
    certified general."""
    data = load(conn)
    if data is None:
        return None
    state = place(data, None)
    differ = differences(data)
    smalls = [
        {
            "name": p["name"],
            "slug": p["slug"],
            "variants": [
                {"key": key, "plot": small(data["elections"], p, key, state)} for key, _ in FILTERS
            ],
        }
        for p in data["places"]
        if p["slug"] is not None  # the state has the large figure
    ]
    return {
        "elections": data["elections"],
        "state": place_figures(data, state),
        "differ": differ,
        "latest_year": differ["elections"][0]["year"],
        "smalls": smalls,
        "shift_close": SHIFT_CLOSE,
        "filters": FILTERS,
        "methods": [{"key": m, "label": METHOD_LABELS[m]} for m in METHODS],
        "first_year": data["elections"][0]["year"],
        "last_year": data["elections"][-1]["year"],
    }


def county_figures(conn: sqlite3.Connection, county_slug: str) -> dict | None:
    """A county's figure and table for its results-over-time page, or None."""
    data = load(conn)
    if data is None:
        return None
    p = place(data, county_slug)
    if p is None:
        return None
    return {**place_figures(data, p), "filters": FILTERS}
