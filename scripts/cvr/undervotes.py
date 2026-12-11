"""Undervotes, overvotes and write-in marks in every contest, by county, from the CVRs.

A card *has* a contest when the contest's columns are not blank on it. For each county and
contest this counts, over the cards that have it:

- ``undervoted_ballots``: no choice at all (every slot "undervote");
- ``partial_undervote_ballots``: in a vote-for-N contest, at least one choice but fewer than N;
- ``undervote_slots``: every unused slot: N less the choices, on cards not overvoted. Most
  cards print "undervote" in each unused slot; some PG24 cards (18,318 contests in Frederick,
  fewer elsewhere) leave the cell empty instead, and those count as unused too;
- ``overvoted_ballots``: more choices than allowed. The CVR prints "overvote" in every slot of
  the contest, so a card counts once, not N times;
- ``write_in_marks``: "or write-in:" marks, one per oval;
- ``votes``: candidate choices, write-ins excluded.

Rates are per card that has the contest. GG22 and GG26 ballots are two or three cards, but a
contest is on one card only, so a card that has a contest is a ballot that had it. A
``Maryland`` row per contest sums the counties.

Run from the repository root, after ``scripts/cvr/read.py`` and ``scripts/cvr/candidates.py``::

    uv run python scripts/cvr/undervotes.py [ELECTION ...]

Writes ``data/cvr/<E>/contest_marks.csv``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ELECTIONS, OUT  # noqa: E402
from read import scan  # noqa: E402

KEYS = ["county", "contest", "contest_party", "contest_name", "contest_code", "vote_for"]
COUNTS = ["ballots_with_contest", "undervoted_ballots", "partial_undervote_ballots",
          "undervote_slots", "overvoted_ballots", "write_in_marks", "votes"]  # fmt: skip


def card_contests(lf: pl.LazyFrame) -> pl.LazyFrame:
    """One row per card and contest: how its slots were used."""
    return lf.group_by("county", "cvr_id", *KEYS[1:]).agg(
        (pl.col("kind") == "vote").sum().alias("votes"),
        (pl.col("kind") == "write_in").sum().alias("write_ins"),
        (pl.col("kind") == "overvote").any().alias("overvoted"),
    )


def contest_marks(lf: pl.LazyFrame) -> pl.DataFrame:
    cc = card_contests(lf)
    marked = pl.col("votes") + pl.col("write_ins")
    by_county = (
        cc.group_by(KEYS)
        .agg(
            pl.len().alias("ballots_with_contest"),
            ((marked == 0) & ~pl.col("overvoted")).sum().alias("undervoted_ballots"),
            ((marked > 0) & (marked < pl.col("vote_for")) & ~pl.col("overvoted"))
            .sum().alias("partial_undervote_ballots"),
            pl.when(pl.col("overvoted")).then(0).otherwise(pl.col("vote_for") - marked)
            .sum().alias("undervote_slots"),
            pl.col("overvoted").sum().alias("overvoted_ballots"),
            pl.col("write_ins").sum().alias("write_in_marks"),
            pl.col("votes").sum().alias("votes"),
        )
        .collect(engine="streaming")
    )  # fmt: skip
    state = (
        by_county.group_by(KEYS[1:])
        .agg(pl.col(c).sum() for c in COUNTS)
        .with_columns(pl.lit("Maryland").alias("county"))
        .select(by_county.columns)
    )
    return pl.concat([by_county, state]).with_columns(
        (pl.col("undervoted_ballots") / pl.col("ballots_with_contest")).round(5)
        .alias("undervote_rate"),
        (pl.col("overvoted_ballots") / pl.col("ballots_with_contest")).round(5)
        .alias("overvote_rate"),
        (pl.col("undervote_slots") / (pl.col("ballots_with_contest") * pl.col("vote_for")))
        .round(5).alias("undervote_slot_rate"),
    )  # fmt: skip


def with_offices(df: pl.DataFrame, election: str) -> pl.DataFrame:
    """The certified office and district each contest was matched to (candidates.py)."""
    path = OUT / election / "candidates.csv"
    if not path.exists():
        raise FileNotFoundError(f"run scripts/cvr/candidates.py {election} first")
    offices = (
        pl.read_csv(path, infer_schema_length=0)
        .select("county", "contest", "office", pl.col("district").fill_null(""))
        .unique(["county", "contest"])
    )
    state = (
        offices.drop("county")
        .unique("contest")
        .with_columns(pl.lit("Maryland").alias("county"), pl.lit(None, pl.Utf8).alias("district"))
        .select(offices.columns)
    )
    return df.join(pl.concat([offices, state]), on=["county", "contest"], how="left")


def build(election: str) -> pl.DataFrame:
    df = with_offices(contest_marks(scan(election)), election)
    first = ["county", "contest", "office", "district", "contest_party", "contest_name",
             "contest_code", "vote_for"]  # fmt: skip
    return df.select(first + [c for c in df.columns if c not in first]).sort(
        pl.col("county") == "Maryland", "county", "contest"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("elections", nargs="*", default=list(ELECTIONS))
    args = ap.parse_args()
    for e in args.elections:
        df = build(e)
        (OUT / e).mkdir(parents=True, exist_ok=True)
        df.write_csv(OUT / e / "contest_marks.csv")
        md = df.filter(pl.col("county") == "Maryland")
        print(f"{e}: {df.height:,} county-contest rows; statewide, "
              f"{md['undervoted_ballots'].sum():,} blank and "
              f"{md['overvoted_ballots'].sum():,} overvoted contests on cards")  # fmt: skip


if __name__ == "__main__":
    main()
