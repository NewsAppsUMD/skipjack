"""Tests for the Ballots pages' bar chart geometry (web/cvr_plot.py) and its macro
(templates/_cvr.html)."""

from __future__ import annotations

import pytest

from skipjack.web import cvr_plot
from skipjack.web.app import create_app
from skipjack.web.cvr_plot import CHAR_PX, LABEL_WIDTH, WIDTH, bars

BROWN = [
    ("Green and Working Class voters", 72366),
    ("Cox voters, less Moore voters", 21204),
    ("Blanks and write-ins", -5063),
]
HOGAN = [("Biden voters for Hogan", 160_000), ("Trump voters for Moore", -85711)]
BANDS = [("Under 40%", 28.2), ("40 to 60%", 14.1), ("60 to 80%", 8.0), ("80% and over", 5.0)]
CASES = [(BROWN, "{:+,}".format), (HOGAN, "{:+,}".format), (BANDS, "{:.1f}%".format)]


def _text_width(s: str) -> float:
    return len(s) * CHAR_PX


def test_bars_run_from_a_shared_zero_line():
    p = bars([("Minor tickets", 72), ("Crossover", 21), ("Blank", -5)], fmt=str)
    zero = p["x0"]
    neg = p["rows"][2]
    assert neg["x"] + neg["w"] == pytest.approx(zero) and neg["negative"]
    assert p["rows"][0]["x"] == zero and p["rows"][0]["w"] > p["rows"][1]["w"]
    assert p["rows"][0]["label"] == "Minor tickets" and p["rows"][0]["text"] == "72"


def test_bars_with_no_negatives_start_at_the_label_column():
    p = bars([("a", 1.0), ("b", 0.5)], fmt=str)
    assert p["x0"] == p["label_width"] == LABEL_WIDTH


@pytest.mark.parametrize(("pairs", "fmt"), CASES)
def test_both_sides_of_zero_share_one_scale(pairs, fmt):
    p = bars(pairs, fmt)
    for r in p["rows"]:
        assert r["w"] == pytest.approx(abs(r["value"]) * p["px"], abs=0.1)


@pytest.mark.parametrize(("pairs", "fmt"), CASES)
def test_nothing_but_the_labels_enters_the_label_column(pairs, fmt):
    p = bars(pairs, fmt)
    for r in p["rows"]:
        assert r["x"] >= LABEL_WIDTH
        left = r["text_x"] - (_text_width(r["text"]) if r["anchor"] == "end" else 0)
        assert left >= LABEL_WIDTH
        # the label, right-aligned, ends short of the bar region
        assert r["label_x"] < LABEL_WIDTH and r["label_x"] - _text_width(r["label"]) >= 0


@pytest.mark.parametrize(("pairs", "fmt"), CASES)
def test_the_longest_bar_and_its_value_fit_the_width(pairs, fmt):
    p = bars(pairs, fmt)
    for r in p["rows"]:
        assert r["x"] + r["w"] <= WIDTH
        right = r["text_x"] + (_text_width(r["text"]) if r["anchor"] == "start" else 0)
        assert right <= WIDTH
    # and the chart uses the room it has: the longest bar's value reaches near an edge
    longest = max(p["rows"], key=lambda r: r["w"])
    if longest["negative"]:
        edge = longest["text_x"] - _text_width(longest["text"]) - LABEL_WIDTH
    else:
        edge = WIDTH - longest["text_x"] - _text_width(longest["text"])
    assert edge < 2 * CHAR_PX


def test_a_32_character_label_fits_the_label_column():
    label = "x" * 32
    p = bars([(label, 1)], fmt=str)
    assert p["rows"][0]["label_x"] - _text_width(label) >= 0


def test_a_label_too_long_for_the_column_is_refused():
    with pytest.raises(ValueError, match="too long"):
        bars([("x" * 60, 1)], fmt=str)


def test_a_zero_value_gives_a_zero_width_bar_at_zero():
    p = bars([("a", 3), ("none", 0), ("b", -1)], fmt=str)
    z = p["rows"][1]
    assert z["w"] == 0 and z["x"] == p["x0"] and not z["negative"]


def test_a_single_pair_draws_one_full_bar():
    p = bars([("only", 5)], fmt=str)
    [r] = p["rows"]
    assert r["x"] == LABEL_WIDTH and r["w"] > 0
    assert p["height"] > r["y"] + p["bar"]


def test_a_single_negative_pair_draws_left_of_zero():
    p = bars([("only", -5)], fmt=str)
    [r] = p["rows"]
    assert r["negative"] and r["x"] + r["w"] == pytest.approx(p["x0"])
    assert r["text_x"] - _text_width(r["text"]) >= LABEL_WIDTH


def test_all_zero_values_do_not_divide_by_zero():
    p = bars([("a", 0), ("b", 0)], fmt=str)
    assert all(r["w"] == 0 for r in p["rows"])


def test_no_pairs_is_refused():
    with pytest.raises(ValueError):
        bars([], fmt=str)


def test_the_macro_draws_every_bar_with_a_tooltip():
    env = create_app().state.templates.env
    tpl = env.from_string('{% import "_cvr.html" as c %}{{ c.bars(p, caption) }}')
    p = bars(BROWN + [("Tom & Jerry", 0)], "{:+,}".format)
    html = tpl.render(p=p, caption="The parts of Brown's lead")
    assert html.count("<svg") == 1 and html.count("<rect") == 4
    for label, _ in BROWN:
        assert f">{label}</text>" in html
    assert "<title>Blanks and write-ins: -5,063</title>" in html
    assert "Tom &amp; Jerry" in html and "Tom & Jerry" not in html
    assert "cvr-bar-neg" in html and "cvr-zero" in html
    assert 'aria-label="The parts of Brown&#39;s lead"' in html
    assert f'viewBox="0 0 {cvr_plot.WIDTH} {p["height"]}"' in html


def test_a_muted_row_is_marked_and_others_are_not():
    p = bars([("2026: Kent", 45.3), ("2026: Maryland", 15.6)], str, muted=lambda s: "Maryland" in s)
    assert [r["muted"] for r in p["rows"]] == [False, True]
    assert not any(r["muted"] for r in bars([("a", 1.0)], str)["rows"])
