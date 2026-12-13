"""County choropleth maps, drawn on the server as SVG.

The outlines are in geo/md_counties.json (built once by scripts/geo/build_county_shapes.R from
the Census Bureau's cartographic boundary file). A page emits them once, in a hidden <defs>
block (``map_defs`` in templates/_maps.html), and each map draws ``<use href="#md-<fips>">``
with its own fill, so several maps on a page cost one set of paths.

A map is a dict built by :func:`county_map`; templates/_maps.html renders it. Values are
classed by a :class:`Scale` into five colour classes. A value of ``None`` (suppressed, missing,
or too few voters to compare) is drawn hatched and named in the legend; it is never drawn as
zero.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from skipjack.web.urls import slugify

SHAPES_PATH = Path(__file__).parent / "geo" / "md_counties.json"
CLASSES = 5
NICE_STEPS = (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10)


@lru_cache(maxsize=1)
def load_shapes() -> dict:
    return json.loads(SHAPES_PATH.read_text())


def nice_step(raw: float) -> float:
    """The smallest round step (1, 1.5, 2, 2.5, 3, 4, 5, 6 or 8 times a power of ten) that is at
    least ``raw``."""
    if raw <= 0:
        return 1.0
    power = 10 ** math.floor(math.log10(raw))
    return next(m * power for m in NICE_STEPS if m * power >= raw - 1e-12)


def _fmt_break(v: float) -> str:
    return f"{v:g}"


@dataclass
class Scale:
    """Five colour classes. ``kind`` is "seq" (low to high, blue), "green" or "gold" (low to
    high, for maps that must not read as partisan), "div" (below and above a centre) or "party"
    (Republican to Democratic margin). ``breaks`` are the four inner boundaries, ascending; a
    value equal to a boundary goes in the class above it."""

    kind: str
    breaks: list[float]
    unit: str = ""
    labels: tuple[str, str] | None = None  # words for the two ends of a diverging scale

    def index(self, value: float | None) -> int | None:
        if value is None:
            return None
        return sum(1 for b in self.breaks if value >= b)

    def css(self, value: float | None) -> str:
        i = self.index(value)
        return "map-none" if i is None else f"map-{self.kind}-{i}"

    def legend(self) -> list[dict]:
        b, u = [_fmt_break(x) for x in self.breaks], self.unit
        texts = [f"under {b[0]}{u}"]
        texts += [f"{b[i]} to {b[i + 1]}{u}" for i in range(len(b) - 1)]
        texts.append(f"{b[-1]}{u} or more")
        if self.kind == "party":
            # Breaks are signed margins, symmetric around zero.
            far, near = abs(self.breaks[0]), abs(self.breaks[1])
            texts = [
                f"Republican by {far:g}+ points",
                f"Republican by {near:g} to {far:g}",
                f"within {near:g} points",
                f"Democratic by {near:g} to {far:g}",
                f"Democratic by {far:g}+ points",
            ]
        elif self.kind == "div" and self.labels:
            low, high = self.labels
            texts[0] = f"{low}: {texts[0]}"
            texts[-1] = f"{high}: {texts[-1]}"
        return [{"css": f"map-{self.kind}-{i}", "text": t} for i, t in enumerate(texts)]


def sequential(values: list[float | None], unit: str = "", kind: str = "seq") -> Scale:
    """Equal-width classes from the lowest to the highest value, on round numbers. ``kind``
    picks the ramp: "seq" (blue), "green" or "gold"."""
    present = [v for v in values if v is not None]
    if not present:
        return Scale(kind, [1, 2, 3, 4], unit)
    lo, hi = min(present), max(present)
    step = nice_step((hi - lo) / CLASSES) if hi > lo else nice_step(abs(hi) / CLASSES or 1)
    start = math.floor(lo / step) * step
    while start + CLASSES * step < hi:  # rounding the start down can leave the top uncovered
        step = nice_step(step * 1.01)
        start = math.floor(lo / step) * step
    return Scale(kind, [round(start + step * i, 10) for i in range(1, CLASSES)], unit)


def diverging(
    values: list[float | None],
    unit: str = "",
    kind: str = "div",
    labels: tuple[str, str] | None = None,
) -> Scale:
    """Symmetric classes around zero: two below, a middle band near zero, two above."""
    present = [abs(v) for v in values if v is not None]
    reach = max(present) if present else 1.0
    s = nice_step(reach / 2.5 if reach else 1.0)
    breaks = [-1.5 * s, -0.5 * s, 0.5 * s, 1.5 * s]
    if kind == "party":
        # Wider outer classes: margins run to 60+ points, and the darkest colours should
        # still mark more than the two or three most lopsided counties.
        s = nice_step(reach / 4 if reach else 1.0)
        breaks = [-2 * s, -s / 2, s / 2, 2 * s]
    return Scale(kind, [round(b, 10) for b in breaks], unit, labels)


def party_margin(values: list[float | None]) -> Scale:
    """Democratic minus Republican, in points: red below zero, blue above."""
    return diverging(values, " pts", kind="party")


def county_map(
    map_id: str,
    title: str,
    values: dict[str, float | None],
    scale: Scale,
    fmt: Callable[[float], str],
    link: str = "row",
    caption: str = "",
    none_text: str = "not shown",
    linked_counties: Collection[str] | None = None,
    href_prefix: str | None = None,
    href_for: Callable[[str], str] | None = None,
) -> dict:
    """Everything templates/_maps.html needs to draw one map.

    ``link`` is "county_page" (each county links to /voters/county/<slug>/), "row" (to the
    ``#county-<slug>`` row of the table on the same page) or "" (no links). Given
    ``href_prefix`` (a site path such as "/turnout/gg26/county/") the link is "href" instead:
    each county links to that page's ``#county-<slug>`` row; given ``href_for`` (a county's
    slug to a site path) each county links to that path. With
    ``linked_counties`` only those counties are linked and the rest are drawn without a link
    (a "row" link to a row the table does not have would be dead); without it the ``linked``
    key is absent from the county dicts, so the other pages' markup is unchanged.
    """
    shapes = load_shapes()["counties"]
    counties = []
    for name, shape in shapes.items():
        value = values.get(name)
        county = {
            "name": name,
            "fips": shape["fips"],
            "slug": slugify(name),
            "css": scale.css(value),
            "label": f"{name}: {none_text if value is None else fmt(value)}",
        }
        if href_prefix is not None:
            county["href"] = f"{href_prefix}#county-{county['slug']}"
        elif href_for is not None:
            county["href"] = href_for(county["slug"])
        if linked_counties is not None:
            county["linked"] = name in linked_counties
        counties.append(county)
    return {
        "id": map_id,
        "title": title,
        "caption": caption,
        "link": "href" if href_prefix is not None or href_for is not None else link,
        "view_box": load_shapes()["viewBox"],
        "counties": counties,
        "legend": scale.legend(),
        "none": none_text if any(c["css"] == "map-none" for c in counties) else None,
    }


# Formats shared by the pages.


def fmt_pct(digits: int = 0) -> Callable[[float], str]:
    return lambda v: f"{v:.{digits}f}%"


def fmt_signed_pct(digits: int = 1) -> Callable[[float], str]:
    return lambda v: f"{v:+.{digits}f}%"


def fmt_points(digits: int = 1) -> Callable[[float], str]:
    return lambda v: f"{v:+.{digits}f} points"


def fmt_margin(v: float) -> str:
    if round(v) == 0:
        return "even"
    return f"{'Democrats' if v > 0 else 'Republicans'} +{abs(v):.0f} points"


def fmt_shift(v: float) -> str:
    """A change in a Democratic-minus-Republican margin, in points."""
    if round(v) == 0:
        return "no change"
    n = abs(round(v))
    return f"toward {'Democrats' if v > 0 else 'Republicans'}, {n} point{'s' if n != 1 else ''}"


# --------------------------------------------------------------------------------------
# The maps each page shows. Inputs are the rows the pages already build for their tables.
# --------------------------------------------------------------------------------------

UNAFFILIATED_CODES = ("UNA", "UNAF")  # the State Board renamed UNAF to UNA


def _margin(row: dict) -> float | None:
    total = row["total"]
    if not total:
        return None
    parties = row["parties"]
    return 100 * (parties.get("DEM", 0) - parties.get("REP", 0)) / total


def locator_map(county_list: list[dict], as_of: str) -> dict:
    """Home page: each county shaded by the Democratic minus Republican margin, linking to its
    registration trends."""
    values = {r["county"]: _margin(r) for r in county_list}
    return county_map(
        "home-margin",
        "Registration advantage among active voters",
        values,
        party_margin(list(values.values())),
        fmt_margin,
        link="county_page",
        caption=f"Democratic minus Republican share of active registered voters, in points, {as_of}.",
    )


def registration_maps(
    county_list: list[dict], year_counties: dict | None, as_of: str, since: str | None
) -> list[dict]:
    """Monthly registration page: party margin, unaffiliated share, and change over a year."""
    margin = {r["county"]: _margin(r) for r in county_list}
    unaffiliated = {
        r["county"]: 100 * sum(r["parties"].get(p, 0) for p in UNAFFILIATED_CODES) / r["total"]
        if r["total"]
        else None
        for r in county_list
    }
    change = {
        r["county"]: ((year_counties or {}).get(r["county"]) or {}).get("pct") for r in county_list
    }
    maps = [
        county_map(
            "reg-margin", "Democratic minus Republican", margin,
            party_margin(list(margin.values())), fmt_margin, link="county_page",
            caption=f"share of active voters, as of {as_of}",
        ),
        county_map(
            "reg-unaffiliated", "Unaffiliated share", unaffiliated,
            sequential(list(unaffiliated.values()), "%"), fmt_pct(1), link="county_page",
            caption=f"of active voters, as of {as_of}",
        ),
    ]  # fmt: skip
    if year_counties:
        maps.append(
            county_map(
                "reg-change", "Change over a year", change,
                diverging(list(change.values()), "%", labels=("fewer", "more")),
                fmt_signed_pct(1), link="county_page",
                caption=f"in active voters, {since} to {as_of}", none_text="no earlier report",
            )
        )  # fmt: skip
    return maps


def _ratio(part: float | None, whole: float | None) -> float | None:
    return None if part is None or not whole else 100 * part / whole


def turnout_live_maps(rows: list[dict], as_of: str, href_prefix: str | None = None) -> list[dict]:
    """An election in progress: how many mail ballots sent have come back. Green rather than
    the blue ramp, since blue is the Democrats' colour on the site and a return rate must not
    read as partisan."""
    values = {r["county"]: _ratio(r.get("received"), r.get("sent")) for r in rows}
    return [
        county_map(
            "turnout-return", "Mail ballots returned", values,
            sequential(list(values.values()), "%", kind="green"), fmt_pct(1),
            caption=f"share of mail ballots sent that have been received, as of {as_of}",
            none_text="no ballots sent yet", href_prefix=href_prefix,
        )
    ]  # fmt: skip


def early_voting_map(rows: list[dict], as_of: str, href_prefix: str | None = None) -> dict:
    """An election in progress: each county's early voters over its eligible active voters.
    A gold ramp, distinct from the mail-in map's green and never the parties' blue or red."""
    values = {r["county"]: _ratio(r.get("early_voting"), r.get("early_eligible")) for r in rows}
    return county_map(
        "turnout-early", "Early voters", values,
        sequential(list(values.values()), "%", kind="gold"), fmt_pct(1),
        caption=f"share of eligible active voters who have voted early, as of {as_of}",
        none_text="no early voting reported", href_prefix=href_prefix,
    )  # fmt: skip


def election_night_map(rows: list[dict], as_of: str) -> dict:
    """An election being counted: each county's ballot cards cast so far over the eligible
    voters the board's election-night report prints. Green, like the certified turnout map,
    so it does not read as partisan; each county links to its row of the table under it."""
    values = {r["county"]: _ratio(r.get("cast"), r.get("eligible")) for r in rows}
    return county_map(
        "turnout-election-night", "Turnout so far", values,
        sequential(list(values.values()), "%", kind="green"), fmt_pct(1),
        caption=f"ballots cast as a share of eligible voters, unofficial, as of {as_of}",
        none_text="not reported",
    )  # fmt: skip


def same_day_map(
    counties: list[dict], early: dict[str, int | None], as_of: str, href_prefix: str | None = None
) -> dict:
    """An election in progress: each county's same-day registrants and address changes
    over its early voters (both counted at the early-voting centers, on the same day's
    reports). Gold, like the early-voting map it sits beside."""
    values = {
        c["county"]: _ratio(c["new_early"] + c["addrchg"], early.get(c["county"])) for c in counties
    }
    return county_map(
        "turnout-same-day", "Same-day registration", values,
        sequential(list(values.values()), "%", kind="gold"), fmt_pct(1),
        caption=f"same-day registrants and address changes as a share of early voters, as of {as_of}",
        none_text="no early voting reported", href_prefix=href_prefix,
    )  # fmt: skip


def turnout_certified_maps(rows: list[dict], turnout: dict[str, float | None]) -> list[dict]:
    """A certified election: how people voted, mail rejections, and turnout where reported.
    Green, like the return-rate map, so no turnout map reads as partisan."""
    mail = {
        r["county"]: _ratio((r.get("counted_by_mode") or {}).get("vote-by-mail"), r.get("counted"))
        for r in rows
    }
    rejected = {
        r["county"]: _ratio(
            (r.get("mail_voting") or {}).get("rejected"),
            (r.get("mail_voting") or {}).get("received"),
        )
        for r in rows
    }
    maps = []
    if turnout:
        maps.append(
            county_map(
                "turnout-rate", "Turnout", turnout,
                sequential(list(turnout.values()), "%", kind="green"),
                fmt_pct(1), caption="ballots counted as a share of eligible voters",
            )
        )  # fmt: skip
    maps += [
        county_map(
            "turnout-mail", "Voted by mail", mail,
            sequential(list(mail.values()), "%", kind="green"),
            fmt_pct(1), caption="share of counted ballots cast by mail",
        ),
        county_map(
            "turnout-rejected", "Mail ballots rejected", rejected,
            sequential(list(rejected.values()), "%", kind="green"), fmt_pct(2),
            caption="share of mail ballots received that were rejected",
        ),
    ]  # fmt: skip
    return [m for m in maps if any(c["css"] != "map-none" for c in m["counties"])]


def young_maps(counties: list[dict], year: int, prior: int | None) -> list[dict]:
    """Young voters: change in first-time 18-to-22 registrants, and in their Republican share."""
    change = {c["county"]: c.get("young_change") for c in counties}
    rep = {c["county"]: c.get("rep_points") for c in counties}
    then = f", {prior} to {year}" if prior else ""
    return [
        county_map(
            "young-change", "Change in new young registrants", change,
            diverging(list(change.values()), "%", labels=("fewer", "more")), fmt_signed_pct(0),
            caption=f"first-time registrants aged 18 to 22, same stretch of the year, {year} vs {prior}",
            none_text="no comparison",
        ),
        county_map(
            "young-rep", "Change in Republican share", rep,
            diverging(list(rep.values()), " pts", labels=("less Republican", "more Republican")),
            fmt_points(1),
            caption=f"among new registrants aged 18 to 22{then}",
            none_text="too few to compare",
        ),
    ]  # fmt: skip


def race_maps(counties: list[dict], calibration: dict, labels: dict[str, str]) -> dict:
    """Estimated race: one small map per group, and the estimate's gap from the Census."""
    rows = [c for c in counties if c["county"] in load_shapes()["counties"]]
    per_race = []
    for race, label in labels.items():
        values = {c["county"]: c["shares"][race] for c in rows}
        per_race.append(
            county_map(
                f"race-{race}", label, values, sequential(list(values.values()), "%"),
                fmt_pct(1), link="row", none_text="hidden (fewer than 10)",
            )
        )  # fmt: skip
    gap = {
        county: round(rows_["black"]["estimated_pct"] - rows_["black"]["census_vap_pct"], 1)
        for county, rows_ in calibration.items()
    }
    gap_map = county_map(
        "race-gap", "Estimated Black share minus the Census", gap,
        diverging(list(gap.values()), " pts", labels=("estimate lower", "estimate higher")),
        fmt_points(1), link="row",
        caption="estimated share of registered voters minus the 2020 Census share of adults",
    )  # fmt: skip
    return {"per_race": per_race, "gap": gap_map}


def results_map(contest: dict, href_prefix: str | None = None, id_suffix: str = "") -> list[dict]:
    """The map on a results contest page (``results.contest()``'s dict), as a list of one.

    A primary shows the winner's share of the vote in each county (the SBE's winner, else the
    leader). A general shows the Democratic minus Republican margin when the contest has both
    parties, else the leader's share. Counties outside the contest are None (hatched). A
    retention question (for / against) has no meaningful map and returns []. Rows link to
    ``#county-<slug>`` on the same page; counties with no row are hatched and not linked.
    Given ``href_prefix`` (a site path such as "/results/gg26/governor/") every county links to
    that page's row instead, for a map shown on another page; ``id_suffix`` keeps the ids of
    several such maps on one page apart.
    """
    candidates, rows = contest["candidates"], contest["county_rows"]
    if contest.get("has_against") or not candidates or not rows:
        return []
    kind = contest["election"]["kind"]
    parties = {c["party"] for c in candidates}
    cells = {r["county"]: r for r in rows}

    if kind == "general" and {"DEM", "REP"} <= parties:

        def margin(r: dict) -> float | None:
            by = {"DEM": 0, "REP": 0}
            for c, n in zip(candidates, r["cells"]):
                if c["party"] in by and n:
                    by[c["party"]] += n
            return 100 * (by["DEM"] - by["REP"]) / r["total"] if r["total"] else None

        values = {county: margin(r) for county, r in cells.items()}
        return [
            county_map(
                f"results-margin{id_suffix}", "Democratic minus Republican", values,
                party_margin(list(values.values())), fmt_margin, link="row",
                caption="share of the county's votes in this contest, in points",
                none_text="not on the ballot, or no votes cast", linked_counties=cells,
                href_prefix=href_prefix,
            )
        ]  # fmt: skip
    top = next((i for i, c in enumerate(candidates) if c["winner"]), 0)
    name = candidates[top]["name"]
    values = {county: _ratio(r["cells"][top], r["total"]) for county, r in cells.items()}
    label = (
        "Winner's share" if kind == "primary" and candidates[top]["winner"] else "Leader's share"
    )
    return [
        county_map(
            f"results-share{id_suffix}", f"{label}: {name}", values,
            sequential(list(values.values()), "%"), fmt_pct(1), link="row",
            caption="share of the votes cast in the county",
            # a county with no votes cast at all is hatched with the counties off the ballot
            none_text="not on the ballot, or no votes cast", linked_counties=cells,
            href_prefix=href_prefix,
        )
    ]  # fmt: skip


def trends_shift_map(rows: list[dict]) -> dict:
    """The map on /results/county/ (``results_trends.counties_index``'s rows): how far each
    county's top-of-ticket margin has moved since its first general on the site. A county with
    one general or none is hatched. Each county links to its results-over-time page."""
    values = {r["county"]: r["shift"] for r in rows}
    return county_map(
        "trends-shift", "Shift in the top-of-ticket margin since 2008", values,
        party_margin(list(values.values())), fmt_shift,
        caption="change in the Democratic minus Republican margin for president or governor, "
        "first general to latest, in points. Select a county for its results over time.",
        none_text="no comparison", href_for=lambda slug: f"/results/county/{slug}/",
    )  # fmt: skip


def question_map(question: dict) -> list[dict]:
    """The map on a ballot question's page (``results_unofficial.question()``'s dict): each
    county's For minus Against, in points of the votes counted there, on a scale centred on
    zero, so a county that voted the question down reads as the other colour. Rows link to
    ``#county-<slug>`` on the same page."""
    rows = question["county_rows"]
    if not rows:
        return []
    values = {
        r["county"]: (100 * (r["for"] - r["against"]) / r["total"] if r["total"] else None)
        for r in rows
    }
    return [
        county_map(
            "question-margin", "For minus Against", values,
            diverging(list(values.values()), " pts", labels=("more against", "more for")),
            fmt_points(0), link="row",
            caption="share of the county's votes on the question, in points",
            none_text="no votes counted", linked_counties={r["county"] for r in rows},
        )
    ]  # fmt: skip


def split_ticket_map(split: dict) -> dict:
    """The map on a general's Ballots page (``cvr.split_tickets``'s dict): each county's share
    of card 1s split between the parties, linked to the table's ``#county-<slug>`` rows. Gold,
    not blue: blue reads as Democratic."""
    values = {r["county"]: r["split_pct"] for r in split["counties"]}
    return county_map(
        "split", "Split tickets", values, sequential(list(values.values()), "%", kind="gold"),
        fmt_pct(1),
        caption="share of first cards with choices in two or more partisan contests that "
        "chose both a Democrat and a Republican",
    )  # fmt: skip


def harris_hogan_map(counties: list[dict]) -> dict:
    """The map on the Hogan-Trump page (``cvr.hogan_trump``'s counties): each county's share
    of Harris voters who chose Hogan, linked to the table's ``#county-<slug>`` rows."""
    values = {c["county"]: c["harris_voters_for_hogan_pct"] for c in counties}
    return county_map(
        "harris-hogan", "Harris voters who chose Hogan", values,
        sequential(list(values.values()), "%", kind="gold"), fmt_pct(1),
        caption="share of the county's Harris voters who chose Hogan for U.S. Senator",
    )  # fmt: skip
