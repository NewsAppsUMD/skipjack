"""Tests for the Ballots pages, read from the committed cast vote record aggregates in
data/cvr. Loader tests use small fixture folders; page tests use the committed files and
check consistency against them, so a new `make cvr` run does not break them."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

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
