"""Tests for the Ballots pages, read from the committed cast vote record aggregates in
data/cvr. Loader tests use small fixture folders; page tests use the committed files and
check consistency against them, so a new `make cvr` run does not break them."""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from skipjack.web import cvr
from skipjack.web.app import create_app
from skipjack.web.db import DB_PATH
from skipjack.web.downloads import download_files
from skipjack.web.paths import DATA_DIR
from skipjack.web.routes import results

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
    with (CVR_DIR / "PG24" / "straight_ticket.csv").open(newline="") as f:
        row = next(r for r in csv.DictReader(f) if (r["county"], r["card"]) == ("Maryland", "1"))
    assert t["state"]["split_pct"] == pytest.approx(float(row["split_share"]) * 100, abs=0.01)
    assert len(t["counties"]) == 24
    assert [r["county"] for r in t["counties"] if r["early_export"]] == ["Wicomico"]


def _pair(county, a, b, x, y, cards):
    return {"county": county, "first_office": a, "second_office": b,
            "first_choice": x, "second_choice": y, "cards": cards, "share": 0}  # fmt: skip


@pytest.fixture
def full_dir(cvr_dir):
    g, ag = "Governor / Lt. Governor", "Attorney General"
    _write(cvr_dir / "GG26" / "split_pairs.csv", [
        _pair("Maryland", g, ag, "DEM", "DEM", 60), _pair("Maryland", g, ag, "REP", "REP", 30),
        _pair("Maryland", g, ag, "GRN", "DEM", 6), _pair("Maryland", g, ag, "DEM", "undervote", 4),
        _pair("Kent", g, ag, "DEM", "DEM", 5),
    ])  # fmt: skip
    marks = {"district": "", "contest_party": "", "contest_name": "", "contest_code": "",
             "partial_undervote_ballots": 0, "undervote_slots": 0, "votes": 0,
             "undervote_slot_rate": 0}  # fmt: skip
    _write(cvr_dir / "GG26" / "contest_marks.csv", [
        {"county": "Maryland", "contest": "Governor (500001792)", "office": "Governor / Lt. Governor",
         "vote_for": 1, "ballots_with_contest": 1000, "undervoted_ballots": 15,
         "overvoted_ballots": 1, "write_in_marks": 3, "undervote_rate": 0.015,
         "overvote_rate": 0.001, **marks},
        {"county": "Maryland", "contest": "Board of Education (2) (500002342)",
         "office": "Board of Education",
         "vote_for": 3, "ballots_with_contest": 900, "undervoted_ballots": 180,
         "overvoted_ballots": 2, "write_in_marks": 9, "undervote_rate": 0.2,
         "overvote_rate": 0.002, **marks},
        {"county": "Kent", "contest": "Governor (500001792)", "office": "Governor / Lt. Governor",
         "vote_for": 1, "ballots_with_contest": 50, "undervoted_ballots": 1,
         "overvoted_ballots": 0, "write_in_marks": 0, "undervote_rate": 0.02,
         "overvote_rate": 0, **marks},
        {"county": "Allegany", "contest": "Governor (500001792)", "office": "Governor / Lt. Governor",
         "vote_for": 1, "ballots_with_contest": 50, "undervoted_ballots": 1,
         "overvoted_ballots": 0, "write_in_marks": 0, "undervote_rate": 0.02,
         "overvote_rate": 0, **marks},
        {"county": "Maryland", "contest": "Comptroller (3)", "office": "Comptroller",
         "vote_for": 1, "ballots_with_contest": 100, "undervoted_ballots": 10,
         "overvoted_ballots": 0, "write_in_marks": 0, "undervote_rate": 0.1,
         "overvote_rate": 0, **marks},
        {"county": "Kent", "contest": "Comptroller (3)", "office": "Comptroller",
         "vote_for": 1, "ballots_with_contest": 100, "undervoted_ballots": 10,
         "overvoted_ballots": 0, "write_in_marks": 0, "undervote_rate": 0.1,
         "overvote_rate": 0, **marks},
    ])  # fmt: skip
    _write(cvr_dir / "GG26" / "reconciliation.csv", [
        {"election": "GG26", "county": "Allegany", "contest": "Governor (500001792)", "office": "x",
         "district": "", "cvr_votes": 10, "certified_votes": 10, "difference": 0},
        {"election": "GG26", "county": "Kent", "contest": "Governor (500001792)", "office": "x",
         "district": "", "cvr_votes": 8, "certified_votes": 10, "difference": -2},
    ])  # fmt: skip
    return cvr_dir


def test_office_pairs_cross_the_state_and_name_the_parties(full_dir):
    [p] = cvr.office_pairs("GG26", full_dir)
    assert p["title"] == "Governor and Attorney General"
    assert p["state"]["total"] == 100
    dem_dem = next(c for c in p["state"]["cells"] if (c["first"], c["second"]) == ("DEM", "DEM"))
    assert dem_dem["pct"] == pytest.approx(60.0)
    assert [c["county"] for c in p["counties"]] == ["Kent"]


def test_a_primary_has_no_office_pairs(full_dir):
    assert cvr.office_pairs("PP24", full_dir) == []


def test_contest_marks_put_the_top_offices_first(full_dir):
    m = cvr.contest_marks("GG26", full_dir)
    assert [c["contest"] for c in m["top"]] == ["Governor (500001792)"]
    assert m["top"][0]["undervote_pct"] == pytest.approx(1.5)
    # a one-county comptroller (Baltimore City's) is not the state's
    assert [c["contest"] for c in m["rest"]] == [
        "Board of Education (2) (500002342)",
        "Comptroller (3)",
    ]


def test_contest_names_drop_the_boards_code_only(full_dir):
    m = cvr.contest_marks("GG26", full_dir)
    assert m["top"][0]["name"] == "Governor"
    assert m["rest"][0]["name"] == "Board of Education (2)"
    # a seat number alone is not a code
    assert m["rest"][1]["name"] == "Comptroller (3)"


def test_a_ballot_questions_five_digit_code_is_a_code():
    assert cvr._contest_name("Question F (80023)") == "Question F"
    assert cvr._contest_name("Board of Education (12)") == "Board of Education (12)"


@needs_cvr
def test_baltimore_citys_comptroller_is_not_a_top_office():
    m = cvr.contest_marks("PG24")
    assert "Comptroller" not in {c["name"] for c in m["top"]}
    assert "Comptroller" in {c["name"] for c in cvr.contest_marks("GG26")["top"]}
    # the 8th district is all Montgomery and still a top contest
    assert "REP Representative in Congress (8)" in {c["name"] for c in cvr.contest_marks("GP26")["top"]}  # fmt: skip


def test_reconciliation_counts_matches_and_lists_the_gaps(full_dir):
    r = cvr.reconciliation("GG26", full_dir)
    assert (r["pairs"], r["matched"]) == (2, 1)
    assert r["gaps"][0]["county"] == "Kent" and r["gaps"][0]["difference"] == -2
    assert r["gaps"][0]["name"] == "Governor"
    assert r["early_range"] == {}


def _two_office_recon(full_dir):
    _write(full_dir / "GG26" / "reconciliation.csv", [
        {"election": "GG26", "county": "Kent", "contest": "Governor (1)", "office": "Governor",
         "district": "", "cvr_votes": 8, "certified_votes": 10, "difference": -2},
        {"election": "GG26", "county": "Kent", "contest": "Sheriff (2)", "office": "Sheriff",
         "district": "", "cvr_votes": 95, "certified_votes": 100, "difference": -5},
        {"election": "GG26", "county": "Allegany", "contest": "Governor (1)", "office": "Governor",
         "district": "", "cvr_votes": 5, "certified_votes": 10, "difference": -5},
    ])  # fmt: skip


def test_an_early_exports_range_runs_across_its_contests(full_dir, monkeypatch):
    monkeypatch.setattr(cvr, "EARLY_EXPORTS", {("GG26", "Kent")})
    _two_office_recon(full_dir)
    r = cvr.reconciliation("GG26", full_dir)
    assert r["early_range"] == {"Kent": (pytest.approx(5.0), pytest.approx(20.0))}


def test_an_early_exports_shortfall_is_measured_over_the_offices_given(full_dir, monkeypatch):
    monkeypatch.setattr(cvr, "EARLY_EXPORTS", {("GG26", "Kent")})
    _two_office_recon(full_dir)
    assert cvr.early_shortfall("GG26", "Kent", ("Governor",), full_dir) == pytest.approx(20.0)
    # pooled: 103 of 110
    assert cvr.early_shortfall("GG26", "Kent", None, full_dir) == pytest.approx(100 * 7 / 110)
    assert cvr.early_shortfall("GG26", "Kent", ("Comptroller",), full_dir) is None
    assert cvr.early_shortfall("GG26", "Allegany", ("Governor",), full_dir) is None  # not early
    assert cvr.early_shortfall("GG22", "Kent", ("Governor",), full_dir) is None  # no file


@needs_cvr
def test_the_real_office_pairs_add_up_to_the_files_shares():
    [p] = [p for p in cvr.office_pairs("PG24") if p["second"] == "U.S. Senator"]
    assert p["title"] == "President and U.S. Senator"
    assert len(p["counties"]) == 24
    rows = {
        (r["first_choice"], r["second_choice"]): float(r["share"])
        for r in csv.DictReader((CVR_DIR / "PG24" / "split_pairs.csv").open())
        if r["county"] == "Maryland" and r["second_office"] == "U.S. Senator"
    }
    for c in p["state"]["cells"]:
        assert c["pct"] / 100 == pytest.approx(rows[(c["first"], c["second"])], abs=1e-5)


needs_analyses = pytest.mark.skipif(
    not (CVR_DIR / "analyses" / "hogan_trump" / "county.csv").is_file(), reason="no analyses"
)


@needs_analyses
def test_the_ticket_gap_parts_add_up_to_the_lead():
    t = cvr.ticket_gap()
    for c in ("GG26", "GG22"):
        for contest in ("Attorney General", "Comptroller"):
            s = t["state"][c][contest]
            assert s["lead"] == s["minor_in"] + s["crossover_net"] + s["blank_net"]
    swing = t["swing"]["Attorney General"]
    assert swing["minor"] == t["state"]["GG26"]["Attorney General"]["minor_in"] - t["state"]["GG22"]["Attorney General"]["minor_in"]  # fmt: skip
    assert len(t["counties"]["Attorney General"]) == 24
    assert t["state"]["GG22"]["Attorney General"]["minor_share_pct"] is None  # lead < 0


@needs_analyses
def test_hogan_trump_parts_add_up_to_the_lead():
    h = cvr.hogan_trump()
    s = h["state"]
    assert s["hogan_minus_trump"] == (
        s["harris_hogan"] + s["minor_hogan"] + s["blank_hogan"] - s["trump_not_hogan"]
    )
    assert len(h["counties"]) == 24 and len(h["bands"]) == 8
    assert h["bands"][0]["harris_voters_for_hogan_pct"] > h["bands"][-1]["harris_voters_for_hogan_pct"]  # fmt: skip
    assert h["bands"][0]["band"] == "under 30%"


def test_contest_marks_place_each_contest_and_part_its_party(full_dir):
    m = cvr.contest_marks("GG26", full_dir)
    assert m["top"][0]["counties"] == ["Allegany", "Kent"]
    assert [c["counties"] for c in m["rest"]] == [[], ["Kent"]]
    assert m["top"][0]["party"] is None and m["top"][0]["title"] == "Governor"


def test_a_primarys_top_contests_group_by_party_in_ballot_order():
    def row(party, office, title):
        return {"party": party, "office": office, "title": title}

    groups = cvr.top_by_party([
        row("REP", "U.S. Congress", "Representative in Congress (2)"),
        row("DEM", "U.S. Congress", "Representative in Congress (1)"),
        row("REP", "President - Vice Pres", "President of the United States (2)"),
        row("REP", "President - Vice Pres", "President of the United States (1)"),
    ])  # fmt: skip
    assert [g["party"] for g in groups] == ["DEM", "REP"]
    assert [r["title"] for r in groups[1]["rows"]] == [
        "President of the United States (1)",
        "President of the United States (2)",
        "Representative in Congress (2)",
    ]


def test_office_pairs_keep_the_boards_office_names(full_dir):
    [p] = cvr.office_pairs("GG26", full_dir)
    assert (p["first_office"], p["second_office"]) == (
        "Governor / Lt. Governor",
        "Attorney General",
    )


def _client():
    return TestClient(create_app())


def _page(url: str) -> str:
    """A page's HTML with each run of whitespace one space, as a reader sees the text."""
    return " ".join(_client().get(url).text.split())


@needs_cvr
def test_the_hub_lists_every_election_and_both_analyses():
    text = _client().get("/results/ballots/").text
    for e in cvr.elections():
        assert f'href="/results/ballots/{e["slug"]}/"' in text
        assert f"{e['cards']:,}" in text
    assert f"{cvr.split_tickets('GG26')['state']['split_pct']:.1f}%" in text
    assert 'href="/results/ballots/ticket-gap-2026/"' in text
    assert 'href="/results/ballots/hogan-trump-2024/"' in text
    assert f"{cvr.hogan_trump()['state']['harris_hogan']:,}" in text


@needs_cvr
def test_the_hub_leaves_out_an_analysis_whose_files_are_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(cvr, "ANALYSES_DIR", tmp_path)
    r = _client().get("/results/ballots/")
    assert r.status_code == 200
    assert "ticket-gap-2026" not in r.text and "hogan-trump-2024" not in r.text


@needs_cvr
def test_a_general_shows_the_states_split_share():
    t = cvr.split_tickets("GG26")
    text = _client().get("/results/ballots/gg26/").text
    assert f"{t['state']['split_pct']:.1f}%" in text
    assert "card 1" in text.lower()  # the card-1 caveat
    assert 'href="/downloads/cvr/GG26/straight_ticket.csv"' in text
    assert 'id="county-prince-georges"' in text
    assert 'data-map="split"' in text


@needs_cvr
def test_the_county_picker_lists_only_counties_with_the_pair():
    text = _client().get("/results/ballots/gg26/").text
    [p] = [p for p in cvr.office_pairs("GG26") if p["second"] == "County Executive"]
    block = text[text.index(f'data-pair="{p["title"]}"') :]
    block = block[: block.index("</select>")]
    assert block.count("<option") == len(p["counties"]) + 1 < 25
    assert "Working Class" in text and "no choice" in text  # choice codes spelled out


@needs_cvr
def test_the_long_contest_list_is_cut_and_points_to_the_file():
    m = cvr.contest_marks("GG26")
    text = _client().get("/results/ballots/gg26/").text
    rest = text[text.index('id="marks-rest"') :]
    rest = rest[: rest.index("</details>")]
    shown = results.BALLOTS_REST_SHOWN
    assert rest.count("<tr>") == shown + 1  # the header and the rows shown
    assert f"of {len(m['rest'])}<" in rest
    # the note counts the contests not shown, and how many sit on one county's ballots
    left = m["rest"][shown:]
    one = sum(len(c["counties"]) == 1 for c in left)
    assert f"The other {len(left)} contests" in rest
    assert f"{one} of them on one county" in rest
    assert one < len(left)  # some run across counties, so the note may not say all do
    assert 'href="/downloads/cvr/GG26/contest_marks.csv"' in rest
    assert m["rest"][0]["counties"][0] in rest
    assert len(text) < 300_000


@needs_cvr
def test_a_primary_has_no_split_section():
    r = _client().get("/results/ballots/pp24/")
    assert r.status_code == 200 and 'id="split"' not in r.text and 'id="marks"' in r.text
    assert 'id="pairs"' not in r.text
    # the top contests group by party, so no row repeats the party in its name
    top = r.text[r.text.index('id="marks"') : r.text.index('id="marks-rest"')]
    assert "Republican primary" in top and "REP President" not in top
    rest = r.text[r.text.index('id="marks-rest"') :]
    rest = rest[: rest.index("</details>")]
    first = cvr.contest_marks("PP24")["rest"][0]
    assert first["party"] == "REP"
    assert f"Republican: {first['title']}" in rest and "REP " not in rest


@needs_cvr
def test_the_page_has_no_reconciliation_section_but_keeps_kents_shortfall():
    rc = cvr.reconciliation("GG22")
    text = _page("/results/ballots/gg22/")
    assert 'id="recon"' not in text and "Against the certified count" not in text
    # the split note gives the range of Kent's shortfall across its contests, from the
    # files, not one pooled figure
    lo, hi = rc["early_range"]["Kent"]
    assert lo < hi
    short = (
        f"between {lo:.1f}% and {hi:.1f}% short of the certified count, depending on the contest"
    )
    assert text.count(short) == 1
    assert 'href="/downloads/cvr/GG22/reconciliation.csv"' in text  # still listed in sources


@needs_cvr
def test_the_pg24_page_gives_wicomicos_range():
    lo, hi = cvr.reconciliation("PG24")["early_range"]["Wicomico"]
    text = _page("/results/ballots/pg24/")
    assert f"between {lo:.1f}% and {hi:.1f}% short" in text
    assert "a little short" not in text and "a few percent" not in text


@needs_cvr
def test_each_county_picker_has_its_own_name():
    text = _client().get("/results/ballots/gg26/").text
    for p in cvr.office_pairs("GG26"):
        assert f'aria-label="County for {p["title"]}"' in text


def test_an_unknown_election_is_not_found():
    c = _client()
    assert c.get("/results/ballots/gg99/").status_code == 404
    assert c.get("/results/ballots/GG26/").status_code == 404


def _statewide_totals():
    """The certified county totals' split, from the committed statewide.csv."""
    path = CVR_DIR / "analyses" / "ticket_gap" / "statewide.csv"
    return {(r["Election"], r["Contest"]): r for r in csv.DictReader(path.open())}


def _signed(v: str) -> int:
    return int(v.replace(",", "").replace("+", ""))


@needs_analyses
def test_ticket_gap_totals_read_the_certified_split():
    rows = _statewide_totals()
    t = cvr.ticket_gap_totals()
    ag = rows[("GG26", "Attorney General")]
    assert t["GG26"]["Attorney General"]["lead"] == _signed(ag["Dem lead over Dem for governor"])
    assert t["GG26"]["Attorney General"]["crossover"] == _signed(ag["Rep for governor less this Rep"])  # fmt: skip
    assert f'{t["GG26"]["Attorney General"]["floor_pct"]}% to' in ag["Share minor tickets can explain"]  # fmt: skip
    assert t["GG22"]["Attorney General"]["floor_pct"] is None  # "no gap"


@needs_analyses
def test_the_ticket_gap_page_shows_the_lead_and_its_parts():
    t = cvr.ticket_gap()
    s = t["state"]["GG26"]["Attorney General"]
    r = _client().get("/results/ballots/ticket-gap-2026/")
    assert r.status_code == 200  # not read as an election code by /ballots/{code}/
    text = r.text
    assert f"{s['lead']:,}" in text and f"{s['minor_in']:,}" in text
    assert f"{s['minor_share_pct']:.0f}% of his {s['lead']:,}-vote lead" in text
    assert f"{s['minor_voters']:,}" in text
    lierman = t["state"]["GG26"]["Comptroller"]
    assert f"{lierman['minor_share_pct']:.0f}% of her {lierman['lead']:,}-vote lead" in text
    assert "docs/ticket-gap-2026.md" in text
    assert 'href="/downloads/cvr/analyses/ticket_gap/cvr_flows.csv"' in text
    assert text.count('class="cvr-bars"') == 1


@needs_analyses
def test_the_ticket_gap_page_compares_the_county_totals_floor():
    s = cvr.ticket_gap()["state"]["GG26"]["Attorney General"]
    floor = _statewide_totals()[("GG26", "Attorney General")]["Share minor tickets can explain"]
    floor = int(floor.split("%")[0])
    text = _client().get("/results/ballots/ticket-gap-2026/").text
    assert f"at {floor}% at the least" in text
    assert ("below that floor" in text) == (s["minor_share_pct"] < floor)


@needs_analyses
def test_the_ticket_gap_page_swings_from_2022_and_names_counties_over_100():
    t = cvr.ticket_gap()
    text = _page("/results/ballots/ticket-gap-2026/")
    for contest in ("Attorney General", "Comptroller"):
        sw = t["swing"][contest]
        assert f"{sw['lead']:+,}" in text and f"{sw['crossover']:+,}" in text
    over = [c for c in t["counties"]["Attorney General"] if (c["minor_share_pct"] or 0) > 100]
    assert over  # Montgomery and Prince George's in the committed files
    start = text.index('id="counties"')
    counties = text[start : text.index("<details", start)]
    for c in over:
        assert str(escape(c["county"])) in counties and f"{c['crossover_net']:+,}" in counties
    kent = cvr.early_shortfall("GG22", "Kent", results.TICKET_GAP_OFFICES)
    assert f"governor, attorney general and comptroller contests run {kent:.1f}% short" in text
    assert f"{cvr.early_shortfall('GG22', 'Kent'):.1f}% short" not in text  # not the pooled


@needs_analyses
def test_the_hogan_trump_page_shows_the_lead_and_its_parts():
    s = cvr.hogan_trump()["state"]
    r = _client().get("/results/ballots/hogan-trump-2024/")
    assert r.status_code == 200
    text = r.text
    assert f"{s['harris_hogan']:,}" in text and f"{s['hogan_minus_trump']:,}" in text
    assert f"{s['harris_voters_for_hogan_pct']:.1f}%" in text
    assert f"One Harris voter in {round(100 / s['harris_voters_for_hogan_pct'])} chose Hogan" in text  # fmt: skip
    more = "more than" if s["harris_hogan"] > s["hogan_minus_trump"] else "less than"
    assert f"{more} his whole lead" in text
    assert f"{-s['trump_not_hogan']:+,}" in text  # the negative bar
    assert "docs/hogan-trump-2024.md" in text
    assert 'href="/downloads/cvr/analyses/hogan_trump/county.csv"' in text
    assert text.count('class="cvr-bars"') == 2


@needs_analyses
def test_the_hogan_trump_page_has_bands_a_map_and_the_wicomico_caveat():
    h = cvr.hogan_trump()
    text = _page("/results/ballots/hogan-trump-2024/")
    first, last = h["bands"][0], h["bands"][-1]
    assert f"{first['harris_voters_for_hogan_pct']:.1f}%" in text
    assert f"{last['harris_voters_for_hogan_pct']:.1f}%" in text
    carried = sum(b["harris_hogan"] for b in h["bands"][3:])  # 50-60% and up
    assert h["bands"][3]["band"].startswith("50")
    assert f"{carried:,} of the {h['state']['harris_hogan']:,}" in text
    assert 'data-map="harris-hogan"' in text and 'id="county-prince-georges"' in text
    assert f"{sum(b['precincts'] for b in h['bands']):,} precincts" in text
    wic = cvr.early_shortfall("PG24", "Wicomico", results.HOGAN_TRUMP_OFFICES)
    assert f"President and U.S. Senator contests run {wic:.1f}% short" in text
    assert wic > cvr.early_shortfall("PG24", "Wicomico") + 0.1  # the pooled figure is not it


@needs_cvr
def test_the_nav_offers_ballots_under_results():
    text = _client().get("/about").text
    results = text[text.index("<summary>Results</summary>") :]
    results = results[: results.index("</details>")]
    assert 'href="/results/"' in results and 'href="/results/ballots/"' in results


@needs_cvr
def test_the_results_summary_is_current_on_a_ballots_page():
    text = _client().get("/results/ballots/").text
    assert '<summary class="current">Results</summary>' in text


def test_an_analysis_needs_every_file_its_page_reads(tmp_path):
    for name, files in cvr.ANALYSIS_FILES.items():
        assert not cvr.has_analysis(name, tmp_path)
        for f in files[:-1]:
            (tmp_path / name).mkdir(exist_ok=True)
            (tmp_path / name / f).write_text("x\n")
        assert not cvr.has_analysis(name, tmp_path)
        (tmp_path / name / files[-1]).write_text("x\n")
        assert cvr.has_analysis(name, tmp_path)


@needs_cvr
def test_an_analysis_missing_a_file_is_not_found_and_left_off_the_hub(monkeypatch, tmp_path):
    for name, files in cvr.ANALYSIS_FILES.items():
        (tmp_path / name).mkdir()
        for f in files[:-1]:
            (tmp_path / name / f).write_text((cvr.ANALYSES_DIR / name / f).read_text())
    monkeypatch.setattr(cvr, "ANALYSES_DIR", tmp_path)
    client = _client()
    assert client.get("/results/ballots/ticket-gap-2026/").status_code == 404
    assert client.get("/results/ballots/hogan-trump-2024/").status_code == 404
    text = client.get("/results/ballots/").text
    assert "ticket-gap-2026" not in text and "hogan-trump-2024" not in text


@needs_cvr
def test_the_static_site_lists_the_ballots_pages():
    from skipjack.web import static_site

    urls = static_site.ballots_urls()
    assert "/results/ballots/" in urls
    assert "/results/ballots/gg26/" in urls and "/results/ballots/hogan-trump-2024/" in urls
    assert "/results/ballots/ticket-gap-2026/" in urls
    assert {f"/results/ballots/{e['slug']}/" for e in cvr.elections()} <= set(urls)


@needs_cvr
def test_the_static_site_leaves_out_an_analysis_whose_files_are_missing(monkeypatch, tmp_path):
    from skipjack.web import static_site

    monkeypatch.setattr(cvr, "ANALYSES_DIR", tmp_path)
    urls = static_site.ballots_urls()
    assert "/results/ballots/gg26/" in urls
    assert not any("ticket-gap" in u or "hogan-trump" in u for u in urls)


def test_the_static_site_has_no_ballots_pages_without_aggregates(monkeypatch):
    from skipjack.web import static_site

    monkeypatch.setattr(cvr, "elections", lambda *a, **k: [])
    assert static_site.ballots_urls() == []


def test_cvr_listing_reads_each_election_and_analysis_folder(cvr_dir):
    from skipjack.web.routes.data import cvr_listing

    (cvr_dir / "analyses" / "hogan_trump").mkdir(parents=True)
    (cvr_dir / "analyses" / "hogan_trump" / "county.csv").write_text("county\n")
    (cvr_dir / "analyses" / "hogan_trump" / "tables.md").write_text("# not a csv\n")
    blocks = cvr_listing(cvr_dir.parent)
    elections = [b for b in blocks if b.get("code")]
    assert [b["code"] for b in elections] == [e["code"] for e in cvr.elections(cvr_dir)]
    first = elections[0]
    assert first["provenance"] == f"{cvr_dir.name}/{first['code']}/provenance.json"
    assert all(f["path"].endswith(".csv") for f in first["files"])
    ht = blocks[-1]
    assert ht["analysis"] == "hogan_trump"
    assert [f["path"] for f in ht["files"]] == [f"{cvr_dir.name}/analyses/hogan_trump/county.csv"]


@needs_cvr
def test_the_data_page_lists_the_cvr_downloads():
    text = _client().get("/data/").text
    assert "<h2>Cast vote records</h2>" in text
    assert 'href="/downloads/cvr/GG26/straight_ticket.csv"' in text
    assert 'href="/downloads/cvr/GG26/provenance.json"' in text
    assert 'href="/downloads/cvr/analyses/hogan_trump/county.csv"' in text
    assert 'href="/downloads/cvr/analyses/ticket_gap/cvr_flows.csv"' in text
    assert 'href="/results/ballots/gg26/"' in text


@needs_analyses
def test_the_ticket_gap_floor_bullet_does_not_claim_the_offset_is_one_for_one():
    s = cvr.ticket_gap()["state"]["GG26"]["Attorney General"]
    text = _page("/results/ballots/ticket-gap-2026/")
    assert "as many" not in text
    assert f"the {s['minor_to_rep']:,} Green and Working Class voters who chose Rutledge" in text
    assert "offset Cox voters who chose Brown" in text


@needs_analyses
def test_the_ticket_gap_bar_names_only_the_voters_who_chose_brown():
    text = _page("/results/ballots/ticket-gap-2026/")
    assert "Green and WCP voters for Brown" in text
    assert "Working Class Party (WCP)" in text
    assert ">Green and Working Class voters<" not in text


def _results_names(code: str) -> str:
    return "".join(p.read_text() for p in (DATA_DIR / "results" / code / "county").glob("*.csv"))


@needs_analyses
def test_the_ticket_gap_page_introduces_each_candidate_from_the_certified_results():
    text = _page("/results/ballots/ticket-gap-2026/")
    for code, names in results.TICKET_GAP_FULL_NAMES.items():
        on_file = _results_names(code)
        for surname, full in names.items():
            first, *_ = full.split()
            assert first in on_file and surname in on_file, (code, full)
            assert full in text
    assert "Wes Moore, the Democratic governor" in text
    assert "Dan Cox, the Republican for governor" in text
    # each full name comes before the surname alone
    for full in ("Anthony Brown", "Brooke Lierman", "James Rutledge", "Sonya Dunn"):
        surname = full.split()[-1]
        body = text[text.index("</h1>") :]
        assert body.index(full) <= body.index(surname)


@needs_analyses
def test_the_ticket_gap_page_counts_the_minor_tickets_from_the_files():
    rows = _statewide_totals()
    text = _page("/results/ballots/ticket-gap-2026/")
    n22 = len(rows[("GG22", "Attorney General")]["Minor tickets for governor"].split(", "))
    n26 = len(rows[("GG26", "Attorney General")]["Minor tickets for governor"].split(", "))
    words = {2: "two", 3: "three"}
    assert f"had {words[n22]} minor tickets (Green, Libertarian and Working Class)" in text
    assert f"the 2026 one {words[n26]} (Green and Working Class)" in text
    assert "left the contest blank." not in text
    assert "left it blank, overvoted it or wrote someone in" in text


@needs_analyses
def test_the_ticket_gap_page_gives_the_county_totals_swing():
    t = cvr.ticket_gap_totals()
    lead = t["GG26"]["Attorney General"]["lead"] - t["GG22"]["Attorney General"]["lead"]
    text = _page("/results/ballots/ticket-gap-2026/")
    assert f"of a {lead:,}-vote swing" in text


@needs_analyses
def test_the_ticket_gap_page_does_without_the_2022_reconciliation(monkeypatch, tmp_path):
    (tmp_path / "GG22").mkdir()
    monkeypatch.setattr(cvr, "CVR_DIR", tmp_path)
    r = _client().get("/results/ballots/ticket-gap-2026/")
    assert r.status_code == 200
    assert "Kent's 2022 workbook" not in r.text


@needs_analyses
def test_the_hogan_trump_page_introduces_each_candidate():
    on_file = _results_names("PG24")
    text = _page("/results/ballots/hogan-trump-2024/")
    body = text[text.index("</h1>") :]
    for full, role in (
        ("Larry Hogan", "the Republican for U.S. Senator"),
        ("Angela Alsobrooks", "the Democrat"),
        ("Donald Trump", "the Republican for president"),
        ("Kamala Harris", "the Democrat for president"),
    ):
        assert full.split()[0] in on_file and full.split()[-1] in on_file
        assert f"{full}, {role}" in body
        assert body.index(full) <= body.index(full.split()[-1])
    assert "the Libertarian, Mike Scott" in body


@needs_analyses
def test_the_redder_precinct_sentence_needs_the_shares_to_fall(monkeypatch):
    h = cvr.hogan_trump()
    bands = [dict(b) for b in h["bands"]]
    shares = [b["harris_voters_for_hogan_pct"] for b in bands]
    bands[0]["harris_voters_for_hogan_pct"], bands[1]["harris_voters_for_hogan_pct"] = (
        shares[1],
        shares[0],
    )
    monkeypatch.setattr(cvr, "hogan_trump", lambda *a, **k: {**h, "bands": bands})
    text = _page("/results/ballots/hogan-trump-2024/")
    assert "The redder the precinct" not in text
    top = max(bands, key=lambda b: b["harris_voters_for_hogan_pct"])
    assert f"({top['harris_voters_for_hogan_pct']:.1f}% of Harris voters in precincts where" in text
    assert f"Harris had {top['band']} of the two-party vote)" in text


@needs_analyses
def test_the_redder_precinct_sentence_shows_when_the_shares_fall():
    text = _page("/results/ballots/hogan-trump-2024/")
    assert "The redder the precinct, the likelier a Harris voter was to choose Hogan" in text


# A county's split tickets on its results pages


def test_county_split_ranks_the_county_and_crosses_its_pairs(full_dir):
    g, ag = "Governor / Lt. Governor", "Attorney General"
    _write(full_dir / "GG26" / "split_pairs.csv", [
        _pair("Maryland", g, ag, "DEM", "DEM", 90), _pair("Maryland", g, ag, "REP", "DEM", 10),
        _pair("Kent", g, ag, "DEM", "DEM", 6), _pair("Kent", g, ag, "DEM", "REP", 2),
        _pair("Kent", g, ag, "REP", "DEM", 1), _pair("Kent", g, ag, "GRN", "DEM", 1),
    ])  # fmt: skip
    s = cvr.county_split("GG26", "Kent", full_dir)
    assert s["row"]["split_pct"] == pytest.approx(16.0)
    assert s["state"]["split_pct"] == pytest.approx(22.0)
    assert (s["rank"], s["rank_label"], s["of"]) == (2, "2nd", 2)  # Allegany splits more
    assert (s["year"], s["top"], s["one_card"], s["early_short"]) == (2026, "Governor", False, None)
    [p] = s["pairs"]
    assert p["title"] == "Governor and Attorney General" and p["total"] == 10
    assert (p["dem_rep"], p["rep_dem"], p["crossed"]) == pytest.approx((20.0, 10.0, 30.0))
    assert p["state"]["crossed"] == pytest.approx(10.0)


def test_county_split_is_none_for_a_primary_or_an_unknown_county(full_dir):
    assert cvr.county_split("PP24", "Kent", full_dir) is None
    assert cvr.county_split("GG26", "Garrett", full_dir) is None


def test_ordinals():
    assert [cvr._ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 24)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "24th",
    ]  # fmt: skip


@needs_cvr
def test_a_countys_split_history_runs_oldest_first_with_its_early_export():
    hist = cvr.county_split_history("Wicomico")
    assert [(s["year"], s["top"]) for s in hist] == [
        (2022, "Governor"), (2024, "President"), (2026, "Governor"),
    ]  # fmt: skip
    assert [s["one_card"] for s in hist] == [False, True, False]
    assert [s["early_short"] is not None for s in hist] == [False, True, False]
    assert all(1 <= s["rank"] <= 24 for s in hist)


needs_db = pytest.mark.skipif(not DB_PATH.exists(), reason="no skipjack.db")


@needs_cvr
@needs_db
def test_a_county_election_page_shows_its_split_tickets():
    s = cvr.county_split("GG26", "Kent")
    text = _page("/results/gg26/county/kent/")
    assert 'id="split-tickets"' in text and 'href="#split-tickets"' in text
    assert f"{s['row']['split_pct']:.1f}% chose at least one Democrat" in text
    assert f"against {s['state']['split_pct']:.1f}% statewide" in text
    assert "Governor and Attorney General" in text
    assert 'href="/results/ballots/gg26/#county-kent"' in text
    assert "measured on card 1" in text
    assert 'href="/results/ballots/compare/"' in text


@needs_cvr
@needs_db
def test_an_early_exports_county_page_gives_its_shortfall():
    s = cvr.county_split("PG24", "Wicomico")
    text = _page("/results/pg24/county/wicomico/")
    assert f"runs {s['early_short']:.1f}% short of the certified count" in text
    assert "measured on card 1" not in text  # one card in 2024


@needs_cvr
@needs_db
def test_a_primarys_county_page_has_no_split_tickets():
    assert 'id="split-tickets"' not in _page("/results/gp26/county/kent/")


@needs_cvr
@needs_db
def test_the_over_time_page_charts_each_generals_split_share():
    text = _page("/results/county/kent/offices/")
    assert 'id="split-tickets"' in text and 'href="#split-tickets"' in text
    for s in cvr.county_split_history("Kent"):
        assert f"{s['year']}: Kent" in text and f"{s['year']}: Maryland" in text
        assert f'href="/results/{s["slug"]}/county/kent/#split-tickets"' in text
        assert f"{s['rank_label']} of 24" in text
    assert "early export" in text  # Kent's 2022 records
    assert 'href="/results/ballots/compare/"' in text


@needs_cvr
def test_the_crossover_maps_are_gold_not_a_party_colour():
    from skipjack.web import maps

    split = maps.split_ticket_map(cvr.split_tickets("GG26"))
    ht = maps.harris_hogan_map(cvr.hogan_trump()["counties"])
    for m in (split, ht):
        assert all(c["css"].startswith("map-gold-") for c in m["counties"])


def test_the_bars_are_gold_not_a_party_colour():
    """Every Ballots bar chart measures voters crossing parties, so none takes the navy or red
    that the site's party marks use."""
    css = (Path(cvr.__file__).parent / "static" / "style.css").read_text()
    rules = dict(re.findall(r"^\.(cvr-bar(?:-neg|-muted)?) \{ fill: (#[0-9a-f]{6}); \}", css, re.M))
    assert rules == {"cvr-bar": "#c27f17", "cvr-bar-neg": "#7f510a", "cvr-bar-muted": "#898781"}


# the split ticket comparison


def test_split_compare_needs_two_generals(cvr_dir):
    assert cvr.split_compare(cvr_dir) is None  # GG26 alone; PP24 is a primary
    assert cvr.has_compare(cvr_dir) is False
    assert cvr.county_split("GG26", "Kent", cvr_dir)["compare"] is False


def test_split_compare_pairs_every_general_with_every_other(cvr_dir):
    _write(cvr_dir / "GG22" / "straight_ticket.csv", [
        _straight("Allegany", 1, 100, 10, 70, 15, 5, 100),
        _straight("Kent", 1, 50, 30, 10, 8, 2, 50),
        _straight("Maryland", 1, 150, 40, 80, 23, 7, 150),
    ])  # fmt: skip
    (cvr_dir / "GG22" / "provenance.json").write_text('{"parse_date": "2022-12-01T00:00:00"}')
    d = cvr.split_compare(cvr_dir)
    assert [e["code"] for e in d["elections"]] == ["GG22", "GG26"]
    assert [p["key"] for p in d["pairs"]] == ["gg22-gg26", "gg26-gg22"]
    p = d["pairs"][0]
    allegany = p["counties"][0]
    assert allegany["county"] == "Allegany"  # split rose 10 points, the most
    assert allegany["split"] == {"from": 15.0, "to": 25.0, "change": 10.0, "way": "up"}
    assert allegany["straight_rep"]["way"] == "down"
    assert p["counties"][1]["split"]["way"] == "flat"  # Kent: 16% both years
    assert p["counties"][1]["early_export"] is True  # Kent's 2022 export
    assert p["state"]["county"] == "Maryland"
    back = d["pairs"][1]
    assert back["counties"][-1]["split"]["change"] == -10.0


def test_a_change_under_a_twentieth_of_a_point_is_flat():
    assert cvr._change(10.0, 10.04)["way"] == "flat"
    assert cvr._change(10.0, 10.06)["way"] == "up"
    assert cvr._change(None, 10.0) == {"from": None, "to": 10.0, "change": None, "way": None}


def test_the_compare_page_draws_every_pair_with_arrows_and_a_picker():
    text = _client().get("/results/ballots/compare/").text
    for key in ("gg22-pg24", "gg22-gg26", "pg24-gg22", "pg24-gg26", "gg26-gg22", "gg26-pg24"):
        assert f'id="{key}"' in text
    assert 'data-default="gg22-gg26"' in text
    # 2022 to 2026 opens the page and leads it, for a reader without the script too
    assert text.index('class="split-pair" id="gg22-gg26"') == text.index('class="split-pair"')
    assert "/static/split_compare.js" in text
    assert "cvr-arrow-up" in text and "cvr-arrow-down" in text
    assert "points</span>" in text  # the arrows' words for a screen reader
    section = text[text.index('id="gg22-gg26"') :]
    section = section[: section.index("</section>")]
    assert section.count("<tr>") == 26  # the heading, 24 counties and Maryland
    assert "Kent<sup>&dagger;</sup>" in section
    assert "<tfoot>" in section and "Maryland" in section[section.index("<tfoot>") :]
    assert "Wicomico<sup>" not in section  # its early export is 2024's


def test_the_hub_and_each_general_link_the_comparison():
    assert "/results/ballots/compare/" in _client().get("/results/ballots/").text
    assert 'href="/results/ballots/compare/"' in _client().get("/results/ballots/gg26/").text
    assert "/results/ballots/compare/" not in _client().get("/results/ballots/pp24/").text


def test_the_static_site_builds_the_comparison():
    from skipjack.web.static_site import ballots_urls

    assert "/results/ballots/compare/" in ballots_urls()
