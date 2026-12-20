"""The /results/ section: county-level results from the State Board's results CSVs.

Route order matters: ``/county/``, ``/county/{county_slug}/`` (a county's results over
time, ``results_trends``), ``/methods/`` (votes by how they were cast, ``vote_methods``)
and ``/ballots/...`` (the cast vote records, ``cvr``) are registered before ``/{slug}/``,
since ``_code`` 404s a slug that is not an election; and ``/{slug}/county/...`` before ``/{slug}/{contest_slug}/`` so the
county pages are never read as a contest. No contest slug can be "county" either (they all
end in a party-file suffix, see ``results.contest_slug``).
``/{slug}/county/{county_slug}/precincts/`` is a county's results by precinct (a fixed last
segment, three segments in all, so it never meets ``/{slug}/{contest_slug}/``).
"""

from __future__ import annotations

import re
import sqlite3

from fastapi import APIRouter, HTTPException, Request

from skipjack.pipeline.results import COUNTY_CODES, RESULTS_ELECTIONS
from skipjack.web import results as qr
from skipjack.web import results_trends, results_trends_plot
from skipjack.web import results_unofficial as qu
from skipjack.web import cvr, cvr_plot, incumbents, rejections, statewide_csv, ticket, vote_methods
from skipjack.web.db import get_db
from skipjack.web.maps import (
    harris_hogan_map,
    question_map,
    results_map,
    split_ticket_map,
    trends_shift_map,
)

router = APIRouter(prefix="/results")

_SOURCE_ID = re.compile(r"-county-(\d\d)-(\w+)$")
_UNOFFICIAL_SOURCE_ID = re.compile(r"_by_county_(\d+)$")
_SOURCE_ELECTION = re.compile(r"^sbe-results-(?:unofficial-)?([A-Z]{2}\d{2})-")


def _code(conn: sqlite3.Connection, slug: str) -> str:
    """The election code for a slug, or a 404 when it has no results rows."""
    code = next((e["code"] for e in qu.site_elections(conn) if e["slug"] == slug), None)
    if code is None:
        raise HTTPException(status_code=404)
    return code


def _election_label(sid: str) -> str | None:
    """The short name of the election a source id belongs to ("2018 general"), or None."""
    m = _SOURCE_ELECTION.match(sid)
    e = RESULTS_ELECTIONS.get(m.group(1)) if m else None
    return f"{e.year} {e.kind}" if e else None


def source_links(
    conn: sqlite3.Connection, source_ids: list[str], with_election: bool = False
) -> list[dict]:
    """The SBE CSV behind each source id, labelled by county and party file, in input order;
    with ``with_election``, as a page spanning elections needs, the election leads the label
    ("2018 general, Montgomery, Democratic")."""
    ids = list(dict.fromkeys(source_ids))
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    urls = dict(
        conn.execute(
            f"SELECT source_id, source_url FROM sources WHERE source_id IN ({marks})", ids
        ).fetchall()
    )
    links = []
    for sid in ids:
        if sid not in urls:
            continue
        label = sid
        if m := _UNOFFICIAL_SOURCE_ID.search(sid):
            label = COUNTY_CODES.get(f"{int(m.group(1)):02d}", sid)
        elif m := _SOURCE_ID.search(sid):
            county = COUNTY_CODES.get(m.group(1), m.group(1))
            party = qr.PARTY_LABELS.get(m.group(2), "")
            label = f"{county}, {party}" if party else county
        if with_election and (election := _election_label(sid)):
            label = f"{election}, {label}"
        links.append({"label": label, "url": urls[sid]})
    return links


def _queries(code: str):
    """The query module for an election: the unofficial count while it is live, else the
    certified results."""
    return qu if qu.is_unofficial(code) else qr


def _page_context(conn: sqlite3.Connection, code: str) -> dict:
    """What every results page needs besides its own figures: where the numbers come from and,
    for an election being counted, the unofficial banner's facts."""
    if qu.is_unofficial(code):
        unofficial = qu.unofficial_context(conn, code)
        return {
            "unofficial": unofficial,
            "data_page": unofficial["board_url"] if unofficial else "",
        }
    return {"unofficial": None, "data_page": RESULTS_ELECTIONS[code].base_url}


def _trends_context(conn: sqlite3.Connection, elections: list[dict]) -> dict:
    """The page context for a page spanning several elections: the unofficial banner's facts
    when one of them is being counted, else the latest certified election's data page."""
    live = next((e for e in elections if e["unofficial"]), None)
    if live is not None:
        return _page_context(conn, live["code"])
    certified = [e for e in elections if not e["unofficial"]]
    data_page = RESULTS_ELECTIONS[certified[-1]["code"]].base_url if certified else ""
    return {"unofficial": None, "data_page": data_page}


def _election_sources(conn: sqlite3.Connection, code: str) -> list[dict]:
    if qu.is_unofficial(code):
        return source_links(conn, qu.election_source_ids(conn, code))
    ids = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT source_id FROM results_county WHERE election = ? ORDER BY source_id",
            (code,),
        )
    ]
    return source_links(conn, ids)


def mail_pair(vote_types: list[dict]) -> tuple[str, str] | None:
    """Labels of the two mail columns when an election's files have two (Mail-In Ballot 1 and
    2, By Mail and By Mail 2), else None. The one place the pages decide to explain them."""
    by_stem = {v["stem"]: v["label"] for v in vote_types}
    for first, second in (("mail_in_1", "mail_in_2"), ("by_mail", "by_mail_2")):
        if first in by_stem and second in by_stem:
            return by_stem[first], by_stem[second]
    return None


def _hub_marked(groups: list[dict], unofficial: bool) -> bool:
    """Whether the election page shows an incumbent's mark: its statewide and congressional
    cards list every candidate, its district lists only the winners (or leaders so far)."""
    for g in groups:
        for c in g["contests"]:
            if g["scope"] in ("statewide", "congress"):
                shown = c["candidates"]
            else:
                shown = (
                    c.get("ahead", [])
                    if unofficial
                    else [x for x in c["candidates"] if x["winner"]]
                )
            if any(x.get("incumbent") for x in shown):
                return True
    return False


def _render(request: Request, template: str, context: dict):
    return request.app.state.templates.TemplateResponse(request, template, context)


_TOP_OFFICES = ("President", "Governor")
_PARTY_SHORT = {"DEM": "Dem.", "REP": "Rep."}


def _featured(conn: sqlite3.Connection, elections: list[dict]) -> dict | None:
    """The results front's lead: the newest election and, as a quick reference, the two
    leading tickets' shares in its top statewide contest (president or governor when the
    ballot has one, else its first statewide contest; never a retention question)."""
    if not elections:
        return None
    election = elections[0]
    hub = _queries(election["code"]).hub(conn, election["code"])
    statewide = next((g for g in hub["groups"] if g["scope"] == "statewide"), None) if hub else None
    contests = [c for c in statewide["contests"] if not c["has_against"]] if statewide else []
    top = next(
        (c for c in contests if c["office"].startswith(_TOP_OFFICES)),
        contests[0] if contests else None,
    )
    contest = None
    if top is not None:
        named = [c for c in top["candidates"] if not c["write_in"] and c["share"] is not None]
        contest = {
            "slug": top["slug"],
            "title": top["title"],
            "tickets": [
                {
                    "name": c["name"],
                    "party": _PARTY_SHORT.get(c["party"], c["party"] or ""),
                    "css": {"DEM": "dem", "REP": "rep"}.get(c["party"], "other"),
                    "share": c["share"],
                }
                for c in named[:2]
            ],
        }
        if not contest["tickets"]:
            contest = None
    return {"election": election, "contest": contest}


@router.get("/")
async def index(request: Request):
    with get_db() as conn:
        elections = qu.site_elections(conn)
        featured = _featured(conn, elections)
    years: dict[int, dict] = {}
    for e in elections:  # newest first already
        years.setdefault(e["year"], {"year": e["year"], "primary": None, "general": None})
        years[e["year"]][e["kind"]] = e
    certified = [e for e in elections if not e.get("unofficial")]
    data_page = RESULTS_ELECTIONS[certified[0]["code"]].base_url if certified else ""
    return _render(
        request,
        "results_index.html",
        {"years": list(years.values()), "featured": featured, "data_page": data_page},
    )


@router.get("/county/")
async def trends_index(request: Request):
    with get_db() as conn:
        rows = results_trends.counties_index(conn)
        latest = [
            {"code": r["latest"]["election"], "unofficial": r["latest"]["unofficial"]}
            for r in rows
            if r["latest"]
        ]
        context = _trends_context(conn, latest)
    return _render(
        request,
        "results_county_trends_index.html",
        {
            "rows": rows,
            "county_maps": [trends_shift_map(rows)],
            "bars": results_trends_plot.shift_bars(rows),
            **context,
        },
    )


@router.get("/methods/")
async def methods(request: Request):
    with get_db() as conn:
        page = vote_methods.page(conn)
        if page is None:
            raise HTTPException(status_code=404)
        sources = source_links(conn, vote_methods.source_ids(conn), with_election=True)
        data_page = RESULTS_ELECTIONS[page["elections"][-1]["code"]].base_url
    return _render(
        request,
        "results_methods.html",
        {"page": page, "sources": sources, "data_page": data_page, "unofficial": None},
    )


# The Ballots pages show this many of an election's other contests by undervote rate; the
# rest (several hundred local contests) are in its contest_marks.csv.
BALLOTS_REST_SHOWN = 25
_PAIR_CHOICES = {"undervote": "no choice", "overvote": "overvoted", "write-in": "write-in"}


def _analyses() -> dict:
    """The two analyses for the hub, each None when its files are not committed."""
    return {
        "gap": cvr.ticket_gap(cvr.ANALYSES_DIR)["state"]["GG26"]
        if cvr.has_analysis("ticket_gap")
        else None,
        "ht": cvr.hogan_trump(cvr.ANALYSES_DIR)["state"]
        if cvr.has_analysis("hogan_trump")
        else None,
    }


@router.get("/ballots/")
async def ballots(request: Request):
    """The cast vote records hub. Declared before /{slug}/ so "ballots" is never read as an
    election."""
    elections = cvr.elections()
    if not elections:
        raise HTTPException(status_code=404)
    for e in elections:
        e["split"] = cvr.split_tickets(e["code"]) if e["general"] else None
    return _render(
        request,
        "results_ballots_index.html",
        {"elections": elections, "compare": cvr.split_compare() is not None, **_analyses()},
    )


# The Democrat and the Republican in each down-ballot contest of the ticket gap analysis
# (docs/ticket-gap-2026.md); Moore and Cox ran for governor both years.
TICKET_GAP_NAMES = {
    "GG26": {"Attorney General": ("Brown", "Rutledge"), "Comptroller": ("Lierman", "Dunn")},
    "GG22": {"Attorney General": ("Brown", "Peroutka"), "Comptroller": ("Lierman", "Glassman")},
}
# Each candidate's name at first mention, as the certified results give it
# (data/results/<E>/county/), without middle names and suffixes.
TICKET_GAP_FULL_NAMES = {
    "GG26": {
        "Moore": "Wes Moore", "Cox": "Dan Cox", "Brown": "Anthony Brown",
        "Lierman": "Brooke Lierman", "Rutledge": "James Rutledge", "Dunn": "Sonya Dunn",
    },
    "GG22": {"Peroutka": "Michael Peroutka", "Glassman": "Barry Glassman"},
}  # fmt: skip
# The offices of the contests each analysis reads, as reconciliation.csv names them: an
# early export's shortfall on the page is measured over these.
TICKET_GAP_OFFICES = ("Governor / Lt. Governor", "Attorney General", "Comptroller")
HOGAN_TRUMP_OFFICES = ("President - Vice Pres", "U.S. Senator")
_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def _tickets(parties: list[str]) -> dict:
    """A year's minor tickets for governor: their number in words, their party names."""
    names = [qr.party_name(p) for p in parties]
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return {"count": _COUNT_WORDS.get(len(names), str(len(names))), "names": joined}


def _analysis_files(name: str) -> list[str]:
    return sorted(f.name for f in (cvr.ANALYSES_DIR / name).glob("*.csv"))


def _signed(v: float) -> str:
    return f"{v:+,}"


def _by_county(rows: list[dict]) -> dict:
    """A contest's counties, A to Z, with those where the minor tickets supply part of the
    lead (share 0-100%), the lowest and highest of them, and those where they supply more
    than all of it."""
    part = [r for r in rows if r["minor_share_pct"] is not None and r["minor_share_pct"] <= 100]
    by_share = sorted(part, key=lambda r: r["minor_share_pct"])
    return {
        "rows": rows,
        "part": part,
        "lo": by_share[0] if by_share else None,
        "hi": by_share[-1] if by_share else None,
        "over": [
            r for r in rows if r["minor_share_pct"] is not None and r["minor_share_pct"] > 100
        ],
    }


@router.get("/ballots/compare/")
async def ballots_compare(request: Request):
    """County split and straight tickets in two generals, the reader's pick. Every ordered
    pair is drawn; split_compare.js shows one. Declared before /ballots/{code}/."""
    data = cvr.split_compare()
    if data is None:
        raise HTTPException(status_code=404)
    first, last = data["elections"][0], data["elections"][-1]
    default = f"{first['slug']}-{last['slug']}"  # the oldest general to the newest
    # the default pair leads the page, so it is also what a reader without the script sees first
    data["pairs"].sort(key=lambda p: p["key"] != default)
    return _render(request, "results_ballots_compare.html", {**data, "default": default})


@router.get("/ballots/ticket-gap-2026/")
async def ballots_ticket_gap(request: Request):
    """The ticket gap analysis. Declared before /ballots/{code}/, which would 404 it."""
    if not cvr.has_analysis("ticket_gap"):
        raise HTTPException(status_code=404)
    t = cvr.ticket_gap(cvr.ANALYSES_DIR)
    totals = cvr.ticket_gap_totals(cvr.ANALYSES_DIR)
    s = t["state"]["GG26"]["Attorney General"]
    brown, rutledge = TICKET_GAP_NAMES["GG26"]["Attorney General"]
    plot = cvr_plot.bars(
        [
            (f"Green and WCP voters for {brown}", s["minor_in"]),
            (f"Cox voters who chose {brown}", s["cox_in"]),
            (f"Moore voters who chose {rutledge}", -s["moore_out"]),
            (f"No governor choice, then {brown}", s["blank_in"]),
            ("Moore, then no choice", -s["blank_out"]),
        ],
        fmt=_signed,
    )
    t26, t22 = totals["GG26"], totals.get("GG22")
    totals_swing = (
        {
            k: t26["Attorney General"][k] - t22["Attorney General"][k]
            for k in ("lead", "minor", "crossover")
        }
        if t22
        else None
    )
    contests = list(t["state"]["GG26"])
    return _render(
        request,
        "results_ballots_ticket_gap.html",
        {
            "t": t,
            "s": s,
            "plot": plot,
            "names": TICKET_GAP_NAMES,
            "full": {**TICKET_GAP_FULL_NAMES["GG22"], **TICKET_GAP_FULL_NAMES["GG26"]},
            "tickets": {
                "GG26": _tickets(t26["Attorney General"]["minor_parties"]),
                "GG22": _tickets(t22["Attorney General"]["minor_parties"]) if t22 else None,
            },
            "contests": contests,
            "by_county": {c: _by_county(t["counties"][c]) for c in contests},
            "totals_ag": t26["Attorney General"],
            "totals_co": t26.get("Comptroller"),
            "totals_swing": totals_swing,
            "floor": t26["Attorney General"]["floor_pct"],
            "kent_short": cvr.early_shortfall("GG22", "Kent", TICKET_GAP_OFFICES),
            "files": _analysis_files("ticket_gap"),
        },
    )


def _band_floor(band: str) -> int:
    """A precinct band's lowest Harris share: "under 30%" is 0, "30-40%" 30."""
    m = re.match(r"(\d+)", band)
    return int(m[1]) if m else 0


@router.get("/ballots/hogan-trump-2024/")
async def ballots_hogan_trump(request: Request):
    """The Hogan-Trump analysis. Declared before /ballots/{code}/, which would 404 it."""
    if not cvr.has_analysis("hogan_trump"):
        raise HTTPException(status_code=404)
    h = cvr.hogan_trump(cvr.ANALYSES_DIR)
    s = h["state"]
    lead = cvr_plot.bars(
        [
            ("Harris voters who chose Hogan", s["harris_hogan"]),
            ("Other tickets' voters for Hogan", s["minor_hogan"]),
            ("President blank, then Hogan", s["blank_hogan"]),
            ("Trump voters not for Hogan", -s["trump_not_hogan"]),
        ],
        fmt=_signed,
    )
    bands = cvr_plot.bars(
        [(b["band"], b["harris_voters_for_hogan_pct"]) for b in h["bands"]],
        fmt=lambda v: f"{v:.1f}%",
    )
    shares = [b["harris_voters_for_hogan_pct"] for b in h["bands"]]
    top3 = sorted(h["counties"], key=lambda c: -c["harris_hogan"])[:3]
    return _render(
        request,
        "results_ballots_hogan_trump.html",
        {
            "h": h,
            "s": s,
            "lead": lead,
            "bands": bands,
            "falling": all(a > b for a, b in zip(shares, shares[1:])),
            "top_band": max(h["bands"], key=lambda b: b["harris_voters_for_hogan_pct"]),
            "carried": [b for b in h["bands"] if _band_floor(b["band"]) >= 50],
            "top3": top3,
            "precincts": sum(b["precincts"] for b in h["bands"]),
            "map": harris_hogan_map(h["counties"]),
            "wicomico_short": cvr.early_shortfall("PG24", "Wicomico", HOGAN_TRUMP_OFFICES),
            "files": _analysis_files("hogan_trump"),
        },
    )


@router.get("/ballots/{code}/")
async def ballots_election(request: Request, code: str):
    """One election's cast vote record aggregates. The analyses' pages above are declared
    before this one, or their slugs would be read as codes."""
    e = cvr.election(code.upper())
    if e is None or code != code.lower():
        raise HTTPException(status_code=404)
    split = cvr.split_tickets(e["code"])
    pairs = cvr.office_pairs(e["code"])
    marks = cvr.contest_marks(e["code"])
    choices = {
        c for p in pairs for cell in p["state"]["cells"] for c in (cell["first"], cell["second"])
    }
    files = sorted(f.name for f in (cvr.CVR_DIR / e["code"]).glob("*.csv"))
    rest_left = marks["rest"][BALLOTS_REST_SHOWN:]
    recon = cvr.reconciliation(e["code"])
    return _render(
        request,
        "results_ballots_election.html",
        {
            "e": e,
            "split": split,
            "split_map": split_ticket_map(split) if split else None,
            "compare": split is not None and cvr.split_compare() is not None,
            "pairs": pairs,
            "choice_labels": {c: _PAIR_CHOICES.get(c) or qr.party_name(c) for c in sorted(choices)},
            "marks": marks,
            "top_groups": cvr.top_by_party(marks["top"]),
            "rest_shown": marks["rest"][:BALLOTS_REST_SHOWN],
            "rest_left": len(rest_left),
            "rest_left_one_county": sum(len(c["counties"]) == 1 for c in rest_left),
            "recon": recon,  # the split note's early-export shortfalls
            # a pair in every county needs no count of counties in its note
            "n_counties": len(COUNTY_CODES),
            "files": files,
        },
    )


# a county's results over time: an overview and the pages under it, in the page menu's order
COUNTY_PARTS = (
    ("", "Overview"),
    ("offices", "Offices"),
    ("voting", "How people voted"),
    ("primaries", "Primaries"),
)


def _county_cards(trends: dict, methods: dict | None) -> dict[str, str]:
    """A line for each page under a county's overview, from figures the overview has already
    loaded; a page with nothing to say gets no line."""
    out: dict[str, str] = {}
    counts = {lv["level"]: len(lv["offices"]) for lv in trends["levels"]}
    if sum(counts.values()):
        out["offices"] = (
            f"{sum(counts.values())} offices on its general ballots since "
            f"{trends['generals'][0]['year']}: {counts.get('federal', 0)} federal, "
            f"{counts.get('state', 0)} state and {counts.get('county', 0)} local."
        )
    if methods and methods["table"]:
        row = methods["table"][0]
        shares = ", ".join(
            f"{round(c['share'])}% {word}"
            for c, word in zip(row["cells"], ("on Election Day", "early", "by mail"), strict=False)
        )
        out["voting"] = f"In the {row['year']} general, {shares}."
    latest = next(
        (
            (e, pe)
            for e, pe in zip(
                reversed(trends["primaries"]),
                reversed(trends["summary"]["primary_electorate"]),
                strict=True,
            )
            if pe and pe.get("dem") and pe.get("rep")
        ),
        None,
    )
    if latest:
        e, pe = latest
        out["primaries"] = (
            f"In the {e['year']} primary, {pe['dem']['total']:,} voted on the Democratic "
            f"ballot and {pe['rep']['total']:,} on the Republican: "
            f"{pe['dem_share_of_two']:.1f}% Democratic."
        )
    return out


def _primary_parties(trends: dict) -> list[str]:
    """The party files with a primary contest in the county, for the primaries page's menu."""
    found = {
        pf
        for level in trends["levels"]
        for s in level["offices"]
        for pf, points in s["primary"].items()
        if any(points)
    }
    return [pf for pf in ("dem", "rep", "non") if pf in found]


def _county_trends_page(request: Request, county_slug: str, part: str):
    """One page of a county's results over time. Each loads only the figures it shows; the
    overview also loads the vote methods, for its line about them."""
    with get_db() as conn:
        trends = results_trends.county_trends(conn, county_slug)
        if trends is None:
            raise HTTPException(status_code=404)
        sources = source_links(conn, trends["source_ids"], with_election=True)
        context = _trends_context(conn, trends["generals"])
        methods = rejected = None
        if part in ("", "voting"):
            methods = vote_methods.county_figures(conn, county_slug)
        if part == "voting":
            rejected = rejections.county_figures(conn, county_slug)
    if part == "voting" and not (methods or rejected):
        raise HTTPException(status_code=404)
    split = split_plot = None
    if part == "offices":
        split = cvr.county_split_history(trends["county"])
        split_plot = (
            cvr_plot.bars(
                [(f"{s['year']}: {where}", row["split_pct"])
                 for s in split
                 for where, row in ((trends["county"], s["row"]), (cvr.STATE, s["state"]))],
                lambda v: f"{v:.1f}%",
                muted=lambda label: label.endswith(cvr.STATE),
            )
            if split
            else None
        )  # fmt: skip
    home = f"/results/county/{county_slug}/"
    return _render(
        request,
        f"results_county_{part or 'overview'}.html",
        {
            "trends": trends,
            "plots": results_trends_plot.county_plots(trends),
            "sources": sources,
            "methods": methods,
            "rejected": rejected,
            "split": split,
            "split_plot": split_plot,
            "part": part,
            "part_label": dict(COUNTY_PARTS)[part],
            "cards": _county_cards(trends, methods) if not part else {},
            "primary_parties": _primary_parties(trends),
            "parts": [
                {"key": k, "label": label, "href": home + (f"{k}/" if k else "")}
                for k, label in COUNTY_PARTS
            ],
            # the ballot grid's offices are on the offices page
            "series_base": "" if part == "offices" else f"{home}offices/",
            **context,
        },
    )


@router.get("/county/{county_slug}/")
async def trends_county(request: Request, county_slug: str):
    return _county_trends_page(request, county_slug, "")


@router.get("/county/{county_slug}/{part}/")
async def trends_county_part(request: Request, county_slug: str, part: str):
    if part not in {k for k, _ in COUNTY_PARTS if k}:
        raise HTTPException(status_code=404)
    return _county_trends_page(request, county_slug, part)


@router.get("/{slug}/")
async def election(request: Request, slug: str):
    with get_db() as conn:
        code = _code(conn, slug)
        q = _queries(code)
        data = q.hub(conn, code)
        if data is None:
            raise HTTPException(status_code=404)
        sources = _election_sources(conn, code)
        context = _page_context(conn, code)
        outran = None
        if code in ticket.HUB_PLOT_ELECTIONS:
            pages = [q.county_page(conn, code, s) for s in q.county_slugs(conn, code)]
            outran = ticket.statewide([p for p in pages if p])
        inc = incumbents.summary(conn, code)
        incumbents.mark(conn, code, [c for g in data["groups"] for c in g["contests"]])
        marked = _hub_marked(data["groups"], context["unofficial"] is not None)
    return _render(
        request,
        "results_election.html",
        {
            "election": data["election"],
            "groups": data["groups"],
            "questions": data.get("questions", []),
            "outran": outran,
            "incumbents": inc,
            "marked": marked,
            "sources": sources,
            **context,
        },
    )


@router.get("/{slug}/county/")
async def county_index(request: Request, slug: str):
    with get_db() as conn:
        code = _code(conn, slug)
        data = _queries(code).county_list(conn, code)
        if data is None:
            raise HTTPException(status_code=404)
        sources = _election_sources(conn, code)
        context = _page_context(conn, code)
    return _render(
        request,
        "results_county_index.html",
        {
            "election": data["election"],
            "counties": data["counties"],
            "party_labels": qr.PARTY_LABELS,
            "sources": sources,
            **context,
        },
    )


@router.get("/{slug}/county/{county_slug}/")
async def county(request: Request, slug: str, county_slug: str):
    with get_db() as conn:
        code = _code(conn, slug)
        data = _queries(code).county_page(conn, code, county_slug)
        if data is None:
            raise HTTPException(status_code=404)
        sources = source_links(conn, data["source_ids"])
        context = _page_context(conn, code)
        contests = [c for g in data["groups"] for c in g["contests"]]
        marked = incumbents.mark(conn, code, contests, data["county"])
    return _render(
        request,
        "results_county.html",
        {
            "election": data["election"],
            "county": data["county"],
            "vote_types": data["vote_types"],
            "mail_pair": mail_pair(data["vote_types"]),
            "groups": data["groups"],
            "questions": data.get("questions", []),
            "outran": ticket.outran(data),
            "split": cvr.county_split(code, data["county"]),
            "marked": marked,
            # the unofficial count has no precinct figures, and no such key
            "by_precinct": data.get("by_precinct", False),
            "sources": sources,
            **context,
        },
    )


@router.get("/{slug}/county/{county_slug}/precincts/")
async def county_precincts(request: Request, slug: str, county_slug: str):
    """A county's results by precinct: a contest picker over its published precinct files
    (certified results only)."""
    with get_db() as conn:
        code = _code(conn, slug)
        if qu.is_unofficial(code):
            raise HTTPException(status_code=404)  # the running count is by county only
        data = qr.precinct_picker(conn, code, county_slug)
        if data is None:
            raise HTTPException(status_code=404)
        context = _page_context(conn, code)
    return _render(request, "results_precincts.html", {**data, **context})


@router.get("/{slug}/{contest_slug}/")
async def contest(request: Request, slug: str, contest_slug: str):
    with get_db() as conn:
        code = _code(conn, slug)
        q = _queries(code)
        if q is qu and contest_slug.startswith("question-"):
            question = qu.question(conn, code, contest_slug)
            if question is None:
                raise HTTPException(status_code=404)
            sources = source_links(conn, question["source_ids"])
            context = _page_context(conn, code)
            return _render(
                request,
                "results_question.html",
                {
                    "question": question,
                    "election": question["election"],
                    "county_maps": question_map(question),
                    "sources": sources,
                    **context,
                },
            )
        data = q.contest(conn, code, contest_slug) if contest_slug != "county" else None
        if data is None:
            raise HTTPException(status_code=404)
        sources = source_links(conn, data["source_ids"])
        context = _page_context(conn, code)
        marked = incumbents.mark(conn, code, [data])
    return _render(
        request,
        "results_contest.html",
        {
            "contest": data,
            "election": data["election"],
            "county_maps": results_map(data),
            "sources": sources,
            "mail_pair": mail_pair(data["vote_types"]),
            "marked": marked,
            "csv_file": None
            if data["has_against"]
            else statewide_csv.file_for(code, data["office"], data["party_file"], data["scope"]),
            **context,
        },
    )
