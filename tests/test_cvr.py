"""Tests for the cast vote record scripts in scripts/cvr/.

A small workbook built here stands in for the board's: a vote-for-1 contest, a vote-for-3
contest whose second and third columns have blank headers, an overvote printed in every slot,
a write-in, and a second card ("[2]") with only a question on it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import polars as pl
import pytest
from openpyxl import Workbook
from python_calamine import CalamineWorkbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "cvr"))

import candidates  # noqa: E402
import read  # noqa: E402
import tickets  # noqa: E402
import undervotes  # noqa: E402

HEADER = ["Cast Vote Record", "Precinct", "Ballot Style", "Governor / Lt. Governor (500001791)",
          "Attorney General (500001794)", "House of Delegates (36) (500001869)", "", "",
          "Question 1 (5000721)"]  # fmt: skip
GOV_D, GOV_R = "Moore-Miller (10009009.0007160)", "Cox-Krop (10009009.0002680)"
AG_D, AG_R = "Anthony G. Brown (10047087.0001440)", "James B. Rutledge, III (10047087.0002900)"
HD = ["Nevin Crouse (10132172.0005890)", "Steve Arentz (10132172.0003200)",
      "Jeff Ghrist (10132172.0002530)"]  # fmt: skip
Q_FOR = "For the Constitutional Amendment (80001046.0000630)"
ROWS = [
    # straight Democratic, one House pick and two blanks
    [1, "001-001", "001-001", GOV_D, AG_D, HD[0], "undervote", "undervote", ""],
    # split: Cox and Brown; overvote for the House
    [2, "001-001", "001-001", GOV_R, AG_D, "overvote", "overvote", "overvote", ""],
    # straight Republican, all three House picks
    [3, "002-001", "002-001", GOV_R, AG_R, HD[1], HD[2], "undervote", ""],
    # governor only, then a write-in for AG; House left blank
    [4, "002-001", "002-001", GOV_D, "or write-in:", "undervote", "undervote", "undervote", ""],
    # the second card of a ballot: the question only
    [5, "001-001", "001-001 [2]", "", "", "", "", "", Q_FOR],
]


@pytest.fixture
def sheet(tmp_path) -> list[list]:
    wb = Workbook()
    ws = wb.active
    ws.title = "Marked Sheet"
    ws.append(HEADER)
    for r in ROWS:
        ws.append(r)
    path = tmp_path / "15GG26_Prov_CVR_SBE.xlsx"
    wb.save(path)
    return CalamineWorkbook.from_path(str(path)).get_sheet_by_index(0).to_python()


@pytest.fixture
def long(sheet) -> pl.DataFrame:
    df, n = read.read_sheet(sheet, election="GG26", county_code="15", county="Kent", file="x")
    assert n == 5
    return df


def test_blank_headers_continue_the_contest(sheet):
    contests = read.contests_of(sheet[0])
    assert [c["contest_name"] for c in contests] == [
        "Governor / Lt. Governor",
        "Attorney General",
        "House of Delegates (36)",
        "Question 1",
    ]
    assert [len(c["slots"]) for c in contests] == [1, 1, 3, 1]


def test_cells(long):
    assert long.filter(pl.col("cvr_id") == 5)["card"].to_list() == [2]
    house = long.filter(pl.col("contest_name") == "House of Delegates (36)")
    assert set(house["vote_for"].to_list()) == {3}
    assert long.filter(pl.col("kind") == "overvote").height == 3
    gov = long.filter((pl.col("cvr_id") == 1) & (pl.col("contest_name").str.starts_with("Gov")))
    assert gov.row(0, named=True)["candidate"] == "Moore-Miller"
    assert gov.row(0, named=True)["candidate_id"] == "10009009.0007160"


def test_unknown_cell_stops(sheet):
    sheet[1][3] = "Moore"
    with pytest.raises(ValueError, match="neither a candidate"):
        read.read_sheet(sheet, election="GG26", county_code="15", county="Kent", file="x")


@pytest.mark.parametrize(
    "cvr, result",
    [
        ("Moore-Miller", "Wes Moore and Aruna Miller"),
        ("Oliver-ter Maat", "Chase Oliver and Mike ter Maat"),
        ("Kennedy, Jr.-Shanahan", "Robert F. Kennedy, Jr. and Nicole Shanahan"),
        ("Joseline A. Pena-Melnyk", "Joseline A. Peña-Melnyk (Biden)"),
        ("Nevin Crouse", "Nevin Crouse (Caroline County)"),
        ("James B. Rutledge, III", "James B. Rutledge, III"),
    ],
)
def test_names_match(cvr, result):
    assert candidates.names_match(cvr, result)


def test_names_do_not_cross():
    assert not candidates.names_match("Cox-Krop", "Wes Moore and Aruna Miller")
    assert not candidates.names_match("Sam Shoge", "Sam Shogun")


def test_retention_labels():
    assert candidates.RETENTION.match("Yes Dan Friedman").groups() == ("Yes", "Dan Friedman")
    m = candidates.RETENTION.match("No /No Anne K. Albright")
    assert m.groups() == ("No", "Anne K. Albright")
    assert candidates.RETENTION.match("Yes /Si Kevin F. Arthur").group(2) == "Kevin F. Arthur"
    assert candidates.RETENTION.match("JUD No Dan Friedman").groups() == ("No", "Dan Friedman")


def test_district_of():
    assert candidates.district_of("Representative in Congress (4)") == "4"
    assert candidates.district_of("04") == "4"
    assert candidates.district_of("Baltimore City Circuit Court 08") == "8"
    assert candidates.district_of("House of Delegates (9A)") == "9a"


def test_contest_marks(long):
    df = undervotes.contest_marks(long.lazy()).filter(pl.col("county") == "Kent")
    house = df.filter(pl.col("contest_name") == "House of Delegates (36)").row(0, named=True)
    assert house["ballots_with_contest"] == 4
    assert house["overvoted_ballots"] == 1  # once, not once per slot
    assert house["undervoted_ballots"] == 1  # card 4
    assert house["partial_undervote_ballots"] == 2  # cards 1 and 3
    assert house["undervote_slots"] == 2 + 1 + 3
    assert house["votes"] == 3
    ag = df.filter(pl.col("contest_name") == "Attorney General").row(0, named=True)
    assert (ag["write_in_marks"], ag["votes"], ag["undervoted_ballots"]) == (1, 3, 0)
    q = df.filter(pl.col("contest_name") == "Question 1").row(0, named=True)
    assert q["ballots_with_contest"] == 1


def test_tickets(long, monkeypatch):
    name = lambda cell: cell.rsplit(" (", 1)[0]  # noqa: E731
    gov, ag, house = "Governor / Lt. Governor", "Attorney General", "House of Delegates"
    rows = [
        (HEADER[3], name(GOV_D), gov, "DEM"),
        (HEADER[3], name(GOV_R), gov, "REP"),
        (HEADER[4], name(AG_D), ag, "DEM"),
        (HEADER[4], name(AG_R), ag, "REP"),
        (HEADER[5], name(HD[0]), house, "DEM"),
        (HEADER[5], name(HD[1]), house, "REP"),
        (HEADER[5], name(HD[2]), house, "REP"),
        (HEADER[8], name(Q_FOR), "Question 1", ""),
    ]
    cands = pl.DataFrame(rows, schema=["contest", "candidate", "office", "party"], orient="row")
    cands = cands.with_columns(pl.lit("Kent").alias("county"))
    monkeypatch.setattr(tickets, "scan", lambda e: long.lazy())
    m = tickets.marks("GG26", cands)
    st = tickets.straight_ticket(m).filter((pl.col("county") == "Kent") & (pl.col("card") == 1))
    row = st.row(0, named=True)
    assert row["cards"] == 4
    assert (row["straight_dem"], row["straight_rep"], row["split"], row["other"]) == (1, 1, 1, 1)
    assert row["straight_rep_complete"] == 1  # card 3 chose in all three
    # card 1 chose in every partisan contest, though in only one of three House slots
    assert row["straight_dem_complete"] == 1
    pairs = tickets.split_pairs(m, [("Governor / Lt. Governor", "Attorney General")])
    kent = {(r["first_choice"], r["second_choice"]): r["cards"]
            for r in pairs.filter(pl.col("county") == "Kent").iter_rows(named=True)}  # fmt: skip
    assert kent == {("DEM", "DEM"): 1, ("REP", "DEM"): 1, ("REP", "REP"): 1, ("DEM", "write-in"): 1}


def test_empty_cells_inside_a_contest_are_unused_slots(sheet):
    # some PG24 cards print '' instead of "undervote" in a contest's unused slots
    sheet[1][6:8] = ["", ""]  # card 1: one House choice, then two empty cells
    sheet[4][5:7] = ["", ""]  # card 4: no House choice, one "undervote"
    df, _ = read.read_sheet(sheet, election="GG26", county_code="15", county="Kent", file="x")
    marks = undervotes.contest_marks(df.lazy())
    house = marks.filter(
        (pl.col("county") == "Kent") & (pl.col("contest_name") == "House of Delegates (36)")
    ).row(0, named=True)
    assert house["undervoted_ballots"] == 1
    assert house["partial_undervote_ballots"] == 2
    assert house["undervote_slots"] == 2 + 1 + 3
