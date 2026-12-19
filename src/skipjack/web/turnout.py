"""Turnout data for the site, read from the turnout tables.

The queries all read one grain at a time. County-level rows in the county geography
carry a county and no district. The congressional-district rows in the congressional
geography carry a district and no county, and the two printed spellings of a district
join on district_label. The statewide figures the site shows are those county
rows summed, per family and snapshot; the totals the State Board prints were checked
against these rows at parse time and are not stored.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta

from skipjack.pipeline.turnout import CANONICAL_COUNTIES, ELECTIONS, may_publish
from skipjack.web.compare import PARTY_GROUPS, PARTY_LABELS

_SENT_MEASURES = ("sent", "received", "accepted")

# The four cast-ballot modes, in the order the certified pages show them.
_MODES = ("early-voting", "election-day", "vote-by-mail", "provisional")

_DISTRICT_RE = re.compile(r"(?:(?:Congressional|Legislative) District Code )?(\d{1,2})([A-Z]?)")


def district_label(raw: str) -> str:
    """A district row's printed code, as the page shows it: the xlsx sheets spell
    'Congressional District Code 01' (or 'Legislative District Code 01A') where the PDF
    tables print '01' ('01A') — both read as 'District 1' ('District 1A'). Anything the
    reports do not spell as a numbered district (Undetermined) passes through as its
    own label."""
    if m := _DISTRICT_RE.fullmatch(raw.strip()):
        return f"District {int(m.group(1))}{m.group(2)}"
    return raw.strip()


def district_sort(raw: str) -> tuple:
    """Sort key for the printed district codes: the districts by number (and
    subdistrict letter) whatever the spelling, everything else (Undetermined) after
    them."""
    if m := _DISTRICT_RE.fullmatch(raw.strip()):
        return (0, int(m.group(1)), m.group(2))
    return (1, 0, raw.strip())


def _snapshot_dates(conn: sqlite3.Connection, election: str, family: str) -> list[str]:
    """Every snapshot of one family of one election, oldest first."""
    return [
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT as_of FROM turnout_counts
               WHERE election = ? AND family = ? ORDER BY as_of""",
            (election, family),
        )
    ]


def _statewide(conn: sqlite3.Connection, election: str, family: str, as_of: str) -> dict[str, int]:
    """The statewide sum of every measure of one family at one snapshot (county grain)."""
    return {
        r["measure"]: r["v"]
        for r in conn.execute(
            """SELECT measure, SUM(value) AS v FROM turnout_counts
               WHERE election = ? AND family = ? AND geography = 'county'
                 AND county != '' AND district = '' AND category = 'ALL' AND party = 'ALL'
                 AND as_of = ?
               GROUP BY measure""",
            (election, family, as_of),
        )
    }


# The area column and its match filter, per geography: county rows carry a county and
# no district; district rows the reverse (the early-voting files' county x district rows
# carry both, and are summed per district by _early_district_cells instead).
_GEOGRAPHY_FILTERS = {
    "county": ("county", "county = :area AND district = ''"),
    "congressional": ("district", "county = '' AND district = :area"),
    "legislative": ("district", "county = '' AND district = :area"),
}


def _area_cells(
    conn: sqlite3.Connection,
    election: str,
    family: str,
    geography: str,
    area: str,
    as_of: str,
) -> dict[tuple[str, str], int]:
    """One area's (a county's or a district's) party x measure counts for one family at
    one snapshot (ALL category).

    ``area`` is the county's or district's value as the report prints it — for
    districts that may be either printed spelling (see district_label).
    """
    area_filter = _GEOGRAPHY_FILTERS[geography][1]
    return {
        (r["party"], r["measure"]): r["value"]
        for r in conn.execute(
            f"""SELECT party, measure, value FROM turnout_counts
               WHERE election = :election AND family = :family AND geography = :geography
                 AND {area_filter} AND category = 'ALL' AND as_of = :as_of""",
            {
                "election": election,
                "family": family,
                "geography": geography,
                "area": area,
                "as_of": as_of,
            },
        )
    }


def _area_measures(
    conn: sqlite3.Connection,
    election: str,
    family: str,
    geography: str,
    area: str,
    as_of: str,
) -> dict[str, int]:
    """One area's measure values for one family, at the row the area's Total printed
    (party and category ALL)."""
    return {
        r["measure"]: r["value"]
        for r in conn.execute(
            f"""SELECT measure, value FROM turnout_counts
               WHERE election = :election AND family = :family AND geography = :geography
                 AND {_GEOGRAPHY_FILTERS[geography][1]} AND category = 'ALL'
                 AND party = 'ALL' AND as_of = :as_of""",
            {
                "election": election,
                "family": family,
                "geography": geography,
                "area": area,
                "as_of": as_of,
            },
        )
    }


def elections(conn: sqlite3.Connection) -> list[dict]:
    """Every election that has turnout data, newest Election Day first.

    A row pairs the pipeline's election record (name, Election Day) with the set of
    snapshot dates it covers, per report family; an election without a config entry
    reads under its code.
    """
    codes = [
        r[0]
        for r in conn.execute("SELECT DISTINCT election FROM turnout_counts")
        # an earlier election read only for its rejected ballots has no page of its own
        if not (r[0] in ELECTIONS and ELECTIONS[r[0]].rejections_only)
    ]
    out = []
    for code in sorted(
        codes,
        key=lambda code: ELECTIONS[code].election_day if code in ELECTIONS else "",
        reverse=True,
    ):
        config = ELECTIONS.get(code)
        snapshots = {
            family["family"]: _snapshot_dates(conn, code, family["family"])
            for family in conn.execute(
                "SELECT DISTINCT family FROM turnout_counts WHERE election = ?", (code,)
            )
        }
        latest = max(
            (dates[-1] for dates in snapshots.values() if dates),
            default=None,
        )
        out.append(
            {
                "code": code,
                "slug": code.lower(),
                "name": config.name if config else code,
                "election_day": config.election_day if config else None,
                "snapshots": snapshots,
                "latest": latest,
            }
        )
    return out


# How long after Election Day the home page keeps leading with an election's mail-in figures:
# the canvass runs for about three weeks.
LEAD_DAYS_AFTER = 21


def lead_election(conn: sqlite3.Connection, today: date) -> dict | None:
    """The election the home page should lead with on ``today``, else None.

    That is an election in progress (not certified) that has turnout snapshots, from the day
    of its first snapshot through ``LEAD_DAYS_AFTER`` days past Election Day. The row is the
    ``elections()`` row.
    """
    for row in elections(conn):
        config = ELECTIONS.get(row["code"])
        if config is None or config.certified:
            continue
        days = [d for dates in row["snapshots"].values() for d in dates]
        if not days or not row["election_day"]:
            continue
        end = date.fromisoformat(row["election_day"]) + timedelta(days=LEAD_DAYS_AFTER)
        if date.fromisoformat(min(days)) <= today <= end:
            return row
    return None


def headline(conn: sqlite3.Connection, election: str) -> dict:
    """An election's latest statewide figures by family, with the change since the
    previous snapshot where a previous snapshot exists.
    """
    out: dict = {"latest": None, "previous": None}
    for r in conn.execute(
        "SELECT DISTINCT family FROM turnout_counts WHERE election = ? ORDER BY family",
        (election,),
    ):
        family = r[0]
        if family == "election-night":
            continue  # the count of ballots cast has its own section (election_night)
        dates = _snapshot_dates(conn, election, family)
        if not dates:
            continue
        entry: dict = {"as_of": dates[-1]}
        entry["totals"] = _statewide(conn, election, family, dates[-1])
        out[family] = entry
        if len(dates) > 1:
            before = _statewide(conn, election, family, dates[-2])
            if before:  # a previous snapshot with no rows reads as no previous at all
                entry["previous"] = dates[-2]
                entry["change"] = {
                    m: entry["totals"][m] - before.get(m, 0) for m in entry["totals"]
                }
        if family == "requests":
            entry["requests_total"] = entry["totals"].get("total")
            entry["mailed"] = entry["totals"].get("mailed")
            entry["print_at_home"] = entry["totals"].get("print-at-home")
        if family == "sent-returned":
            totals = entry["totals"]
            sent, received, accepted = (totals.get(m) for m in _SENT_MEASURES)
            entry.update({"sent": sent, "received": received, "accepted": accepted})
            if sent:
                entry["return_rate"] = received / sent
        if out["latest"] is None or entry["as_of"] > out["latest"]:
            out["latest"] = entry["as_of"]
            out["previous"] = entry["previous"] if "previous" in entry else None
    return out


def series(conn: sqlite3.Connection, election: str, family: str) -> dict:
    """The statewide trend of one family, by snapshot date (chart data).

    The date axis is every snapshot the family has; a measure with no numbers on a
    given date gets None, so the line simply stops there.
    """
    dates = _snapshot_dates(conn, election, family)
    measures = [
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT measure FROM turnout_counts
               WHERE election = ? AND family = ? ORDER BY measure""",
            (election, family),
        )
    ]
    series: dict[str, list[int | None]] = {measure: [] for measure in measures}
    for day in dates:
        totals = _statewide(conn, election, family, day)
        for measure in measures:
            series[measure].append(totals.get(measure))
    return {"dates": dates, "series": series}


def _sent_row(label_key: str, label: str, sent: dict, method_cells: dict) -> dict:
    """The two families' counts as one table row: mail-in sent/received/accepted with
    the party splits, and the request totals — carrying the area's label under
    ``label_key``."""
    row: dict = {
        label_key: label,
        "sent": sent.get(("ALL", "sent")),
        "received": sent.get(("ALL", "received")),
        "accepted": sent.get(("ALL", "accepted")),
        "dem_sent": sent.get(("DEM", "sent")),
        "rep_sent": sent.get(("REP", "sent")),
        "oth_sent": sent.get(("OTH", "sent")),
        "dem_received": sent.get(("DEM", "received")),
        "rep_received": sent.get(("REP", "received")),
        "oth_received": sent.get(("OTH", "received")),
        "return_rate": (
            sent[("ALL", "received")] / sent[("ALL", "sent")] if sent.get(("ALL", "sent")) else None
        ),
        "requests_total": method_cells.get(("ALL", "total")),
        "mailed": method_cells.get(("ALL", "mailed")),
        "print_at_home": method_cells.get(("ALL", "print-at-home")),
    }
    return row


def county_rows(
    conn: sqlite3.Connection,
    election: str,
    as_of: str,
    requests_as_of: str | None = None,
    early_as_of: str | None = None,
) -> list[dict]:
    """One sortable row per county, joining the families at each family's own date.

    The press-room files refresh on their own schedules, so the mail-in columns, the
    request columns and the early-voting columns can be from different snapshot days;
    each is read at its own family's latest date (requests_as_of defaults to the same
    day; no early_as_of reads no early voting). A county absent from a family's snapshot
    is absent from the row (unknown, not zero); counties only in the requests file read
    with empty mail-in columns.
    """
    requests_as_of = requests_as_of or as_of
    early_as_of = early_as_of if may_publish(election, "early-voting") else None
    counties = sorted(
        {
            r[0]
            for r in conn.execute(
                """SELECT DISTINCT county FROM turnout_counts
                   WHERE election = ? AND geography = 'county' AND county != ''
                     AND district = '' AND category = 'ALL'
                     AND as_of IN (?, ?)
                   ORDER BY county""",
                (election, as_of, requests_as_of),
            )
        }
    )
    out: list[dict] = []
    for county in counties:
        sent = _area_cells(conn, election, "sent-returned", "county", county, as_of)
        method_cells = _area_cells(conn, election, "requests", "county", county, requests_as_of)
        if not sent and not method_cells:
            continue  # the county reports on the other day only
        row = _sent_row("county", county, sent, method_cells)
        if early_as_of:
            early = _area_measures(conn, election, "early-voting", "county", county, early_as_of)
            row["early_voting"] = early.get("total")
            row["early_eligible"] = early.get("eligible")
            row["early_share"] = _ratio(early.get("total"), early.get("eligible"))
        out.append(row)
    return out


def _district_areas(
    conn: sqlite3.Connection,
    election: str,
    family_dates: dict[str, str],
    geography: str = "congressional",
) -> dict[str, dict[str, str]]:
    """The districts found in the given families' snapshots at one district grain,
    keyed by the normalized label, each mapping family → the spelling that family
    prints. One election's files spell the districts two ways (the xlsx sheets print
    'Congressional District Code 01' where the PDF tables print '01'), so the families
    join on the normalized label, not on the raw code."""
    out: dict[str, dict[str, str]] = {}
    for family, as_of in family_dates.items():
        for (district,) in conn.execute(
            """SELECT DISTINCT district FROM turnout_counts
               WHERE election = ? AND family = ? AND geography = ?
                 AND county = '' AND district != '' AND category = 'ALL'
                 AND as_of = ?""",
            (election, family, geography, as_of),
        ):
            out.setdefault(district_label(district), {})[family] = district
    return out


def _early_district_cells(
    conn: sqlite3.Connection, election: str, geography: str, as_of: str
) -> dict[str, dict]:
    """Each district's early voters and eligible actives at one snapshot, keyed by the
    normalized label: the early-voting files print a district's rows county by county,
    so a district's figures are its counties' rows summed (the files' county rollups
    were checked against those rows at parse time). The raw code rides along as
    "spelling" for the sort."""
    out: dict[str, dict] = {}
    for r in conn.execute(
        """SELECT district, measure, SUM(value) AS v FROM turnout_counts
           WHERE election = ? AND family = 'early-voting' AND geography = ?
             AND county != '' AND district != '' AND category = 'ALL' AND party = 'ALL'
             AND as_of = ? AND measure IN ('total', 'eligible')
           GROUP BY district, measure""",
        (election, geography, as_of),
    ):
        cells = out.setdefault(district_label(r["district"]), {"spelling": r["district"]})
        cells[r["measure"]] = r["v"]
    return out


def district_rows(
    conn: sqlite3.Connection,
    election: str,
    as_of: str,
    requests_as_of: str | None = None,
    geography: str = "congressional",
    early_as_of: str | None = None,
) -> list[dict]:
    """One sortable row per district (congressional or legislative), joining the
    families at each family's own date — the district-grain mirror of county_rows.

    The two printed spellings of a district join on the normalized label (see
    _district_areas); Undetermined sorts last. A district present in one family's
    snapshot but not another's reads unknown there, not zero; a district in no
    family's snapshot is absent from the rows. Early voting (when early_as_of names a
    publishable snapshot) is summed from the files' county x district rows.
    """
    requests_as_of = requests_as_of or as_of
    early_as_of = early_as_of if may_publish(election, "early-voting") else None
    areas = _district_areas(
        conn, election, {"sent-returned": as_of, "requests": requests_as_of}, geography
    )
    early = _early_district_cells(conn, election, geography, early_as_of) if early_as_of else {}
    for label, cells in early.items():
        areas.setdefault(label, {})["early-voting"] = cells["spelling"]
    if not areas:
        return []
    out: list[dict] = []
    # both spellings of a label sort identically: district_sort keys on the district number
    for label, spellings in sorted(
        areas.items(), key=lambda kv: district_sort(next(iter(kv[1].values())))
    ):
        sent = (
            _area_cells(
                conn,
                election,
                "sent-returned",
                geography,
                spellings["sent-returned"],
                as_of,
            )
            if "sent-returned" in spellings
            else {}
        )
        method_cells = (
            _area_cells(
                conn,
                election,
                "requests",
                geography,
                spellings["requests"],
                requests_as_of,
            )
            if "requests" in spellings
            else {}
        )
        if not sent and not method_cells and label not in early:
            continue
        row = _sent_row("district", label, sent, method_cells)
        if early_as_of:
            cells = early.get(label, {})
            row["early_voting"] = cells.get("total")
            row["early_eligible"] = cells.get("eligible")
            row["early_share"] = _ratio(cells.get("total"), cells.get("eligible"))
        out.append(row)
    return out


def snapshot_sources(
    conn: sqlite3.Connection, election: str, as_of: str | None = None
) -> list[dict]:
    """The manifest records behind a snapshot — for the page's source strip, with its
    download links. With no as-of, the latest of each family (and geography) wins:
    a file re-posted later the same day leaves more than one record here.
    """
    if as_of is None:
        rows = conn.execute(
            """SELECT * FROM turnout_sources
               WHERE election = ?
               ORDER BY family, geography, as_of""",
            (election,),
        ).fetchall()
        latest: dict[tuple[str, str], dict] = {}
        for r in rows:
            if r["as_of"] and r["as_of"] >= latest.get((r["family"], r["geography"]), {}).get(
                "as_of", ""
            ):
                latest[(r["family"], r["geography"])] = dict(r)
        rows = list(latest.values())
    else:
        rows = conn.execute(
            """SELECT * FROM turnout_sources
               WHERE election = ? AND as_of = ?
               ORDER BY family, geography""",
            (election, as_of),
        ).fetchall()
    out = []
    for r in sorted(rows, key=lambda r: (r["family"], r["geography"])):
        family_as_of = as_of or r["as_of"]
        out.append(
            {
                "family": r["family"],
                "geography": r["geography"],
                "as_of": family_as_of,
                "url": r["source_url"],
                "title": r["document_title"],
                "fetched": r["fetch_date"][:10],
                "method": r["extraction_method"],
                # a certified election does not publish its unofficial early-voting tallies:
                # the strip still documents the read, but links to nothing unpublished
                "csv": (
                    f"turnout/{election}/{r['family']}/{r['geography']}/{family_as_of}.csv"
                    if may_publish(election, r["family"])
                    else None
                ),
                "provenance": (
                    f"turnout/{election}/{r['family']}/{r['geography']}/{family_as_of}_provenance.json"
                    if may_publish(election, r["family"])
                    else None
                ),
            }
        )
    return out


def chart_data(conn: sqlite3.Connection, election: str) -> dict | None:
    """Chart data for the election page: both families' trends on one day axis.

    The axis is every snapshot day with any figures; each series stops where its
    family has no figures that day. A series that is zero everywhere (accepted counts
    before the canvass) is left off the chart on purpose — the tiles carry that number;
    a line that starts at zero and later moves does appear.
    """
    trends = {family: series(conn, election, family) for family in ("requests", "sent-returned")}
    all_dates = sorted({d for trend in trends.values() for d in trend["dates"]})
    if not all_dates:
        return None

    def aligned(family: str, measure: str):
        trend = trends[family]
        if not trend["dates"]:
            return None
        date_index = {d: i for i, d in enumerate(trend["dates"])}
        values = trend["series"].get(measure, [None] * len(trend["dates"]))
        return [values[date_index[d]] if d in date_index else None for d in all_dates]

    wanted = [
        ("requests", "total", "Requests"),
        ("sent-returned", "sent", "Sent"),
        ("sent-returned", "received", "Received"),
        ("sent-returned", "accepted", "Accepted"),
    ]
    out = []
    for family, measure, name in wanted:
        values = aligned(family, measure)
        if values is not None and any(values):
            out.append({"name": name, "values": values})
    return {"dates": all_dates, "series": out} if out else None


# --- the in-flight election's mail-in pace against earlier elections ---------------------------


def _returns_by_days_out(conn: sqlite3.Connection, election: str) -> dict[int, dict]:
    """One election's statewide mail-in ballots sent and received at every sent-returned
    snapshot, keyed by days before its Election Day (negative after it)."""
    election_day = date.fromisoformat(ELECTIONS[election].election_day)
    out: dict[int, dict] = {}
    for as_of in _snapshot_dates(conn, election, "sent-returned"):
        totals = _statewide(conn, election, "sent-returned", as_of)
        if not totals.get("sent") or totals.get("received") is None:
            continue
        out[(election_day - date.fromisoformat(as_of)).days] = {
            "as_of": as_of,
            "sent": totals["sent"],
            "received": totals["received"],
            "rate": totals["received"] / totals["sent"],
        }
    return out


def _election_year_label(election: str) -> str:
    """ "2022 general election" -> "2022 general"."""
    return ELECTIONS[election].name.removesuffix(" election")


def pace(conn: sqlite3.Connection, election: str) -> dict | None:
    """An election in progress against its pace_comparisons: each one's statewide share of
    mail-in ballots sent that had come back, by days before Election Day (the chart), and
    each one's figures at the in-progress election's latest day (the table), with what the
    earlier elections went on to receive by Election Day and in the canvass.

    A comparison's row at that day is its snapshot that many days out or, where its
    scraper missed the day, its nearest one further out (``days`` says which). None when
    the election has no snapshot or no comparison has one.
    """
    config = ELECTIONS.get(election)
    if config is None or config.certified or not config.pace_comparisons:
        return None
    now = _returns_by_days_out(conn, election)
    if not now:
        return None
    days = min(d for d in now if d >= 0) if any(d >= 0 for d in now) else min(now)
    past = {
        code: series
        for code in config.pace_comparisons
        if code in ELECTIONS and (series := _returns_by_days_out(conn, code))
    }
    if not past:
        return None

    rows = [
        {"election": election, "label": _election_year_label(election), "days": days, **now[days]}
    ]
    for code, series in past.items():
        earlier = [d for d in series if d >= days]
        row: dict = {"election": code, "label": _election_year_label(code)}
        if earlier:
            row.update({"days": min(earlier), **series[min(earlier)]})
        on_the_day = [d for d in series if d >= 0]
        if on_the_day:
            row["election_day_received"] = series[min(on_the_day)]["received"]
        row["final_received"] = series[min(series)]["received"]
        row["final_as_of"] = series[min(series)]["as_of"]
        rows.append(row)

    # the chart: days out from the furthest any series reaches (within the campaign) to
    # Election Day, one line per election, a gap where an election has no report that day
    start = max(d for series in (now, *past.values()) for d in series if d >= 0)
    axis = list(range(start, -1, -1))
    series_out = [
        {
            "name": _election_year_label(code),
            "values": [round(s[d]["rate"] * 100, 1) if d in s else None for d in axis],
        }
        for code, s in ((election, now), *past.items())
    ]
    return {
        "days": days,
        "rows": rows,
        "sentence": _pace_sentence(days, rows),
        "chart": {"days": axis, "series": series_out},
    }


def _pace_sentence(days: int, rows: list[dict]) -> str:
    """ "11 days before Election Day, 42% of the mail-in ballots sent had come back: about
    the same as in the 2022 general (42%) and behind the 2024 general (55%)." """
    now, *past = rows
    when = (
        "On Election Day"
        if days == 0
        else f"{days} day{'s' if days != 1 else ''} before Election Day"
    )
    parts = []
    for row in past:
        if row.get("rate") is None:
            continue
        gap = (now["rate"] - row["rate"]) * 100
        word = "about the same as" if abs(gap) < 1 else ("ahead of" if gap > 0 else "behind")
        parts.append(f"{word} the {row['label']} ({row['rate'] * 100:.0f}%)")
    sentence = f"{when}, {now['rate'] * 100:.0f}% of the mail-in ballots sent had come back"
    return sentence + (": " + " and ".join(parts) if parts else "") + "."


# --- the in-flight election's early voting ----------------------------------------------------


def early_voting(conn: sqlite3.Connection, election: str) -> dict | None:
    """The latest early-voting snapshot of an election in progress: the state's ballots
    and their share of the eligible active voters, the change from the previous
    snapshot, each early-voting day's count, and the same figures by party and county.

    None when the election has no early-voting snapshot, or is certified: the files are
    the board's unofficial tallies (may_publish).
    """
    if not may_publish(election, "early-voting"):
        return None
    dates = _snapshot_dates(conn, election, "early-voting")
    if not dates:
        return None
    as_of = dates[-1]
    state = _statewide(conn, election, "early-voting", as_of)
    total, eligible = state.get("total"), state.get("eligible")
    change = None
    if len(dates) > 1 and (before := _statewide(conn, election, "early-voting", dates[-2])):
        change = total - before.get("total", 0)

    # the days the snapshot covers: from the configured first day through the snapshot
    # day, else through the last day with any ballots
    start = ELECTIONS[election].early_voting_start if election in ELECTIONS else None
    if start:
        through = (date.fromisoformat(as_of) - date.fromisoformat(start)).days + 1
    else:
        through = max((n for n in range(1, 9) if state.get(f"day-{n}")), default=0)
    days = [
        {
            "day": n,
            "date": (
                (date.fromisoformat(start) + timedelta(days=n - 1)).isoformat() if start else None
            ),
            "value": state.get(f"day-{n}"),
        }
        for n in range(1, min(max(through, 0), 8) + 1)
    ]

    by_party: dict[str, dict[str, int]] = {}
    for r in conn.execute(
        """SELECT party, measure, SUM(value) AS v FROM turnout_counts
           WHERE election = ? AND family = 'early-voting' AND geography = 'county-party'
             AND county != '' AND category = 'ALL' AND party != 'ALL' AND as_of = ?
             AND measure IN ('total', 'eligible')
           GROUP BY party, measure""",
        (election, as_of),
    ):
        by_party.setdefault(r["party"], {})[r["measure"]] = r["v"]
    party_ballots = sum(m.get("total", 0) for m in by_party.values())
    parties = [
        {
            "party": party,
            "label": PARTY_LABELS.get(party, party),
            "total": by_party[party].get("total"),
            "eligible": by_party[party].get("eligible"),
            "share": _ratio(by_party[party].get("total"), by_party[party].get("eligible")),
            "of_ballots": _ratio(by_party[party].get("total"), party_ballots),
        }
        for party in sorted(
            by_party,
            key=lambda p: (PARTY_GROUPS.index(p) if p in PARTY_GROUPS else len(PARTY_GROUPS), p),
        )
    ]

    counties: dict[str, dict[str, int]] = {}
    for r in conn.execute(
        """SELECT county, measure, value FROM turnout_counts
           WHERE election = ? AND family = 'early-voting' AND geography = 'county'
             AND county != '' AND district = '' AND category = 'ALL' AND party = 'ALL'
             AND as_of = ? AND measure IN ('total', 'eligible')""",
        (election, as_of),
    ):
        counties.setdefault(r["county"], {})[r["measure"]] = r["value"]
    return {
        "as_of": as_of,
        "previous": dates[-2] if change is not None else None,
        "total": total,
        "eligible": eligible,
        "share": _ratio(total, eligible),
        "change": change,
        "days": days,
        "parties": parties,
        "counties": [
            {
                "county": county,
                "total": cells.get("total"),
                "eligible": cells.get("eligible"),
                "share": _ratio(cells.get("total"), cells.get("eligible")),
            }
            for county, cells in sorted(counties.items())
        ],
    }


# --- same-day registration and address changes ----------------------------------------------

# The parties the same-day by-party files print beyond the site's own party groups.
_SAME_DAY_PARTY_LABELS = {**PARTY_LABELS, "LIB": "Libertarian", "NLM": "No Labels"}


def _early_voting_first_day(election: str) -> date | None:
    """The first of an election's eight early-voting days: the configured day, else the
    second Thursday before Election Day, where Maryland's early voting has started in
    every election the site carries (twelve days before the Tuesday)."""
    config = ELECTIONS.get(election)
    if config is None:
        return None
    if config.early_voting_start:
        return date.fromisoformat(config.early_voting_start)
    return date.fromisoformat(config.election_day) - timedelta(days=12)


def _same_day_cells(cells: dict[str, int]) -> dict:
    """One area's same-day counts as the page reads them: new registrations during early
    voting and on Election Day, address changes, and the total."""
    new_total, election_day = cells.get("new-total", 0), cells.get("new-election-day", 0)
    return {
        "new_early": new_total - election_day,
        "new_election_day": election_day,
        "new": new_total,
        "addrchg": cells.get("addrchg-total", 0),
        "total": cells.get("total", 0),
    }


# The canvasses the election-night report's title names (its snapshot's checks), in words.
ELECTION_NIGHT_CANVASS_LABELS = {
    "ev": "early voting",
    "en": "Election Day",
    "mib1": "the first mail-in canvass",
    "mib2": "the second mail-in canvass",
    "prov": "provisional ballots",
}


def election_night(conn: sqlite3.Connection, election: str) -> dict | None:
    """The latest election-night unofficial turnout report of an election in progress: the
    ballot cards cast so far statewide and by county, each over the eligible voters the
    report prints, its Election Day precincts reported, the change from the previous run,
    the canvasses the count holds, and the certified ballots cast in the comparison
    elections (the pace chart's) for scale.

    None when the election has no such report, or is certified: its turnout of record is
    then the certified reports (may_publish).
    """
    if not may_publish(election, "election-night"):
        return None
    dates = _snapshot_dates(conn, election, "election-night")
    if not dates:
        return None
    as_of = dates[-1]
    state = _statewide(conn, election, "election-night", as_of)
    cast, eligible = state.get("cards-cast"), state.get("eligible")
    change = None
    if len(dates) > 1 and (before := _statewide(conn, election, "election-night", dates[-2])):
        change = cast - before.get("cards-cast", 0)
    counties: dict[str, dict[str, int]] = {}
    for r in conn.execute(
        """SELECT county, measure, value FROM turnout_counts
           WHERE election = ? AND family = 'election-night' AND geography = 'county'
             AND county != '' AND district = '' AND category = 'ALL' AND party = 'ALL'
             AND as_of = ?""",
        (election, as_of),
    ):
        counties.setdefault(r["county"], {})[r["measure"]] = r["value"]
    rows = [
        {
            "county": county,
            "cast": m.get("cards-cast"),
            "eligible": m.get("eligible"),
            "share": _ratio(m.get("cards-cast"), m.get("eligible")),
            "reported": m.get("precincts-reported"),
            "precincts": m.get("precincts-total"),
        }
        for county, m in sorted(counties.items())
    ]
    source = conn.execute(
        """SELECT checks_json FROM turnout_sources
           WHERE election = ? AND family = 'election-night' AND as_of = ?
           ORDER BY fetch_date DESC LIMIT 1""",
        (election, as_of),
    ).fetchone()
    keys = (json.loads(source["checks_json"] or "{}").get("canvasses") or []) if source else []
    canvasses = [
        ELECTION_NIGHT_CANVASS_LABELS[k] for k in keys if k in ELECTION_NIGHT_CANVASS_LABELS
    ]
    config = ELECTIONS.get(election)
    compare = []
    for code in config.pace_comparisons if config else ():
        cert = certified_headline(conn, code)
        if cert.get("cast"):
            compare.append(
                {
                    "label": _election_year_label(code),
                    "cast": cert["cast"],
                    "turnout": (cert.get("turnout") or {}).get("value"),
                }
            )
    return {
        "as_of": as_of,
        "previous": dates[-2] if change is not None else None,
        "cast": cast,
        "eligible": eligible,
        "share": _ratio(cast, eligible),
        "change": change,
        "reported": state.get("precincts-reported"),
        "precincts": state.get("precincts-total"),
        "counties": rows,
        "canvasses": canvasses,
        "missing": [
            label
            for key, label in ELECTION_NIGHT_CANVASS_LABELS.items()
            if key not in keys and key not in ("ev", "en")
        ],
        "compare": compare,
    }


def same_day_statewide(conn: sqlite3.Connection, election: str) -> dict | None:
    """An election's latest same-day snapshot summed over the counties, None without one."""
    dates = _snapshot_dates(conn, election, "same-day")
    if not dates or not may_publish(election, "same-day"):
        return None
    return {
        "as_of": dates[-1],
        **_same_day_cells(_statewide(conn, election, "same-day", dates[-1])),
    }


def same_day(conn: sqlite3.Connection, election: str) -> dict | None:
    """An election's same-day registrations and address changes at its latest snapshot:
    the state's counts, each early-voting day's and Election Day's, the counts by party,
    county and congressional district, and the other elections' statewide counts beside
    them (for a running election, also through as many early-voting days as it has
    counted). None when the election has no same-day snapshot.

    The counties absent from a sheet (a county with no same-day registration yet) count
    zero. The by-party file can count fewer new registrations than the county file; the
    gap is returned so the page can say so.
    """
    state = same_day_statewide(conn, election)
    if state is None:
        return None
    as_of = state["as_of"]
    cells = _statewide(conn, election, "same-day", as_of)
    start = _early_voting_first_day(election)
    certified = election in ELECTIONS and ELECTIONS[election].certified
    if certified or start is None:
        through = 8
    else:
        through = min(max((date.fromisoformat(as_of) - start).days + 1, 0), 8)
    days = [
        {
            "label": f"Early voting day {n}",
            "date": (start + timedelta(days=n - 1)).isoformat() if start else None,
            "new": cells.get(f"new-day-{n}", 0),
            "addrchg": cells.get(f"addrchg-day-{n}", 0),
        }
        for n in range(1, through + 1)
    ]
    if certified or cells.get("new-election-day"):
        days.append(
            {
                "label": "Election Day",
                "date": ELECTIONS[election].election_day if election in ELECTIONS else None,
                "new": cells.get("new-election-day", 0),
                "addrchg": None,  # the sheets print no Election Day address-change column
            }
        )
    for d in days:
        d["total"] = d["new"] + (d["addrchg"] or 0)
    # address changes the totals carry but no day column itemizes (PG24's Prince George's)
    unitemized = state["addrchg"] - sum(cells.get(f"addrchg-day-{n}", 0) for n in range(1, 9))

    by_party: dict[str, dict[str, int]] = {}
    for r in conn.execute(
        """SELECT party, measure, SUM(value) AS v FROM turnout_counts
           WHERE election = ? AND family = 'same-day' AND geography = 'county-party'
             AND county != '' AND category = 'ALL' AND party != 'ALL' AND as_of = ?
           GROUP BY party, measure""",
        (election, as_of),
    ):
        by_party.setdefault(r["party"], {})[r["measure"]] = r["v"]
    # the site's party groups first, the parties the sheet adds next, Other last
    order = [p for p in PARTY_GROUPS if p != "OTH"]
    parties = [
        {
            "party": party,
            "label": _SAME_DAY_PARTY_LABELS.get(party, party),
            **_same_day_cells(by_party[party]),
        }
        for party in sorted(
            by_party,
            key=lambda p: (order.index(p) if p in order else len(order) + (p == "OTH"), p),
        )
    ]
    party_total = sum(p["total"] for p in parties)
    for p in parties:
        p["share"] = _ratio(p["total"], party_total)

    def _areas(geography: str, column: str) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for r in conn.execute(
            f"""SELECT {column} AS area, measure, SUM(value) AS v FROM turnout_counts
                WHERE election = ? AND family = 'same-day' AND geography = ?
                  AND {column} != '' AND category = 'ALL' AND party = 'ALL' AND as_of = ?
                GROUP BY area, measure""",
            (election, geography, as_of),
        ):
            out.setdefault(r["area"], {})[r["measure"]] = r["v"]
        return out

    counties = _areas("county", "county")
    for county in sorted(CANONICAL_COUNTIES):
        counties.setdefault(county, {})
    districts = _areas("congressional", "district")

    comparison = []
    for row in elections(conn):
        other = same_day_statewide(conn, row["code"])
        if other is not None:
            if not certified:
                # a running election lines up with the others' same early-voting days
                theirs = _statewide(conn, row["code"], "same-day", other["as_of"])
                other["through"] = sum(
                    theirs.get(f"{kind}-day-{n}", 0)
                    for kind in ("new", "addrchg")
                    for n in range(1, through + 1)
                )
            comparison.append(
                {
                    "code": row["code"],
                    "slug": row["slug"],
                    "name": row["name"],
                    "current": row["code"] == election,
                    "final": row["code"] in ELECTIONS and ELECTIONS[row["code"]].certified,
                    **other,
                }
            )
    return {
        **state,
        "certified": certified,
        "through": through,
        "days": days,
        "unitemized_addrchg": unitemized if unitemized > 0 else 0,
        "parties": parties,
        "party_gap": state["new"] - sum(p["new"] for p in parties) if parties else 0,
        "counties": [
            {"county": county, **_same_day_cells(c)} for county, c in sorted(counties.items())
        ],
        "districts": [
            {"district": district_label(d), **_same_day_cells(c)}
            for d, c in sorted(districts.items(), key=lambda kv: district_sort(kv[0]))
        ],
        "comparison": comparison,
    }


def _ratio(part: int | None, whole: int | None) -> float | None:
    return part / whole if part is not None and whole else None


# --- the certified (final) election figures ----------------------------------------------------

CERTIFIED_CANVASS_FAMILIES = ("county-canvass", "votes-accepted")

# The certified record families the page tables read. A certified election's pages
# show its figures of record — the canvass, the accepted-ballot count, the certified
# mail-in and request reports, and the official turnout sheets — while the
# campaign-time tracking files (sent-returned, early-voting, left-to-count) stay in the
# archive and off the pages. The same-day counts, which no certified report replaces,
# have a page of their own (same_day).
# Downloads gate differently: the pipeline's may_publish (UNOFFICIAL_TALLY_FAMILIES)
# still lets a certified election publish its certified sent-returned CSVs. The two
# lists differ on purpose — page tables read figures of record; the archive keeps the
# campaign-time files.
CERTIFIED_PAGE_FAMILIES = (
    "county-canvass",
    "votes-accepted",
    "mail-voting",
    "requests",
    "official-turnout",
)


def _family_state(
    conn: sqlite3.Connection, election: str, family: str, as_of: str
) -> dict[str, int]:
    """The state's counts for one certified family at one snapshot: summed over the
    counties, at the row the county's own Total printed (the eligible workbooks publish
    a row per party plus the Total column; the certified reports' single rows carry
    'ALL' already) — the printed state rows are checked at parse time.
    """
    return {
        r["measure"]: r["v"]
        for r in conn.execute(
            """SELECT measure, SUM(value) AS v FROM turnout_counts
               WHERE election = ? AND family = ? AND geography = 'county'
                 AND county != '' AND district = '' AND category = 'ALL'
                 AND party = 'ALL'
                 AND as_of = ?
               GROUP BY measure""",
            (election, family, as_of),
        )
    }


def _family_county(
    conn: sqlite3.Connection, election: str, family: str, county: str, as_of: str
) -> dict[str, int]:
    """One county's counts for one certified family at one snapshot, at the row the
    county's Total printed (see _family_state)."""
    return _area_measures(conn, election, family, "county", county, as_of)


def certified_headline(conn: sqlite3.Connection, election: str) -> dict:
    """A certified election's statewide finals: ballots cast and counted, the four
    modes with their shares, and the eligible-voter totals where the SBE's denominator
    files have republished.

    Every figure is summed from the county rows at each family's latest snapshot;
    the printed state rows were checked against these at parse time and are not stored.
    """
    dates = {
        r[0]: _snapshot_dates(conn, election, r[0])[-1]
        for r in conn.execute(
            "SELECT DISTINCT family FROM turnout_counts WHERE election = ?", (election,)
        )
    }
    out: dict = {"as_ofs": dates}
    canvass = (
        _family_state(conn, election, "county-canvass", dates["county-canvass"])
        if "county-canvass" in dates
        else {}
    )
    accepted = (
        _family_state(conn, election, "votes-accepted", dates["votes-accepted"])
        if "votes-accepted" in dates
        else {}
    )
    out["cast"] = canvass.get("total")
    out["counted"] = accepted.get("total")
    for family, measures in (
        ("mail-voting", ("sent", "received", "accepted", "rejected")),
        ("requests", ("total",)),
    ):
        if family in dates:
            state = _family_state(conn, election, family, dates[family])
            out[family] = {m: state.get(m) for m in measures}
    by_mode = {
        m: {
            "cast": canvass.get(m),
            "counted": accepted.get(m),
            "share": (
                canvass[m] / canvass["total"]
                if canvass.get("total") and canvass.get(m) is not None
                else None
            ),
        }
        for m in _MODES
        if m in canvass or m in accepted
    }
    out["by_mode"] = by_mode
    # the board's own printed percentage: its official turnout sheet's ballots cast
    # over the eligible voters the sheet itself prints (both summed from the county
    # rows the parse checked against its printed state rows). The sheet's register is
    # what the board computed its percentage over — for the 2024-era sheets, active
    # registration; the guide's construction below is the fallback while the sheet has
    # not republished.
    if sheet_dates := dates.get("official-turnout"):
        sheet = _family_state(conn, election, "official-turnout", sheet_dates)
        sheet_modes = sum(sheet.get(m) or 0 for m in _MODES)
        if sheet.get("eligible") and sheet_modes:
            out["turnout"] = {
                "value": sheet_modes / sheet["eligible"],
                "as_of": sheet_dates,
                "printed": True,
            }
    if "eligible-active" in dates:
        active = _family_state(conn, election, "eligible-active", dates["eligible-active"])
        inactive = (
            _family_state(conn, election, "eligible-inactive", dates["eligible-inactive"])
            if "eligible-inactive" in dates
            else {}
        )
        # a turnout percentage claims an "active and inactive together" denominator;
        # show it only once both parts are published
        if active.get("active") is not None and inactive.get("inactive") is not None:
            eligible = active["active"] + inactive["inactive"]
            eligible_dates = max(
                dates["eligible-active"],
                dates.get("eligible-inactive", ""),
            )
            out["eligible"] = {
                "active": active.get("active"),
                "inactive": inactive.get("inactive"),
                "total": eligible,
                "as_of": eligible_dates,
            }
            if out["cast"] and "turnout" not in out:
                out["turnout"] = {
                    "value": out["cast"] / eligible,
                    "as_of": eligible_dates,
                    "printed": False,
                }
    return out


def certified_county_turnout(
    conn: sqlite3.Connection, election: str, as_of: str | None
) -> dict[str, float]:
    """Turnout by county from the State Board's official turnout sheet: ballots in the four
    modes as a percent of eligible voters. Empty when the election has no such sheet."""
    if not as_of:
        return {}
    counties = [
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT county FROM turnout_counts
               WHERE election = ? AND family = 'official-turnout' AND geography = 'county'
                 AND county != '' AND as_of = ?""",
            (election, as_of),
        )
    ]
    out = {}
    for county in counties:
        sheet = _family_county(conn, election, "official-turnout", county, as_of)
        modes = sum(sheet.get(m) or 0 for m in _MODES)
        if sheet.get("eligible") and modes:
            out[county] = 100 * modes / sheet["eligible"]
    return out


def certified_county_rows(
    conn: sqlite3.Connection, election: str, dates: dict[str, str]
) -> list[dict]:
    """One sortable row per county for a certified election, joining every published
    family at that family's own snapshot: ballots by mode, the mail-in figures, and,
    where the official turnout sheet is published, its eligible voters and the turnout
    percentage it gives (its ballots by mode over them)."""
    counties = sorted(
        {
            r[0]
            for r in conn.execute(
                """SELECT DISTINCT county FROM turnout_counts
                   WHERE election = ? AND geography = 'county' AND county != ''
                     AND district = '' AND category = 'ALL'
                     AND as_of IN (?,?,?,?)""",
                (
                    election,
                    dates.get("county-canvass", ""),
                    dates.get("votes-accepted", ""),
                    dates.get("mail-voting", ""),
                    dates.get("eligible-active", ""),
                ),
            )
        }
    )
    out: list[dict] = []
    for county in counties:
        canvass = _family_county(
            conn, election, "county-canvass", county, dates.get("county-canvass", "")
        )
        accepted = _family_county(
            conn, election, "votes-accepted", county, dates.get("votes-accepted", "")
        )
        mail_voting = (
            _family_county(
                conn, election, "mail-voting", county, dates.get("mail-voting", "") or ""
            )
            if "mail-voting" in dates
            else {}
        )
        requests = _family_county(conn, election, "requests", county, dates.get("requests", ""))
        sheet = (
            _family_county(conn, election, "official-turnout", county, dates["official-turnout"])
            if dates.get("official-turnout")
            else {}
        )
        if not canvass and not accepted and not mail_voting:
            continue
        sheet_cast = sum(sheet.get(m) or 0 for m in _MODES)
        out.append(
            {
                "county": county,
                "cast": canvass.get("total"),
                "counted": accepted.get("total"),
                "by_mode": {m: canvass.get(m) for m in _MODES if m in canvass},
                "counted_by_mode": {m: accepted.get(m) for m in _MODES if m in accepted},
                # the official turnout sheet's eligible voters, and its ballots by mode
                # over them: the board's own county percentage, as on the district pages
                "eligible": sheet.get("eligible"),
                "turnout": sheet_cast / sheet["eligible"] if sheet.get("eligible") else None,
                "mail_voting": {
                    "requests": requests.get("total"),
                    "sent": mail_voting.get("sent"),
                    "received": mail_voting.get("received"),
                    "accepted": mail_voting.get("accepted"),
                    "rejected": mail_voting.get("rejected"),
                },
            }
        )
    return out


def certified_district_rows(
    conn: sqlite3.Connection,
    election: str,
    dates: dict[str, str],
    geography: str = "congressional",
) -> list[dict]:
    """One sortable row per congressional or legislative district for a certified
    election: the official turnout sheet's ballots by mode and eligible figure, plus the
    certified envelope counts and counted ballots where a certified report carries the
    district grain.

    Each sheet's modes over its own printed eligible are that district's turnout
    share — the board computes the statewide percentage the same way. The campaign-
    time tallies at this grain (sent-returned, early-voting, same-day) stay off the
    page (see CERTIFIED_PAGE_FAMILIES); Undetermined sorts last and, its sheet having
    no eligible voters, prints no percentage.
    """
    wanted = {f: dates[f] for f in CERTIFIED_PAGE_FAMILIES if dates.get(f)}
    if not (areas := _district_areas(conn, election, wanted, geography)):
        return []
    out: list[dict] = []
    for label, spellings in sorted(
        areas.items(), key=lambda kv: district_sort(next(iter(kv[1].values())))
    ):
        sheet = (
            _area_measures(
                conn,
                election,
                "official-turnout",
                geography,
                spellings["official-turnout"],
                wanted["official-turnout"],
            )
            if "official-turnout" in spellings
            else {}
        )
        counted = (
            _area_measures(
                conn,
                election,
                "votes-accepted",
                geography,
                spellings["votes-accepted"],
                wanted["votes-accepted"],
            )
            if "votes-accepted" in spellings
            else {}
        )
        envelopes = (
            _area_cells(
                conn,
                election,
                "mail-voting",
                geography,
                spellings["mail-voting"],
                wanted["mail-voting"],
            )
            if "mail-voting" in spellings
            else {}
        )
        if not sheet and not counted and not envelopes:
            continue
        cast = sum(sheet.get(m) or 0 for m in _MODES) if sheet else None
        out.append(
            {
                "district": label,
                "cast": cast,
                "by_mode": {m: sheet[m] for m in _MODES if m in sheet},
                "eligible": sheet.get("eligible"),
                "turnout": cast / sheet["eligible"] if sheet.get("eligible") else None,
                "counted": counted.get("total"),
                "mail_voting": {
                    "accepted": envelopes.get(("ALL", "accepted")),
                    "rejected": envelopes.get(("ALL", "rejected")),
                },
            }
        )
    return out


def publishable_geographies(conn: sqlite3.Connection, election: str) -> list[str]:
    """The geography subpages to publish for an election, in page order: some report
    family has rows at that grain and, for a certified election, the family is one of
    its figures of record — the campaign-time tallies stay in the archive."""
    certified = election in ELECTIONS and ELECTIONS[election].certified
    out: list[str] = []
    for geography in _GEOGRAPHY_FILTERS:
        column = _GEOGRAPHY_FILTERS[geography][0]
        families = {
            r[0]
            for r in conn.execute(
                f"""SELECT DISTINCT family FROM turnout_counts
                    WHERE election = ? AND geography = ?
                      AND {column} != '' AND category = 'ALL'""",
                (election, geography),
            )
        }
        if certified:
            families &= set(CERTIFIED_PAGE_FAMILIES)
        if families:
            out.append(geography)
    return out


def rejection_reason_rows(
    conn: sqlite3.Connection, election: str, family: str, as_of: str
) -> list[dict]:
    """A certified family's printed rejection breakdown, one row per reason."""
    return [
        {
            "reason": r["category"],
            "value": r["v"],
        }
        for r in conn.execute(
            """SELECT category, SUM(value) AS v FROM turnout_counts
               WHERE election = ? AND family = ? AND geography = 'county'
                 AND county = '' AND district = '' AND category != 'ALL'
                 AND measure = 'rejected' AND as_of = ?
               GROUP BY category ORDER BY v DESC, category""",
            (election, family, as_of),
        )
    ]
