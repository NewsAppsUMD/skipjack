"""How unusual a county's election was, by its own history.

Each county-election is scored against the county's earlier elections of the same cycle: a
governor-year general against the governor-year generals before it, a presidential primary
against the presidential primaries, and so on.

**Relative value.** Every measure is first taken against the state, so a swing that moved all
of Maryland flags no county: turnout, lean and skipping the House race as the county minus
the state, in points; the shares voting by mail and early and the rejection rates as the log
of the county's value over the state's, since their levels changed many times over; the
ticket gap, which has no statewide value, as the county's minus the median county's.

**Surprise.** The relative value minus its mean over the county's earlier elections of the
cycle (``expected``). A county-election needs at least ``MIN_PRIORS`` of them to be scored.

**Ranking.** A county has at most four earlier elections of a cycle, too few to say how much
it usually moves. So each surprise is ranked by size among every county's surprises on the
same measure in the same kind of election (general or primary), within its size band of
counties, and the rank is turned into a z on the normal scale (``percentile_z``): a move
bigger than 95% of its pool is about 1.96. Every measure then counts the same.

**Score.** The root mean square of a county-election's ``z`` over the measures it has (at
least ``MIN_MEASURES``), with the count at or beyond ``FLAG``, the measures that drove it, and
its percentile among county-elections of its kind.

Run from the repository root, after ``make build-db``::

    uv run python scripts/unusual/analyze.py
    uv run python scripts/unusual/analyze.py Charles GG26   # one county-election in words

Writes, in ``scripts/unusual/out/``: ``measures.csv`` (one row per county, election and
measure), ``scores.csv`` (one row per county-election) and ``checks.md`` (the checks
the write-up quotes).
"""

from __future__ import annotations

import csv
import math
import sqlite3
import statistics
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
MIN_PRIORS = 2
FLAG = 2.0
MIN_MEASURES = 4  # a county-election scored on fewer measures than this gets no score
MIN_POOL = 10  # fewer moves than this to rank against and a measure is not scored
BANDS = 3  # size bands of counties, each pooling its own spread
SMALL_BASE = 50  # fewer ballots than this and a county's rejection rate is left out

# measure: (label, unit, kind of relative value)
MEASURES = {
    "turnout": ("Turnout", "pts", "diff"),
    "turnout_dem": ("Democratic primary turnout", "pts", "diff"),
    "turnout_rep": ("Republican primary turnout", "pts", "diff"),
    "lean": ("Partisan lean", "pts", "diff"),
    "mail": ("Share voting by mail", "ratio", "log"),
    "early": ("Share voting early", "ratio", "log"),
    "rolloff": ("Skipped the U.S. House race", "pts", "diff"),
    "ticket": ("Ticket-splitting", "pts", "median"),
    "mail_rejected": ("Mail-in ballots rejected", "ratio", "log"),
    "provisional_rejected": ("Provisional ballots rejected", "ratio", "log"),
}
GROUPS = {
    "turnout": "turnout",
    "turnout_dem": "turnout",
    "turnout_rep": "turnout",
    "lean": "lean",
    "mail": "methods",
    "early": "methods",
    "rolloff": "ticket",
    "ticket": "ticket",
    "mail_rejected": "rejections",
    "provisional_rejected": "rejections",
}
HOUSE = ("U.S. Congress", "Rep in Congress", "Representative in Congress")
TOP = {"G": "Governor / Lt. Governor", "P": "President - Vice Pres"}
PRIMARY_PARTIES = {"dem": "DEM", "rep": "REP"}
# the 2020 primary's own vote types, which vote_methods (generals only) does not place: it was
# held by mail, with in-person voting on Election Day only
PRIMARY_STEMS = {"vote_by_mail": "mail", "in_person_voting": "election_day"}


# --- the arithmetic (tested in tests/test_unusual.py) -----------------------------------


def cycle(code: str) -> str:
    """The elections a code is compared with: GG, PG, GP or PP."""
    return code[:2]


def kind(code: str) -> str:
    return "general" if code[1] == "G" else "primary"


def year(code: str) -> int:
    return 2000 + int(code[2:])


def relative(how: str, value: float, state: float | None, median: float | None) -> float:
    if how == "diff":
        return value - state
    if how == "log":
        return math.log(value / state)
    return value - median


def typical(values: list[float]) -> float | None:
    """The median size of a move: half of the pool moved less than this, half more."""
    return statistics.median(abs(v) for v in values) if values else None


def percentile_z(value: float, pool: list[float]) -> float:
    """How a move ranks among the pool's moves by size, as a z on the normal scale, signed
    by its direction: a move bigger than 95% of the pool's is about 1.96. Ties count half,
    and the rank stops half a row short of the ends, so no move is infinite."""
    a = abs(value)
    below = sum(abs(v) < a for v in pool) + 0.5 * sum(abs(v) == a for v in pool)
    n = len(pool)
    share = min(max(below / n, 0.5 / n), 1 - 0.5 / n)
    z = statistics.NormalDist().inv_cdf(0.5 + share / 2)
    return math.copysign(z, value)


def surprises(rows: list[dict]) -> list[dict]:
    """Fill ``expected``, ``previous``, ``priors`` and ``d`` on each row with a relative
    value (``rel``), from the same county's and measure's earlier elections of its cycle."""
    history: dict[tuple, list[dict]] = {}
    for r in sorted(rows, key=lambda r: year(r["election"])):
        key = (r["county"], r["measure"], cycle(r["election"]))
        earlier = history.setdefault(key, [])
        r["priors"] = len(earlier)
        if len(earlier) >= MIN_PRIORS:
            r["expected"] = statistics.fmean(e["rel"] for e in earlier)
            r["previous"] = earlier[-1]["rel"]
            r["d"] = r["rel"] - r["expected"]
            r["d_previous"] = r["rel"] - r["previous"]
        else:
            r["expected"] = r["previous"] = r["d"] = r["d_previous"] = None
        earlier.append(r)
    return rows


def _pool(r: dict) -> tuple:
    """The rows a row's spread is pooled over: one measure, one kind of election, one size
    band of counties (a small county's rates are noisier, so it is judged against how small
    counties ordinarily move)."""
    return (r["measure"], kind(r["election"]), r.get("band"))


def pools(rows: list[dict], field: str = "d") -> dict[tuple, list[float]]:
    """Every scored move of ``field``, per measure, kind of election and size band."""
    out: dict[tuple, list[float]] = {}
    for r in rows:
        if r[field] is not None:
            out.setdefault(_pool(r), []).append(r[field])
    return out


def bands(sizes: dict[str, int], n: int = BANDS) -> dict[str, int]:
    """Each county's size band, 0 the smallest: the counties ranked by size and cut into
    ``n`` bands as even as the count allows."""
    ranked = sorted(sizes, key=lambda c: (sizes[c], c))
    return {c: i * n // len(ranked) for i, c in enumerate(ranked)}


def standardize(rows: list[dict], field: str = "d", out: str = "z") -> list[dict]:
    """Fill ``out`` with each move's percentile z within its pool, and (for z) the pool's
    typical move and size. A pool of fewer than MIN_POOL moves scores nothing."""
    found = pools(rows, field)
    for r in rows:
        pool = found.get(_pool(r), [])
        ok = r[field] is not None and len(pool) >= MIN_POOL
        r[out] = percentile_z(r[field], pool) if ok else None
        if out == "z":
            r["typical"] = typical(pool) if ok else None
            r["pool"] = len(pool)
    return rows


def scores(rows: list[dict], z: str = "z", skip: set[str] = frozenset()) -> list[dict]:
    """One row per county-election with at least MIN_MEASURES scored measures: the root mean
    square of its z's (a missing measure is left out, not counted as zero), how many reach
    FLAG, its measures from the most unusual down, and ``percentile``: the share of
    county-elections of its kind (general or primary) with a lower score."""
    by: dict[tuple, list[dict]] = {}
    for r in rows:
        if r[z] is not None and r["measure"] not in skip:
            by.setdefault((r["county"], r["election"]), []).append(r)
    out = []
    for (county, code), rs in by.items():
        if len(rs) < MIN_MEASURES:
            continue
        rs = sorted(rs, key=lambda r: -abs(r[z]))
        out.append(
            {
                "county": county,
                "election": code,
                "score": math.sqrt(statistics.fmean(r[z] ** 2 for r in rs)),
                "measures": len(rs),
                "flagged": sum(abs(r[z]) >= FLAG for r in rs),
                "drivers": rs,
            }
        )
    for k in ("general", "primary"):
        mine = [s["score"] for s in out if kind(s["election"]) == k]
        for s in out:
            if kind(s["election"]) == k:
                s["percentile"] = round(100 * sum(x < s["score"] for x in mine) / len(mine))
    return sorted(out, key=lambda s: -s["score"])


# --- the measures ----------------------------------------------------------------------


def _registration(conn: sqlite3.Connection, code: str, election_day: str) -> dict:
    """Active voters by (county, party) in the latest monthly report before the election's
    month: the board reports at the start of the month."""
    month = conn.execute(
        "SELECT MAX(report_date) FROM voter_registration WHERE report_date < ?",
        (election_day[:7],),
    ).fetchone()[0]
    out: dict[tuple, int] = {}
    if month is None:
        return out
    for county, party, n in conn.execute(
        "SELECT county, party, SUM(active_voters) FROM voter_registration "
        "WHERE report_date = ? GROUP BY 1, 2",
        (month,),
    ):
        out[(county, party)] = n
    return out


def _sum(conn: sqlite3.Connection, code: str, party_file: str, offices: tuple) -> dict:
    marks = ",".join("?" * len(offices))
    return dict(
        conn.execute(
            f"SELECT county, SUM(total_votes) FROM results_county "  # noqa: S608
            f"WHERE election = ? AND party_file = ? AND office IN ({marks}) GROUP BY 1",
            (code, party_file, *offices),
        ).fetchall()
    )


def _methods(conn: sqlite3.Connection, code: str, party_files: tuple) -> dict:
    """Votes by method in the top contest, per county."""
    from skipjack.web.vote_methods import METHODS, method_of

    marks = ",".join("?" * len(party_files))
    out: dict[str, dict] = {}
    for county, stem, votes in conn.execute(
        f"""SELECT c.county, v.vote_type, SUM(v.votes)
            FROM results_county c JOIN results_votes v ON v.result_id = c.id
            WHERE c.election = ? AND c.office = ? AND c.party_file IN ({marks})
            GROUP BY 1, 2""",  # noqa: S608
        (code, TOP[code[0]], *party_files),
    ):
        cell = out.setdefault(county, dict.fromkeys(METHODS, 0))
        cell[PRIMARY_STEMS.get(stem) or method_of(stem)] += votes or 0
    return out


def _share_rows(code, measure, parts: dict, wholes: dict, out: list, base_min: int = 1):
    """A share per county and its state value, from ``parts`` over ``wholes`` (per county)."""
    counties = [c for c in wholes if wholes[c] and c in parts]
    if not counties:
        return
    state = 100 * sum(parts[c] for c in counties) / sum(wholes[c] for c in counties)
    if MEASURES[measure][2] == "log" and not state:
        return  # none statewide (no early voting in the 2020 primary): no ratio to take
    for c in counties:
        if wholes[c] < base_min:
            continue
        if MEASURES[measure][2] == "log":  # half a vote keeps a county with none off log(0)
            value = 100 * (parts[c] + 0.5) / (wholes[c] + 1)
        else:
            value = 100 * parts[c] / wholes[c]
        out.append(_row(c, code, measure, value, state, wholes[c]))


def _row(county, code, measure, value, state, base) -> dict:
    return {
        "county": county,
        "election": code,
        "measure": measure,
        "value": value,
        "state": state,
        "base": base,
    }


def measure_rows(conn: sqlite3.Connection) -> list[dict]:
    from skipjack.pipeline.results import COUNTY_CODES
    from skipjack.web import rejections, results_trends
    from skipjack.web.results import slugify

    counties = list(COUNTY_CODES.values())
    elections = [e for e in results_trends.elections(conn) if not e["unofficial"]]
    out: list[dict] = []

    for e in elections:
        code = e["code"]
        reg = _registration(conn, code, e["election_day"])
        if e["kind"] == "general":
            top = _sum(conn, code, "all", (TOP[code[0]],))
            if reg:
                active = {c: sum(n for (k, _), n in reg.items() if k == c) for c in counties}
                _share_rows(code, "turnout", top, active, out)
            house = _sum(conn, code, "all", HOUSE)
            skipped = {c: max(top[c] - house.get(c, 0), 0) for c in top}
            _share_rows(code, "rolloff", skipped, top, out)
            methods = _methods(conn, code, ("all",))
        else:
            for pf, party in PRIMARY_PARTIES.items():
                ballots = _sum(conn, code, pf, (TOP[code[0]],))
                if reg and ballots:
                    active = {c: reg.get((c, party), 0) for c in counties}
                    _share_rows(code, f"turnout_{pf}", ballots, active, out)
            methods = _methods(conn, code, tuple(PRIMARY_PARTIES))
        totals = {c: sum(v.values()) for c, v in methods.items()}
        for m in ("mail", "early"):
            _share_rows(code, m, {c: v[m] for c, v in methods.items()}, totals, out)

    # lean and ticket-splitting, from the county results-over-time analysis
    cache: dict = {}
    gaps: dict[str, list] = {}
    for county in counties:
        t = results_trends.county_trends(conn, slugify(county), cache)
        if t is None:
            continue
        for point in t["summary"]["top"]:
            if point and point.get("lean") is not None and not point["unofficial"]:
                margin = point["margin"]
                out.append(
                    _row(
                        county,
                        point["election"],
                        "lean",
                        margin,
                        margin - point["lean"],
                        point["total"],
                    )  # fmt: skip
                )
        for g, gap in zip(t["generals"], t["summary"]["ticket_gap"], strict=True):
            if gap and gap["compared"] and not g["unofficial"]:
                # the mean distance, whichever way each office ran from the top of the ticket
                spread = statistics.fmean(abs(o["gap"]) for o in gap["offices"])
                gaps.setdefault(g["code"], []).append((county, spread, gap))
    for code, rows in gaps.items():
        for county, v, gap in rows:
            r = _row(county, code, "ticket", v, None, gap["compared"])
            r["median"] = statistics.median(x for _, x, _ in rows)
            out.append(r)

    # rejections
    data = rejections.load(conn)
    for fam, measure in ((rejections.MAIL, "mail_rejected"),
                         (rejections.PROVISIONAL, "provisional_rejected")):  # fmt: skip
        state = data["places"][0][fam]
        for p in data["places"][1:]:
            for e, r, s in zip(data["elections"], p[fam], state, strict=True):
                if not r or not s or r["base"] < SMALL_BASE:
                    continue
                # half a ballot keeps a county with none rejected off log(0)
                rate = 100 * (r["rejected"] + 0.5) / (r["base"] + 1)
                out.append(_row(p["name"], e["code"], measure, rate, s["rate"], r["base"]))

    # size bands from active voters in the latest report
    latest = conn.execute("SELECT MAX(report_date) FROM voter_registration").fetchone()[0]
    sizes = dict(
        conn.execute(
            "SELECT county, SUM(active_voters) FROM voter_registration "
            "WHERE report_date = ? GROUP BY 1",
            (latest,),
        ).fetchall()
    )
    band = bands({c: sizes.get(c, 0) for c in counties})
    for r in out:
        r["band"] = band[r["county"]]
        r["rel"] = relative(MEASURES[r["measure"]][2], r["value"], r["state"], r.get("median"))
    return out


# --- the words ---------------------------------------------------------------------------


def label(measure: str) -> str:
    return MEASURES[measure][0]


def _num(measure: str, v: float) -> str:
    return f"{v:.2f}%" if v < 1 else f"{v:.1f}%"


def bigger_than(z: float) -> int:
    """The share of the pool's moves, in percent, that this one is bigger than."""
    return round(100 * (2 * statistics.NormalDist().cdf(abs(z)) - 1))


def sentence(r: dict) -> str:
    """One measure of one county-election, in words with its inputs."""
    m = r["measure"]
    how = MEASURES[m][2]
    if how == "log":
        now = (
            f"{_num(m, r['value'])} against {_num(m, r['state'])} statewide, "
            f"{math.exp(r['rel']):.2f} times the state's"
        )
        before = f"{math.exp(r['expected']):.2f} times"
    elif m == "lean":
        now = (
            f"a Democratic margin of {r['value']:+.1f} points against {r['state']:+.1f} "
            f"statewide, {r['rel']:+.1f} points"
        )
        before = f"{r['expected']:+.1f} points"
    else:
        ref = "the median county" if how == "median" else "the state"
        ref_v = r["median"] if how == "median" else r["state"]
        now = f"{r['value']:.1f}% against {ref_v:.1f}% for {ref}, {r['rel']:+.1f} points"
        before = f"{r['expected']:+.1f} points"
    return (
        f"{label(m)}: {now}; in its {r['priors']} earlier {r['cycle_word']} it averaged "
        f"{before}. A bigger move than {bigger_than(r['z'])}% of the {r['pool']} moves of "
        f"counties its size on this measure (z = {r['z']:+.1f})."
    )


CYCLE_WORDS = {
    "GG": "governor-year generals",
    "PG": "presidential generals",
    "GP": "governor-year primaries",
    "PP": "presidential primaries",
}


def report(score: dict) -> str:
    lines = [
        f"{score['county']}, {score['election']}: score {score['score']:.2f} over "
        f"{score['measures']} measures, {score['flagged']} at |z| >= {FLAG:g}; more unusual "
        f"than {score['percentile']}% of {kind(score['election'])}s scored."
    ]
    for r in score["drivers"]:
        r["cycle_word"] = CYCLE_WORDS[cycle(r["election"])]
        lines.append("  - " + sentence(r))
    return "\n".join(lines)


# --- run ---------------------------------------------------------------------------------


def build(conn: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    rows = measure_rows(conn)
    surprises(rows)
    standardize(rows)
    standardize(rows, "d_previous", "z_previous")
    return rows, scores(rows)


def write(rows: list[dict], scored: list[dict]) -> None:
    OUT.mkdir(exist_ok=True)
    fields = ["county", "election", "measure", "value", "state", "base", "rel", "priors",
              "expected", "previous", "d", "typical", "pool", "band", "z", "z_previous"]  # fmt: skip
    with (OUT / "measures.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fields, extrasaction="ignore")
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["county"], year(r["election"]), r["election"])):
            w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()})
    with (OUT / "scores.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["county", "election", "score", "percentile", "measures", "flagged",
                    "drivers"])  # fmt: skip
        for s in scored:
            top = "; ".join(f"{r['measure']} {r['z']:+.1f}" for r in s["drivers"][:3])
            w.writerow([s["county"], s["election"], round(s["score"], 3), s["percentile"],
                        s["measures"], s["flagged"], top])  # fmt: skip
    (OUT / "checks.md").write_text(checks(rows, scored))


def _spearman(x: list[float], y: list[float]) -> float:
    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        out = [0] * len(v)
        for k, i in enumerate(order):
            out[i] = k
        return out

    return statistics.correlation(rank(x), rank(y))


def checks(rows: list[dict], scored: list[dict]) -> str:
    """The checks the write-up quotes, as markdown."""
    zs = [r for r in rows if r["z"] is not None]
    lines = ["# Checks", "", "## Share of moves at |z| >= 2 (about 5% by construction)", ""]
    lines += ["| Measure | Scored | At abs z >= 2 |", "|---|---:|---:|"]
    by: dict[str, list[float]] = {}
    for r in zs:
        by.setdefault(r["measure"], []).append(r["z"])
    for m in MEASURES:
        if m in by:
            v = by[m]
            lines.append(
                f"| {label(m)} | {len(v)} | {sum(abs(x) >= FLAG for x in v) / len(v):.1%} |"
            )
    size = {r["county"]: r["base"] for r in rows if r["measure"] == "turnout"}
    pairs = [(size[s["county"]], s["score"]) for s in scored]
    alt = {(s["county"], s["election"]): s["score"] for s in scores(rows, "z_previous")}
    common = [(s["score"], alt[k]) for s in scored if (k := (s["county"], s["election"])) in alt]
    lines += [
        "",
        "## Stability (Spearman rank correlation of scores)",
        "",
        f"- county size (active voters) against score: {_spearman(*zip(*pairs, strict=True)):+.2f}",
        f"- expected = mean of earlier elections against expected = the previous one: "
        f"{_spearman(*zip(*common, strict=True)):.2f}",
    ]
    base = {(s["county"], s["election"]): s["score"] for s in scored}
    for g in dict.fromkeys(GROUPS.values()):
        skip = {m for m, gg in GROUPS.items() if gg == g}
        without = {(s["county"], s["election"]): s["score"] for s in scores(rows, skip=skip)}
        c = [(base[k], v) for k, v in without.items() if k in base]
        lines.append(f"- without {g}: {_spearman(*zip(*c, strict=True)):.2f}")
    lines += ["", "## Most unusual county-elections", "", "| County | Election | Score | Drivers |",
              "|---|---|---:|---|"]  # fmt: skip
    for s in scored[:20]:
        top = "; ".join(f"{label(r['measure'])} {r['z']:+.1f}" for r in s["drivers"][:3])
        lines.append(f"| {s['county']} | {s['election']} | {s['score']:.2f} | {top} |")
    for code in sorted({s["election"] for s in scored}, key=lambda c: (-year(c), c)):
        if code not in ("GG26", "GP26"):
            continue
        lines += ["", f"## {code}, every county", "", "| Rank | County | Score | Flagged | Drivers |",
                  "|---:|---|---:|---:|---|"]  # fmt: skip
        mine = [s for s in scored if s["election"] == code]
        for i, s in enumerate(mine, 1):
            top = "; ".join(f"{label(r['measure'])} {r['z']:+.1f}" for r in s["drivers"][:2])
            lines.append(f"| {i} | {s['county']} | {s['score']:.2f} | {s['flagged']} | {top} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> None:
    from skipjack.web.db import DB_PATH

    with sqlite3.connect(DB_PATH) as conn:
        rows, scored = build(conn)
    if len(argv) == 2:
        county, code = argv
        hit = next((s for s in scored if s["county"] == county and s["election"] == code), None)
        print(report(hit) if hit else f"{county} {code}: not enough history to score")
        return
    write(rows, scored)
    print(f"{len(rows)} measures, {len(scored)} county-elections scored -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:])
