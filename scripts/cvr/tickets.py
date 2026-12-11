"""Straight and split tickets in general elections, by county, from the CVRs.

A contest is *partisan* in a county when its certified candidates include both a Democrat and a
Republican (``data/cvr/<E>/candidates.csv``, from candidates.py). Uncontested races, judges,
boards of education and questions are not partisan. Every card is put in one class by the
parties of its choices in the partisan contests on it, every choice in a vote-for-N contest
counted:

- ``no_partisan_votes``: it has partisan contests but no choice in any of them;
- ``one_partisan_contest``: a choice in only one, which can be neither straight nor split;
- ``straight_dem`` / ``straight_rep``: choices in two or more, every one that party's;
- ``split``: at least one Democrat and at least one Republican;
- ``other``: a minor-party candidate or a write-in alongside one major party only.

``straight_*_complete`` counts the straight cards that also chose in every partisan contest
on the card.

GG22 and GG26 ballots are two or three cards, and nothing ties a card to the others of its
ballot, so a card is classified on its own. Card 1 carries the statewide, congressional,
legislative and most county contests; the sheriff and the questions are on later cards.

``split_pairs.csv`` crosses one contest's choice with another's on the same card (PG24:
President with U.S. Senator and with Congress; GG22 and GG26: Governor with Attorney General,
Comptroller, Congress, State Senator and County Executive, and in GG22 U.S. Senator). A choice
is a party code, ``write-in``, ``undervote`` or ``overvote``.

Run from the repository root, after ``scripts/cvr/read.py`` and ``scripts/cvr/candidates.py``::

    uv run python scripts/cvr/tickets.py [ELECTION ...]

Writes ``data/cvr/<E>/straight_ticket.csv`` and ``data/cvr/<E>/split_pairs.csv``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import GENERALS, OUT  # noqa: E402
from read import scan  # noqa: E402

PAIRS = {
    "GG22": [
        ("Governor / Lt. Governor", "Attorney General"),
        ("Governor / Lt. Governor", "Comptroller"),
        ("Governor / Lt. Governor", "U.S. Senator"),
        ("Governor / Lt. Governor", "U.S. Congress"),
        ("Governor / Lt. Governor", "State Senator"),
        ("Governor / Lt. Governor", "County Executive"),
    ],
    "PG24": [
        ("President - Vice Pres", "U.S. Senator"),
        ("President - Vice Pres", "U.S. Congress"),
    ],
    "GG26": [
        ("Governor / Lt. Governor", "Attorney General"),
        ("Governor / Lt. Governor", "Comptroller"),
        ("Governor / Lt. Governor", "U.S. Congress"),
        ("Governor / Lt. Governor", "State Senator"),
        ("Governor / Lt. Governor", "County Executive"),
    ],
}
CLASSES = ["no_partisan_votes", "one_partisan_contest", "straight_dem", "straight_rep", "split",
           "other"]  # fmt: skip


def candidates(election: str) -> pl.DataFrame:
    path = OUT / election / "candidates.csv"
    if not path.exists():
        raise FileNotFoundError(f"run scripts/cvr/candidates.py {election} first")
    return pl.read_csv(path, infer_schema_length=0).select(
        "county", "contest", "candidate", "office", pl.col("party").fill_null("")
    )


def contests(cands: pl.DataFrame) -> pl.DataFrame:
    """county, contest -> office and whether it is partisan."""
    return cands.group_by("county", "contest").agg(
        pl.col("office").first(),
        ((pl.col("party") == "DEM").any() & (pl.col("party") == "REP").any()).alias("partisan"),
    )


def marks(election: str, cands: pl.DataFrame) -> pl.LazyFrame:
    """Every cell of the contests matched to certified ones, with a ``mark``: the party of a
    choice, or write-in, undervote or overvote."""
    party = cands.select("county", "contest", "candidate", "party").lazy()
    return (
        scan(election)
        .join(contests(cands).lazy(), on=["county", "contest"])
        .join(party, on=["county", "contest", "candidate"], how="left")
        .with_columns(
            pl.when(pl.col("kind") == "vote").then(pl.col("party").fill_null("?"))
            .when(pl.col("kind") == "write_in").then(pl.lit("write-in"))
            .otherwise(pl.col("kind")).alias("mark")
        )
    )  # fmt: skip


def with_state(df: pl.DataFrame, keys: list[str], counts: list[str]) -> pl.DataFrame:
    state = (
        df.group_by([k for k in keys if k != "county"])
        .agg(pl.col(c).sum() for c in counts)
        .with_columns(pl.lit("Maryland").alias("county"))
        .select(df.columns)
    )
    return pl.concat([df, state])


def straight_ticket(m: pl.LazyFrame) -> pl.DataFrame:
    chose = pl.col("kind").is_in(["vote", "write_in"])
    cards = (
        m.filter(pl.col("partisan"))
        .group_by("county", "cvr_id", "card")
        .agg(
            pl.col("contest").n_unique().alias("contests"),
            pl.col("contest").filter(chose).n_unique().alias("chosen"),
            (pl.col("mark") == "DEM").any().alias("dem"),
            (pl.col("mark") == "REP").any().alias("rep"),
            (chose & ~pl.col("mark").is_in(["DEM", "REP"])).any().alias("minor"),
        )
        .with_columns(
            pl.when(pl.col("chosen") == 0).then(pl.lit("no_partisan_votes"))
            .when(pl.col("chosen") == 1).then(pl.lit("one_partisan_contest"))
            .when(pl.col("dem") & pl.col("rep")).then(pl.lit("split"))
            .when(pl.col("minor")).then(pl.lit("other"))
            .when(pl.col("dem")).then(pl.lit("straight_dem"))
            .otherwise(pl.lit("straight_rep")).alias("class"),
            (pl.col("chosen") == pl.col("contests")).alias("complete"),
        )
    )  # fmt: skip
    by_county = (
        cards.group_by("county", "card")
        .agg(
            pl.len().alias("cards"),
            *[(pl.col("class") == c).sum().alias(c) for c in CLASSES],
            ((pl.col("class") == "straight_dem") & pl.col("complete")).sum()
            .alias("straight_dem_complete"),
            ((pl.col("class") == "straight_rep") & pl.col("complete")).sum()
            .alias("straight_rep_complete"),
        )
        .collect(engine="streaming")
    )  # fmt: skip
    counts = [c for c in by_county.columns if c not in ("county", "card")]
    df = with_state(by_county, ["county", "card"], counts)
    two_plus = pl.col("straight_dem") + pl.col("straight_rep") + pl.col("split") + pl.col("other")
    return df.with_columns(
        two_plus.alias("cards_two_plus_contests"),
        *[(pl.col(c) / two_plus).round(5).alias(f"{c}_share")
          for c in ("straight_dem", "straight_rep", "split", "other")],
    ).sort(pl.col("county") == "Maryland", "county", "card")  # fmt: skip


def split_pairs(m: pl.LazyFrame, pairs: list[tuple[str, str]]) -> pl.DataFrame:
    offices = sorted({o for p in pairs for o in p})
    choice = (
        m.filter(pl.col("office").is_in(offices))
        .group_by("county", "cvr_id", "office")
        .agg(
            pl.when((pl.col("mark") == "overvote").any()).then(pl.lit("overvote"))
            .otherwise(pl.col("mark").filter(pl.col("mark") != "undervote").unique().sort()
                       .str.join("+")).alias("choice")
        )
        .with_columns(
            pl.when(pl.col("choice") == "").then(pl.lit("undervote"))
            .otherwise(pl.col("choice")).alias("choice")
        )
        .collect(engine="streaming")
    )  # fmt: skip
    out = []
    for first, second in pairs:
        a = choice.filter(pl.col("office") == first).select(
            "county", "cvr_id", pl.col("choice").alias("first_choice")
        )
        b = choice.filter(pl.col("office") == second).select(
            "county", "cvr_id", pl.col("choice").alias("second_choice")
        )
        out.append(
            a.join(b, on=["county", "cvr_id"])
            .group_by("county", "first_choice", "second_choice")
            .agg(pl.len().alias("cards"))
            .with_columns(
                pl.lit(first).alias("first_office"), pl.lit(second).alias("second_office")
            )
        )
    df = pl.concat(out).select("county", "first_office", "second_office", "first_choice",
                               "second_choice", "cards")  # fmt: skip
    df = with_state(df, ["county", "first_office", "second_office", "first_choice",
                         "second_choice"], ["cards"])  # fmt: skip
    return df.with_columns(
        (pl.col("cards") / pl.col("cards").sum().over("county", "first_office", "second_office"))
        .round(5).alias("share")
    ).sort(pl.col("county") == "Maryland", "county", "first_office", "second_office",
           pl.col("cards"), descending=[False, False, False, False, True])  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("elections", nargs="*", default=list(GENERALS))
    args = ap.parse_args()
    for e in args.elections:
        if e not in GENERALS:
            raise SystemExit(f"{e} is not a general election; one of {', '.join(GENERALS)}")
        cands = candidates(e)
        m = marks(e, cands)
        st = straight_ticket(m)
        sp = split_pairs(m, PAIRS[e])
        st.write_csv(OUT / e / "straight_ticket.csv")
        sp.write_csv(OUT / e / "split_pairs.csv")
        md = st.filter((pl.col("county") == "Maryland") & (pl.col("card") == 1)).row(0, named=True)
        print(f"{e}: card 1 statewide, of {md['cards_two_plus_contests']:,} cards with choices "
              f"in two or more partisan contests: straight D {md['straight_dem_share']:.1%}, "
              f"straight R {md['straight_rep_share']:.1%}, split {md['split_share']:.1%}, "
              f"other {md['other_share']:.1%}")  # fmt: skip


if __name__ == "__main__":
    main()
