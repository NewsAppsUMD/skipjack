"""The Reports section: the board's Recent Reports page as a directory, and pages for the two
whose numbers Skipjack reads (the 2026 precinct reference and the Schaefer Center wait times).

Every figure is computed here; the templates lay out what these functions return. The bar
charts reuse the rejected-ballot bars' shape (_rejections.html's rate_svg), with their own text.
"""

from __future__ import annotations

import sqlite3
from collections import Counter

from skipjack.pipeline.reports import GROUPS, PAGE_URL
from skipjack.pipeline.reports_data import (
    LEGISLATIVE_CORRECTIONS,
    MISSING_PRECINCTS,
    PLACE_DIFFERENCES,
    WAIT_2014,
    WAIT_2016,
)
from skipjack.web.dates import day_label, month_label

DATA_PAGES = {"precincts": "Precincts and polling places", "wait-times": "Wait times"}
STATE = "Maryland"
# the registration report nearest the workbook (written 2026-05-06), for comparison
REGISTRATION_MONTH = "2026-05"

BAR_W, BAR_LABEL, BAR_TEXT, BAR_TOP = 440, 112, 48, 4
BAR_ROW, BAR_H = 22, 14


def date_label(iso: str) -> str:
    if not iso:
        return "Undated"
    if len(iso) == 7:
        return month_label(iso)
    return day_label(iso)


def available(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute("SELECT 1 FROM reports LIMIT 1").fetchone() is not None
    except sqlite3.OperationalError:  # an older database
        return False


def has_data(conn: sqlite3.Connection, page: str) -> bool:
    table = {"precincts": "report_precincts", "wait-times": "report_wait_times"}[page]
    try:
        return conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None
    except sqlite3.OperationalError:
        return False


def index(conn: sqlite3.Connection) -> dict:
    """The directory: the board's groupings in its order, each report under its heading."""
    cur = conn.execute("SELECT * FROM reports ORDER BY position")
    columns = [d[0] for d in cur.description]
    rows = [dict(zip(columns, r)) for r in cur.fetchall()]
    files = Counter(r["url"] for r in rows)
    shown = {page for page in DATA_PAGES if has_data(conn, page)}
    groups = []
    for name in GROUPS:
        reports = [
            {
                **r,
                "date_label": date_label(r["date"]),
                "shared": files[r["url"]] > 1,
                "data_label": DATA_PAGES.get(r["data"]) if r["data"] in shown else None,
            }
            for r in rows
            if r["report_group"] == name
        ]
        if reports:
            data = list(dict.fromkeys(r["data"] for r in reports if r["data_label"]))
            groups.append(
                {
                    "name": name,
                    "reports": reports,
                    "data": [{"slug": d, "label": DATA_PAGES[d]} for d in data],
                }
            )
    dated = sorted(r["date"] for r in rows if r["date"])
    return {
        "groups": groups,
        "count": len(rows),
        "files": len(files),
        "first": dated[0][:4],
        "last": dated[-1][:4],
        "page_url": PAGE_URL,
        "data_pages": [{"slug": s, "label": DATA_PAGES[s]} for s in DATA_PAGES if s in shown],
    }


def _bars(rows: list[dict], fmt) -> dict:
    """Horizontal bars from zero, one per ``{label, value, title, muted}``, each value printed
    past its bar by fmt: the shape _rejections.html's rate_svg draws."""
    top = max((r["value"] for r in rows), default=1.0) or 1.0
    span = BAR_W - BAR_LABEL - BAR_TEXT
    out = []
    for k, r in enumerate(rows):
        y = BAR_TOP + BAR_ROW * k
        w = round(span * r["value"] / top, 1)
        out.append(
            {
                **r,
                "y": y,
                "w": max(w, 0.5),
                "gap": False,
                "text": fmt(r["value"]),
                "text_x": round(BAR_LABEL + w + 6, 1),
                "text_y": round(y + BAR_H * 0.8, 1),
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


def _source(conn: sqlite3.Connection, slug: str) -> dict:
    row = conn.execute(
        "SELECT title, url, date, author FROM reports WHERE slug = ?", (slug,)
    ).fetchone()
    return {"title": row[0], "url": row[1], "date_label": date_label(row[2]), "author": row[3]}


def precincts(conn: sqlite3.Connection) -> dict | None:
    """Precincts and polling places by county for the 2026 primary."""
    if not has_data(conn, "precincts"):
        return None
    counts = {
        county: {"county": county, "precincts": n, "voters": v}
        for county, n, v in conn.execute(
            "SELECT county, COUNT(*), SUM(voters) FROM report_precincts GROUP BY county"
        )
    }
    for county, places, shared, schools, colleges in conn.execute(
        """SELECT county, COUNT(*), SUM(precincts > 1), SUM(building_type = 'SCHOOL'),
                  SUM(college_nearby) FROM report_polling_places GROUP BY county"""
    ):
        counts[county].update(places=places, shared=shared, schools=schools, colleges=colleges)
    rows = sorted(counts.values(), key=lambda r: r["county"])
    for r in rows:
        r["per_place"] = r["voters"] / r["places"]
        r["schools_share"] = 100 * r["schools"] / r["places"]
        r["note"] = PLACE_DIFFERENCES.get(r["county"])
    state = {
        k: sum(r[k] for r in rows)
        for k in ("precincts", "voters", "places", "shared", "schools", "colleges")
    }
    state["per_place"] = state["voters"] / state["places"]
    state["schools_share"] = 100 * state["schools"] / state["places"]

    ranked = sorted(rows, key=lambda r: r["per_place"], reverse=True)
    chart = _bars(
        [
            {
                "label": r["county"],
                "value": r["per_place"],
                "muted": False,
                "title": (
                    f"{r['county']}: {r['per_place']:,.0f} voters per polling place "
                    f"({r['voters']:,} voters, {r['places']:,} polling places)"
                ),
            }
            for r in ranked
        ]
        + [
            {
                "label": STATE,
                "value": state["per_place"],
                "muted": True,
                "title": f"Maryland: {state['per_place']:,.0f} voters per polling place",
            }
        ],
        lambda v: f"{v:,.0f}",
    )
    buildings = [
        {"type": (t or "Not given").capitalize(), "places": n, "share": 100 * n / state["places"]}
        for t, n in conn.execute(
            """SELECT building_type, COUNT(*) FROM report_polling_places
               GROUP BY building_type ORDER BY COUNT(*) DESC, building_type"""
        )
    ]
    largest = [
        dict(zip(("county", "name", "city", "precincts", "voters"), r))
        for r in conn.execute(
            """SELECT county, name, city, precincts, voters FROM report_polling_places
               ORDER BY voters DESC LIMIT 10"""
        )
    ]
    try:
        registered = conn.execute(
            """SELECT report_date, SUM(active_voters) FROM voter_registration
               WHERE report_date = ? GROUP BY report_date""",
            (REGISTRATION_MONTH,),
        ).fetchone()
    except sqlite3.OperationalError:
        registered = None
    return {
        "rows": rows,
        "state": state,
        "registered": (
            {"month": month_label(registered[0]), "voters": registered[1]} if registered else None
        ),
        "chart": chart,
        "highest": ranked[0],
        "lowest": ranked[-1],
        "buildings": buildings,
        "largest": largest,
        "missing": sorted(MISSING_PRECINCTS),
        "differences": [
            {"county": c, "workbook": w, "pdf": p} for c, (w, p) in PLACE_DIFFERENCES.items()
        ],
        "corrections": len(LEGISLATIVE_CORRECTIONS),
        "source": _source(conn, "precinct-reference"),
        "pdfs": [
            _source(conn, s)
            for s in (
                "precincts-by-county",
                "precincts-by-congressional-district",
                "precincts-by-legislative-district",
            )
        ],
    }


PERIODS = (("early", "Early voting"), ("election_day", "Election Day"))


def _share(v: float) -> str:
    return f"{v:.1f}%"


def wait_times(conn: sqlite3.Connection) -> dict | None:
    """The 2012 and 2014 estimated waits over 30 minutes by county, and 2016's observed times."""
    if not has_data(conn, "wait-times"):
        return None
    cur = conn.execute(
        """SELECT election, county, period, voted, waited_over_30 FROM report_wait_times
           WHERE study = ? AND basis = 'estimated'""",
        (WAIT_2014,),
    )
    est: dict[str, dict] = {}
    for election, county, period, voted, waited in cur:
        est.setdefault(county, {"county": county})[f"{election}_{period}"] = (voted, waited)
    state: dict = {"county": STATE}
    keys = [f"{e}_{p}" for e in ("GG12", "GG14") for p, _ in PERIODS]
    for key in keys:
        state[key] = (
            sum(c[key][0] for c in est.values()),
            sum(c[key][1] for c in est.values()),
        )
    rows = []
    for c in sorted(est.values(), key=lambda c: c["county"]) + [state]:
        rows.append(
            {
                "county": c["county"],
                "state": c is state,
                **{
                    key: {
                        "voted": c[key][0],
                        "waited": c[key][1],
                        "share": 100 * c[key][1] / c[key][0],
                    }
                    for key in keys
                },
            }
        )
    counties = [r for r in rows if not r["state"]]
    totals = rows[-1]
    charts = []
    for period, label in PERIODS:
        key = f"GG12_{period}"
        ranked = sorted(counties, key=lambda r: (-r[key]["share"], r["county"]))
        charts.append(
            {
                "period": period,
                "label": label,
                "plot": _bars(
                    [
                        {
                            "label": r["county"],
                            "value": r[key]["share"],
                            "muted": False,
                            "title": (
                                f"{r['county']}, {label.lower()} 2012: an estimated "
                                f"{r[key]['waited']:,} of {r[key]['voted']:,} voters "
                                f"({_share(r[key]['share'])}) waited more than 30 minutes"
                            ),
                        }
                        for r in ranked
                    ]
                    + [
                        {
                            "label": STATE,
                            "value": totals[key]["share"],
                            "muted": True,
                            "title": f"Maryland, {label.lower()} 2012: {_share(totals[key]['share'])}",
                        }
                    ],
                    _share,
                ),
                "none_2012": sum(1 for r in counties if r[key]["waited"] == 0),
                "top": ranked[0],
                "max_2014": max(counties, key=lambda r: r[f"GG14_{period}"]["share"]),
            }
        )
    observed = [
        dict(zip(("county", "period", "median", "mode", "range"), r))
        for r in conn.execute(
            """SELECT county, period, median_minutes, mode_minutes, range_minutes
               FROM report_wait_times WHERE study = ? ORDER BY period DESC, county""",
            (WAIT_2016,),
        )
    ]
    for o in observed:
        o["period_label"] = dict(PERIODS)[o["period"]]
    return {
        "rows": rows,
        "totals": totals,
        "charts": charts,
        "observed": observed,
        "study_2014": _source(conn, WAIT_2014),
        "study_2016": _source(conn, WAIT_2016),
    }
