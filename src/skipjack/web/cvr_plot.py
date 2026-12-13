"""The Ballots pages' bar charts: pure functions from (label, value) pairs to pixel
positions, drawn by templates/_cvr.html. Follows skipjack.web.ticket._plot: Python computes
every coordinate, the template emits inline SVG with <title> tooltips, and a table twin
under each figure stays the accessible form.

The geometry, left to right: the label column (labels right-aligned, ending LABEL_GAP short
of LABEL_WIDTH), then the bar region to WIDTH. In the bar region, room for the negative
values' text if there are any, the negative bars, the zero line, the positive bars, and room
for the positive values' text. One px-per-unit serves both sides, so the longest bar on
either side ends with its value text at the edge of the region."""

from __future__ import annotations

import math
from collections.abc import Callable

WIDTH = 680
LABEL_WIDTH = 240
LABEL_GAP = 8  # between a label's end and the bar region
VALUE_GAP = 6  # between a bar's end and its value
# A generous width for one character of 13px PT Sans, so text measured with it fits.
CHAR_PX = 7.0
ROW = 28
BAR = 18
TOP = 8


def _text_room(texts: list[str]) -> float:
    return math.ceil(VALUE_GAP + CHAR_PX * max(map(len, texts))) if texts else 0


def bars(
    pairs: list[tuple[str, float]],
    fmt: Callable[[float], str],
    muted: Callable[[str], bool] = lambda label: False,
) -> dict:
    """Pixel positions for horizontal bars from a shared zero line, one row per pair, with
    each value printed by fmt beyond its bar's end. A row whose label muted() picks is drawn
    gray, as a reference beside the others."""
    if not pairs:
        raise ValueError("bars needs at least one pair")
    label_x = LABEL_WIDTH - LABEL_GAP
    for label, _ in pairs:
        if len(label) * CHAR_PX > label_x:
            raise ValueError(f"label too long for the label column: {label!r}")
    values = [v for _, v in pairs]
    texts = [fmt(v) for v in values]
    lo, hi = min(0.0, *values), max(0.0, *values)
    left = _text_room([t for t, v in zip(texts, values, strict=True) if v < 0])
    right = _text_room([t for t, v in zip(texts, values, strict=True) if v >= 0])
    # one pixel of slack absorbs the rounding of x0 and the widths
    span = WIDTH - LABEL_WIDTH - left - right - 1
    px = span / (hi - lo) if hi > lo else 0.0
    x0 = round(LABEL_WIDTH + left - lo * px, 1)
    rows = []
    for i, ((label, v), text) in enumerate(zip(pairs, texts, strict=True)):
        w = round(abs(v) * px, 1)
        neg = v < 0
        x = round(x0 - w, 1) if neg else x0
        y = TOP + ROW * i
        rows.append(
            {
                "label": label,
                "value": v,
                "text": text,
                "negative": neg,
                "muted": muted(label),
                "x": x,
                "w": w,
                "y": y,
                "text_y": round(y + BAR * 0.75, 1),
                "label_x": label_x,
                "text_x": round(x - VALUE_GAP, 1) if neg else round(x + w + VALUE_GAP, 1),
                "anchor": "end" if neg else "start",
            }
        )
    return {
        "width": WIDTH,
        "height": TOP * 2 + ROW * len(rows) - (ROW - BAR),
        "label_width": LABEL_WIDTH,
        "x0": x0,
        "px": px,
        "bar": BAR,
        "rows": rows,
    }
