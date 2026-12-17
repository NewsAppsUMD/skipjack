"""Down-ballot drop-off in Maryland's general elections, from the cast vote records.

How often voters leave a contest blank, by where it sits on the ballot and what kind of contest
it is, for the 2022, 2024 and 2026 generals (GG22, PG24, GG26). Primaries are left out: each
party's ballot is different.

**Ballot order.** The CVR lists a card's contests in the order the ballot prints them (checked
against Montgomery's 2026 ballot), card 1 first. A contest's position is its place in that
order within its county.

**Blank.** A contest is blank on a card when it has no choice and is not overvoted. The
denominator is every card of the ballot styles that carry the contest, not the cards whose
cells name it: some PG24 cards leave every cell of a blank contest empty, which would
otherwise drop the contest from the card instead of counting it blank. A ballot style is the
``Ballot Style`` column, card suffix included, within a county.

**Contested.** A candidate contest is contested when it has more candidates than seats, from
``data/cvr/<E>/candidates.csv``. Questions and judicial retention always offer a choice.

**Per card.** Cards of one ballot are not tied together in GG22 and GG26, so the per-ballot
measures are per card: card 1, which carries the top of the ticket, or PG24's only card.

Run from the repository root, after ``make cvr``::

    uv run python scripts/dropoff/analyze.py

Writes, in ``scripts/dropoff/out/``:

- ``contests.csv``: every county and contest, with its position, category and blank rate;
- ``categories.csv``: blank rates by election, county and category, contested or not;
- ``cards.csv``: card 1 by county: how many of its contests were left blank;
- ``tables.md``: the tables the write-up quotes.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "cvr"))
from common import OUT as CVR_OUT  # noqa: E402
from read import scan  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
ELECTIONS = ("GG22", "PG24", "GG26")
TOP = {"GG22": "Governor", "PG24": "President", "GG26": "Governor"}

CATEGORIES = [
    ("Top of the ticket", r"^(President - Vice|U\.?S\.? Senator|Governor|Attorney General)"),
    ("U.S. House", r"^(U\.?S\.? Congress|Representative in Congress)"),
    ("Legislature", r"^(State Senator|House of Delegates)"),
    ("Appellate retention", r"(Appellate|Appeal|Supreme Court|MD Supreme)"),
    ("Circuit and orphans' court judges", r"^Judge"),
    ("Board of education", r"^Board of Ed"),
    ("State questions", r"^Question \d"),
    ("Local questions", r"^Question [A-Z]"),
]
OTHER = "County and city offices"
ORDER = [c for c, _ in CATEGORIES[:3]] + [OTHER] + [c for c, _ in CATEGORIES[3:]]


def category(name: str, election: str) -> str:
    # Baltimore City elects its own comptroller in presidential years
    if name.startswith("Comptroller"):
        return "Top of the ticket" if election in ("GG22", "GG26") else OTHER
    for label, pattern in CATEGORIES:
        if re.search(pattern, name):
            return label
    return OTHER


def card_contests(election: str) -> pl.DataFrame:
    """One row per card and contest named on it: whether it was marked or overvoted."""
    return (
        scan(election)
        .group_by("county", "cvr_id", "ballot_style", "card", "contest")
        .agg(
            pl.col("kind").is_in(["vote", "write_in"]).any().alias("marked"),
            (pl.col("kind") == "overvote").any().alias("overvoted"),
        )
        .collect(engine="streaming")
    )


def positions(election: str) -> pl.DataFrame:
    """Each contest's place in its county's ballot order: the order the CVR columns run.

    A file holds only the contests some card in it marks, so the order comes from the county's
    file with the most contests; a contest missing from that file takes its latest place in
    any other.
    """
    first = (
        scan(election)
        .select("county", "file", "contest")
        .with_row_index("row")
        .group_by("county", "file", "contest")
        .agg(pl.col("row").min())
        .with_columns(pl.col("row").rank("dense").over("county", "file").alias("position"))
        .collect(engine="streaming")
    )
    size = first.group_by("county", "file").agg(pl.len().alias("n"))
    ref = size.sort("n", "file", descending=[True, False]).group_by("county").first()
    pos = first.join(ref.select("county", "file"), on=["county", "file"]).select(
        "county", "contest", "position"
    )
    other = (
        first.group_by("county", "contest")
        .agg(pl.col("position").max().alias("fallback"))
        .join(pos, on=["county", "contest"], how="anti")
    )
    if other.height:
        print(f"  {election}: {other.height} contests are not in their county's fullest file")
    return pl.concat([pos, other.rename({"fallback": "position"})])


def contests(election: str, cc: pl.DataFrame) -> pl.DataFrame:
    cards = cc.select("county", "cvr_id", "ballot_style", "card").unique()
    styles = cards.group_by("county", "ballot_style", "card").agg(pl.len().alias("cards"))
    on_style = cc.select("county", "ballot_style", "contest").unique()
    named = cc.group_by("county", "ballot_style", "contest").agg(
        pl.len().alias("named"),
        pl.col("marked").sum().alias("marked"),
        (pl.col("overvoted") & ~pl.col("marked")).sum().alias("overvoted"),
        pl.col("card").first(),
    )
    by_style = on_style.join(named, on=["county", "ballot_style", "contest"]).join(
        styles, on=["county", "ballot_style", "card"]
    )
    df = by_style.group_by("county", "contest").agg(
        pl.col("card").min(),
        pl.col("cards").sum().alias("ballots"),
        pl.col("named").sum(),
        pl.col("marked").sum(),
        pl.col("overvoted").sum(),
    )
    marks = pl.read_csv(CVR_OUT / election / "contest_marks.csv", infer_schema_length=0).select(
        "county", "contest", "office", "contest_name", "vote_for"
    )
    cands = (
        pl.read_csv(CVR_OUT / election / "candidates.csv", infer_schema_length=0)
        .filter(pl.col("side").fill_null("") == "")
        .group_by("county", "contest")
        .agg(pl.len().alias("candidates"))
        # a district contest can lack some candidates' rows in a county with few ballots in it
        .with_columns(pl.col("candidates").max().over("contest"))
    )
    df = (
        df.join(marks, on=["county", "contest"], how="left")
        .join(cands, on=["county", "contest"], how="left")
        .join(positions(election), on=["county", "contest"], how="left")
        .with_columns(
            pl.lit(election).alias("election"),
            pl.col("vote_for").cast(pl.Int64),
            pl.coalesce("office", "contest_name")
            .map_elements(lambda n: category(n, election), pl.Utf8)
            .alias("category"),
            (pl.col("ballots") - pl.col("marked") - pl.col("overvoted")).alias("blank"),
        )
    )
    choice = pl.col("category").is_in(["Appellate retention", "State questions", "Local questions"])
    df = df.with_columns(
        pl.when(choice)
        .then(pl.lit("choice"))
        .when(pl.col("candidates").is_null())
        .then(pl.lit("no candidates"))
        .when(pl.col("candidates") > pl.col("vote_for"))
        .then(pl.lit("contested"))
        .otherwise(pl.lit("uncontested"))
        .alias("race"),
        (pl.col("blank") / pl.col("ballots")).round(5).alias("blank_rate"),
    )
    gap = df.filter(pl.col("named") != pl.col("ballots"))
    print(
        f"  {election}: {gap.height} county contests have cards of the style that do not name "
        f"them; {int((gap['ballots'] - gap['named']).sum()):,} cards in all"
    )
    return df.select(
        "election", "county", "position", "card", "contest", "office", "category", "race",
        "vote_for", "candidates", "ballots", "named", "marked", "overvoted", "blank",
        "blank_rate",
    ).sort("county", "position")  # fmt: skip


def categories(df: pl.DataFrame) -> pl.DataFrame:
    """Blank rates by county and category, and for Maryland, weighted by ballots."""

    def agg(frame, by):
        return frame.group_by(by).agg(
            pl.len().alias("contests"),
            pl.col("ballots").sum(),
            pl.col("blank").sum(),
        )

    keys = ["election", "category", "race"]
    county = agg(df, ["county", *keys])
    state = agg(df, keys).with_columns(pl.lit("Maryland").alias("county"))
    out = pl.concat([county, state.select(county.columns)])
    return out.with_columns((pl.col("blank") / pl.col("ballots")).round(5).alias("blank_rate"))


def cards(election: str, cc: pl.DataFrame, df: pl.DataFrame) -> pl.DataFrame:
    """Card 1 (the card with the top of the ticket): how many of its contests were left blank.

    Only contests that offer a choice count: contested races, questions and retention.
    Uncontested races and contests with no candidate are left out. Contests come from the
    ballot style, as in ``contests``, so a contest left with empty cells still counts as on
    the card and blank.
    """
    real = df.filter(pl.col("race").is_in(["contested", "choice"])).select("county", "contest")
    top = df.filter(pl.col("category") == "Top of the ticket").filter(
        pl.col("office").str.starts_with(TOP[election])
    )
    top = top.select("county", "contest").unique()
    one = cc.filter(pl.col("card") == 1).join(real, on=["county", "contest"])
    style_contests = one.group_by("county", "ballot_style").agg(
        pl.col("contest").n_unique().alias("contests")
    )
    per_card = (
        one.with_columns(
            (pl.col("marked") | pl.col("overvoted")).alias("used"),
            pl.col("contest").is_in(top["contest"].unique().to_list()).alias("is_top"),
        )
        .group_by("county", "cvr_id", "ballot_style")
        .agg(
            pl.col("used").sum().alias("used"),
            (pl.col("used") & pl.col("is_top")).any().alias("top_used"),
        )
        .join(style_contests, on=["county", "ballot_style"])
        .with_columns((pl.col("contests") - pl.col("used")).alias("blank"))
    )
    rest = pl.col("contests") - 1
    summary = lambda frame: frame.agg(  # noqa: E731
        pl.len().alias("cards"),
        pl.col("contests").mean().round(1).alias("contests_per_card"),
        (pl.col("blank") == 0).sum().alias("none_blank"),
        (pl.col("blank") >= 1).sum().alias("any_blank"),
        (pl.col("blank") >= 3).sum().alias("three_plus_blank"),
        (pl.col("top_used") & (pl.col("blank") * 2 >= rest)).sum().alias("top_then_half_blank"),
        (pl.col("top_used") & (pl.col("blank") == rest)).sum().alias("top_only"),
        (~pl.col("top_used")).sum().alias("top_blank"),
        (pl.col("blank") == pl.col("contests")).sum().alias("all_blank"),
        (pl.col("blank").sum() / pl.col("contests").sum()).round(5).alias("blank_share"),
    )
    county = summary(per_card.group_by("county"))
    state = summary(per_card.with_columns(pl.lit("Maryland").alias("county")).group_by("county"))
    out = pl.concat([county.sort("county"), state.select(county.columns)])
    return out.with_columns(
        pl.lit(election).alias("election"),
        *(
            (pl.col(c) / pl.col("cards")).round(5).alias(f"{c}_rate")
            for c in ("any_blank", "three_plus_blank", "top_then_half_blank", "top_only")
        ),
    )


def pct(x) -> str:
    return "" if x is None else f"{100 * x:.1f}%"


def tables(cat: pl.DataFrame, crd: pl.DataFrame, con: pl.DataFrame) -> str:
    md = ["# Down-ballot drop-off, from the cast vote records", ""]
    state = cat.filter(pl.col("county") == "Maryland")
    md += ["## Blank rate by kind of contest (Maryland)", ""]
    md += ["| Kind of contest | Race | " + " | ".join(ELECTIONS) + " |",
           "|---|---|" + "---|" * len(ELECTIONS)]  # fmt: skip
    for c in ORDER:
        for race in ("contested", "uncontested", "no candidates", "choice"):
            rows = state.filter((pl.col("category") == c) & (pl.col("race") == race))
            if not rows.height:
                continue
            cells = []
            for e in ELECTIONS:
                r = rows.filter(pl.col("election") == e)
                cells.append(f"{pct(r['blank_rate'][0])} ({r['contests'][0]})" if r.height else "")
            md.append(f"| {c} | {race} | " + " | ".join(cells) + " |")
    md += ["", "Figures in brackets count county contests.", ""]

    for e in ELECTIONS:
        md += [f"## Card 1, {e}", ""]
        md += ["| County | Cards | Contests per card | Any blank | Three or more blank | "
               "Top, then half or more blank | Top only |", "|---|---|---|---|---|---|---|"]  # fmt: skip
        for r in crd.filter(pl.col("election") == e).iter_rows(named=True):
            md.append(
                f"| {r['county']} | {r['cards']:,} | {r['contests_per_card']} | "
                f"{pct(r['any_blank_rate'])} | {pct(r['three_plus_blank_rate'])} | "
                f"{pct(r['top_then_half_blank_rate'])} | {pct(r['top_only_rate'])} |"
            )
        md.append("")

    md += ["## Blank rate by county, contested races and choices", ""]
    real = cat.filter(pl.col("race").is_in(["contested", "choice"]))
    for e in ELECTIONS:
        sub = real.filter(pl.col("election") == e)
        cols = [c for c in ORDER if c in set(sub["category"])]
        md += [f"### {e}", "", "| County | " + " | ".join(cols) + " |",
               "|---|" + "---|" * len(cols)]  # fmt: skip
        counties = sorted(set(sub["county"]) - {"Maryland"}) + ["Maryland"]
        for county in counties:
            row = sub.filter(pl.col("county") == county)
            rates = dict(zip(row["category"], row["blank_rate"]))
            md.append(f"| {county} | " + " | ".join(pct(rates.get(c)) for c in cols) + " |")
        md.append("")

    md += [
        "## Statewide contests in ballot order (Maryland, contests on every county's ballot)",
        "",
        "Order is the contests' median place on the county ballots. Blank includes uncontested",
        "races.",
        "",
    ]
    for e in ELECTIONS:
        sub = con.filter(pl.col("election") == e)
        every = (
            sub.group_by("office", "category")
            .agg(
                pl.col("county").n_unique().alias("counties"),
                pl.col("position").median().alias("median_position"),
                pl.col("ballots").sum(),
                pl.col("blank").sum(),
            )
            .filter(pl.col("counties") == 24)
            .sort("median_position")
        )
        md += [f"### {e}", "", "| Order | Contest | Kind | Blank |", "|---|---|---|---|"]
        for n, r in enumerate(every.iter_rows(named=True), 1):
            md.append(
                f"| {n} | {r['office']} | {r['category']} | {pct(r['blank'] / r['ballots'])} |"
            )
        md.append("")
    return "\n".join(md)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    con, crd = [], []
    for e in ELECTIONS:
        print(e)
        cc = card_contests(e)
        df = contests(e, cc)
        con.append(df)
        crd.append(cards(e, cc, df))
    con = pl.concat(con)
    crd = pl.concat(crd, how="diagonal")
    cat = categories(con)
    con.write_csv(OUT / "contests.csv")
    cat.sort("election", "county", "category", "race").write_csv(OUT / "categories.csv")
    crd.write_csv(OUT / "cards.csv")
    md = tables(cat, crd, con)
    (OUT / "tables.md").write_text(md + "\n")
    print(md)


if __name__ == "__main__":
    main()
