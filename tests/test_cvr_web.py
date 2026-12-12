"""Tests for the Ballots pages, read from the committed cast vote record aggregates in
data/cvr. Loader tests use small fixture folders; page tests use the committed files and
check consistency against them, so a new `make cvr` run does not break them."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skipjack.web import cvr
from skipjack.web.app import create_app
from skipjack.web.downloads import download_files
from skipjack.web.paths import DATA_DIR

CVR_DIR = DATA_DIR / "cvr"
needs_cvr = pytest.mark.skipif(not (CVR_DIR / "GG26").is_dir(), reason="no cvr aggregates")


@needs_cvr
def test_the_cvr_aggregates_are_offered_for_download():
    files = {f.as_posix() for f in download_files(DATA_DIR)}
    assert "cvr/GG26/straight_ticket.csv" in files
    assert "cvr/analyses/hogan_trump/county.csv" in files
    assert "cvr/README.md" not in files
    r = TestClient(create_app()).get("/downloads/cvr/GG26/straight_ticket.csv")
    assert r.status_code == 200 and r.text.startswith("county,card,")


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _straight(county, card, cards, dem, rep, split, other, two_plus):
    return {
        "county": county, "card": card, "cards": cards, "no_partisan_votes": 0,
        "one_partisan_contest": cards - two_plus, "straight_dem": dem, "straight_rep": rep,
        "split": split, "other": other, "straight_dem_complete": dem,
        "straight_rep_complete": rep, "cards_two_plus_contests": two_plus,
        "straight_dem_share": dem / two_plus, "straight_rep_share": rep / two_plus,
        "split_share": split / two_plus, "other_share": other / two_plus,
    }  # fmt: skip


@pytest.fixture
def cvr_dir(tmp_path):
    d = tmp_path / "cvr"
    _write(d / "GG26" / "straight_ticket.csv", [
        _straight("Allegany", 1, 100, 10, 60, 25, 5, 100),
        _straight("Kent", 1, 50, 30, 10, 8, 2, 50),
        _straight("Maryland", 1, 150, 40, 70, 33, 7, 150),
    ])  # fmt: skip
    with (d / "GG26" / "straight_ticket.csv").open("a") as f:
        f.write("Maryland,2,60,1,59,0,0,0,0,0,0,0,NaN,NaN,NaN,NaN\n")  # card 2: ignored
    (d / "GG26" / "provenance.json").write_text(
        '{"parse_date": "2026-12-11T18:28:22+00:00", "cards": 150, "files": []}'
    )
    (d / "PP24").mkdir(parents=True)
    (d / "PP24" / "provenance.json").write_text('{"parse_date": "2026-12-10T00:00:00+00:00"}')
    (d / "analyses").mkdir()  # not an election
    return d


def test_elections_are_the_folders_with_a_provenance_newest_first(cvr_dir):
    es = cvr.elections(cvr_dir)
    assert [e["code"] for e in es] == ["GG26", "PP24"]
    assert es[0]["slug"] == "gg26" and es[0]["general"] and not es[1]["general"]
    assert es[0]["name"]  # from the results registry
    assert es[0]["as_of"] == "2026-12-11"
    assert es[0]["cards"] == 150 and es[1]["cards"] is None
    assert cvr.election("PP24", cvr_dir)["code"] == "PP24"
    assert cvr.election("GG18", cvr_dir) is None


def test_split_tickets_put_the_state_first_and_sort_counties(cvr_dir):
    t = cvr.split_tickets("GG26", cvr_dir)
    assert t["state"]["county"] == "Maryland"
    assert t["state"]["split_pct"] == pytest.approx(22.0)
    assert [r["county"] for r in t["counties"]] == ["Allegany", "Kent"]
    assert t["counties"][0]["split_pct"] == pytest.approx(25.0)


def test_a_primary_has_no_split_tickets(cvr_dir):
    assert cvr.split_tickets("PP24", cvr_dir) is None


def test_a_missing_column_fails_loudly(cvr_dir):
    p = cvr_dir / "GG26" / "straight_ticket.csv"
    p.write_text("county,card\nMaryland,1\n")
    with pytest.raises(KeyError):
        cvr.split_tickets("GG26", cvr_dir)


@needs_cvr
def test_the_real_split_tickets_match_the_files_shares():
    assert [e["code"] for e in cvr.elections()][:1] == ["GG26"]
    t = cvr.split_tickets("PG24")
    assert t["state"]["split_pct"] == pytest.approx(13.859, abs=0.01)
    assert len(t["counties"]) == 24
    assert [r["county"] for r in t["counties"] if r["early_export"]] == ["Wicomico"]
