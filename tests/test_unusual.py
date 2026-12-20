"""Tests for the unusual-election metric's arithmetic (scripts/unusual/analyze.py)."""

from __future__ import annotations

import math
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "unusual"))
import analyze as un  # noqa: E402

from skipjack.web.db import DB_PATH  # noqa: E402


def row(county, election, measure, rel, band=0):
    return {"county": county, "election": election, "measure": measure, "rel": rel,
            "band": band}  # fmt: skip


def test_relative_values():
    assert un.relative("diff", 53.2, 52.0, None) == pytest.approx(1.2)
    assert un.relative("log", 4.6, 2.3, None) == pytest.approx(math.log(2))
    assert un.relative("median", 10.0, None, 5.7) == pytest.approx(4.3)


def test_cycles_and_kinds():
    assert [un.cycle(c) for c in ("GG26", "PG24", "GP26", "PP24")] == ["GG", "PG", "GP", "PP"]
    assert un.kind("PG24") == "general" and un.kind("GP26") == "primary"


def test_surprise_needs_two_earlier_elections_of_the_cycle():
    rows = [
        row("A", "GG10", "turnout", 1.0),
        row("A", "GG14", "turnout", 3.0),
        row("A", "PG12", "turnout", 50.0),  # another cycle: never part of GG's history
        row("A", "GG18", "turnout", 6.0),
    ]
    un.surprises(rows)
    by = {r["election"]: r for r in rows}
    assert by["GG14"]["d"] is None and by["GG14"]["priors"] == 1
    assert by["GG18"]["priors"] == 2
    assert by["GG18"]["expected"] == pytest.approx(2.0)
    assert by["GG18"]["d"] == pytest.approx(4.0)
    assert by["GG18"]["d_previous"] == pytest.approx(3.0)
    assert by["PG12"]["d"] is None


def test_percentile_z():
    pool = [0.1 * i for i in range(1, 21)]  # moves of 0.1 to 2.0
    # the middle of the pool's sizes is a middling z; the biggest stops short of infinity
    assert abs(un.percentile_z(1.05, pool)) < 1.0
    top = un.percentile_z(5.0, pool)
    assert 2.0 < top < 3.0
    assert un.percentile_z(-5.0, pool) == pytest.approx(-top)
    assert un.bigger_than(1.96) == 95


def test_spreads_pool_by_measure_kind_and_size_band():
    rows = []
    for i in range(12):
        rows.append({**row(f"S{i}", "GG18", "turnout", 0, band=0), "d": float(i)})
        rows.append({**row(f"L{i}", "GG18", "turnout", 0, band=2), "d": 10.0 * i})
    rows.append({**row("X", "GP18", "turnout", 0, band=0), "d": 3.0})  # a primary: its own
    un.standardize(rows)
    small = next(r for r in rows if r["county"] == "S11")
    large = next(r for r in rows if r["county"] == "L11")
    assert small["pool"] == large["pool"] == 12
    assert small["z"] == pytest.approx(large["z"])  # each ranked within its own band
    assert next(r for r in rows if r["county"] == "X")["z"] is None  # pool under MIN_POOL


def test_score_leaves_a_missing_measure_out():
    rows = [
        {**row("A", "GG26", m, 0), "z": z}
        for m, z in (("turnout", 2.0), ("lean", 0.0), ("mail", 0.0), ("early", 0.0))
    ]
    rows.append({**row("A", "GG26", "ticket", 0), "z": None})
    rows += [{**row("B", "GG26", m, 0), "z": 1.0} for m in ("turnout", "lean", "mail")]
    (a,) = un.scores(rows)  # B has three measures, under MIN_MEASURES
    assert a["measures"] == 4
    assert a["score"] == pytest.approx(1.0)  # sqrt(4 / 4)
    assert a["flagged"] == 1
    assert a["drivers"][0]["measure"] == "turnout"


def test_size_bands():
    b = un.bands({c: n for c, n in zip("abcdef", (6, 5, 4, 3, 2, 1), strict=True)})
    assert b == {"f": 0, "e": 0, "d": 1, "c": 1, "b": 2, "a": 2}


@pytest.mark.skipif(not DB_PATH.exists(), reason="skipjack.db is not built")
def test_charles_2026_from_the_database():
    rows, scored = un.build(sqlite3.connect(DB_PATH))
    charles = {
        r["measure"]: r for r in rows if r["county"] == "Charles" and r["election"] == "GG26"
    }
    assert charles["turnout"]["value"] == pytest.approx(100 * 70215 / 132065)
    assert charles["lean"]["value"] == pytest.approx(49.2)
    assert charles["lean"]["rel"] == pytest.approx(14.1)
    s = next(s for s in scored if s["county"] == "Charles" and s["election"] == "GG26")
    assert s["measures"] == 8
    assert "Charles, GG26: score" in un.report(s)
    # every measure ranks about 5% of its moves at |z| >= 2
    for m in un.MEASURES:
        zs = [r["z"] for r in rows if r["measure"] == m and r["z"] is not None]
        assert 0.03 <= sum(abs(z) >= 2 for z in zs) / len(zs) <= 0.07, m
