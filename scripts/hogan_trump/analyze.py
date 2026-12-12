"""Hogan and Trump in 2024: who split President and U.S. Senator, by county and precinct.

Larry Hogan, the Republican for U.S. Senator in the 2024 general (PG24), ran far ahead of
Donald Trump. The board's cast vote records show each ballot's choice in both contests (they
are on the same card; PG24 has one card per ballot), so the crossover can be counted outright:
Harris voters who chose Hogan, Trump voters who chose Alsobrooks, the Libertarian or nobody.

Hogan's lead over Trump on those ballots splits exactly into what he gained from voters who did
not choose Trump and what he lost from Trump voters who did not choose him:

- ``harris_hogan``: Harris voters who chose Hogan;
- ``minor_hogan``: voters for another presidential ticket who chose Hogan;
- ``blank_hogan``: President left blank, overvoted or written in, then Hogan;
- ``trump_not_hogan``: Trump voters who chose Alsobrooks (``trump_alsobrooks``), the
  Libertarian Mike Scott (``trump_scott``), a write-in or nobody.

Run from the repository root, after ``make cvr`` (or ``scripts/cvr/read.py PG24`` and
``scripts/cvr/candidates.py PG24``)::

    uv run python scripts/hogan_trump/analyze.py

Writes to ``data/cvr/analyses/hogan_trump/``: ``pairs_county.csv`` (every President ×
Senator pair by county), ``county.csv``, ``precinct.csv``, ``precinct_bands.csv`` and ``tables.md``.
Precinct counts of 1 to 9 are blank, as in the voter-file aggregates, and so are the shares
built on them; a precinct row is only as fine as the CVR's own precinct field.
"""

from __future__ import annotations

import sys
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "cvr"))
from tickets import candidates, marks  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "data" / "cvr" / "analyses" / "hogan_trump"
PRES, SEN = "President - Vice Pres", "U.S. Senator"
SKIP = ["undervote", "overvote", "write-in"]
SUPPRESS_BELOW = 10
COUNTS = ["ballots", "harris", "trump", "minor_pres", "blank_pres", "alsobrooks", "hogan",
          "scott", "blank_sen", "harris_hogan", "minor_hogan", "blank_hogan", "trump_hogan",
          "trump_alsobrooks", "trump_scott", "trump_blank_sen", "harris_alsobrooks",
          "trump_not_hogan"]  # fmt: skip


def choices() -> pl.DataFrame:
    """One row per card: county, precinct, and the President and Senator choices."""
    m = marks("PG24", candidates("PG24")).filter(pl.col("office").is_in([PRES, SEN]))
    per = (
        m.group_by("county", "cvr_id", "precinct", "office")
        .agg(
            pl.when((pl.col("mark") == "overvote").any()).then(pl.lit("overvote"))
            .otherwise(pl.col("mark").filter(pl.col("mark") != "undervote").first())
            .alias("choice")
        )
        .with_columns(pl.col("choice").fill_null("undervote"))
        .collect(engine="streaming")
    )  # fmt: skip
    pres = per.filter(pl.col("office") == PRES).select(
        "county", "cvr_id", "precinct", pl.col("choice").alias("pres")
    )
    sen = per.filter(pl.col("office") == SEN).select(
        "county", "cvr_id", "precinct", pl.col("choice").alias("sen")
    )
    # some PG24 cards print an empty cell, not "undervote", for a contest left blank, so the
    # contest has no row on that card; it is blank all the same
    return pres.join(
        sen, on=["county", "cvr_id", "precinct"], how="full", coalesce=True
    ).with_columns(pl.col("pres").fill_null("undervote"), pl.col("sen").fill_null("undervote"))


def tally(df: pl.DataFrame, by: list[str]) -> pl.DataFrame:
    p, s = pl.col("pres"), pl.col("sen")
    minor = ~p.is_in(["DEM", "REP", *SKIP])
    return (
        df.group_by(by)
        .agg(
            pl.len().alias("ballots"),
            (p == "DEM").sum().alias("harris"),
            (p == "REP").sum().alias("trump"),
            minor.sum().alias("minor_pres"),
            p.is_in(SKIP).sum().alias("blank_pres"),
            (s == "DEM").sum().alias("alsobrooks"),
            (s == "REP").sum().alias("hogan"),
            (s == "LIB").sum().alias("scott"),
            s.is_in(SKIP).sum().alias("blank_sen"),
            ((p == "DEM") & (s == "REP")).sum().alias("harris_hogan"),
            (minor & (s == "REP")).sum().alias("minor_hogan"),
            (p.is_in(SKIP) & (s == "REP")).sum().alias("blank_hogan"),
            ((p == "REP") & (s == "REP")).sum().alias("trump_hogan"),
            ((p == "REP") & (s == "DEM")).sum().alias("trump_alsobrooks"),
            ((p == "REP") & (s == "LIB")).sum().alias("trump_scott"),
            ((p == "REP") & s.is_in(SKIP)).sum().alias("trump_blank_sen"),
            ((p == "DEM") & (s == "DEM")).sum().alias("harris_alsobrooks"),
            ((p == "REP") & (s != "REP")).sum().alias("trump_not_hogan"),
        )
        .with_columns(shares())
    )


def shares() -> list[pl.Expr]:
    c = pl.col
    return [
        (c("hogan").cast(pl.Int64) - c("trump").cast(pl.Int64)).alias("hogan_minus_trump"),
        (c("harris_hogan") / c("harris")).round(4).alias("harris_voters_for_hogan"),
        (c("trump_hogan") / c("trump")).round(4).alias("trump_voters_for_hogan"),
        (c("harris_hogan") / c("hogan")).round(4).alias("hogan_voters_from_harris"),
        (c("harris") / (c("harris") + c("trump"))).round(4).alias("harris_two_party"),
        (c("hogan") / (c("hogan") + c("alsobrooks"))).round(4).alias("hogan_two_party"),
    ]


def check(df: pl.DataFrame) -> None:
    i = lambda c: pl.col(c).cast(pl.Int64)  # noqa: E731
    lhs = i("hogan") - i("trump")
    rhs = i("harris_hogan") + i("minor_hogan") + i("blank_hogan") - i("trump_not_hogan")
    bad = df.filter(lhs != rhs)
    if bad.height:
        raise AssertionError(f"Hogan − Trump does not split exactly: {bad}")


def certified_precincts() -> pl.DataFrame:
    files = sorted((ROOT / "data" / "results" / "PG24" / "precinct").glob("*.csv.gz"))
    df = pl.concat([pl.read_csv(f, infer_schema_length=0) for f in files], how="diagonal_relaxed")
    want = {(PRES, "DEM"): "harris", (PRES, "REP"): "trump", (SEN, "DEM"): "alsobrooks",
            (SEN, "REP"): "hogan"}  # fmt: skip
    df = df.filter(pl.col("office").is_in([PRES, SEN]) & pl.col("party").is_in(["DEM", "REP"]))
    df = df.with_columns(
        pl.struct("office", "party")
        .map_elements(lambda r: want[(r["office"], r["party"])], pl.Utf8)
        .alias("who"),
        pl.col("total_votes").cast(pl.Int64),
    )
    return df.pivot(on="who", index=["county", "precinct"], values="total_votes",
                    aggregate_function="sum")  # fmt: skip


def suppress(df: pl.DataFrame) -> pl.DataFrame:
    """Blank counts of 1 to 9, and any share whose numerator or denominator is blanked."""
    out = df.with_columns(
        pl.when(pl.col(c).is_between(1, SUPPRESS_BELOW - 1)).then(None).otherwise(pl.col(c))
        .alias(c)
        for c in COUNTS
    )  # fmt: skip
    return out.drop(
        [c for c in out.columns if c in {e.meta.output_name() for e in shares()}]
    ).with_columns(shares())


def bands(prec: pl.DataFrame) -> pl.DataFrame:
    """Precincts grouped by Harris's two-party share: where Harris-Hogan voters were."""
    edges = [0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01]
    labels = ["under 30%", "30-40%", "40-50%", "50-60%", "60-70%", "70-80%", "80-90%", "90% and up"]
    b = prec.with_columns(
        pl.col("harris_two_party").cut(edges[1:-1], labels=labels, left_closed=True).alias("band")
    )
    return (
        b.group_by("band")
        .agg(pl.len().alias("precincts"), *[pl.col(c).sum() for c in COUNTS])
        .with_columns(shares())
        .sort("band")
    )


def pct(v: float | None) -> str:
    return "" if v is None else f"{v:.1%}"


def tables(state: dict, county: pl.DataFrame, band: pl.DataFrame, recon: dict) -> str:
    s = state
    lines = [
        "# Hogan and Trump, PG24, from the cast vote records",
        "",
        f"{s['ballots']:,} ballots. Hogan − Trump = {s['hogan_minus_trump']:+,}"
        f" = Harris voters for Hogan {s['harris_hogan']:,} + other tickets for Hogan "
        f"{s['minor_hogan']:,} + President blank then Hogan {s['blank_hogan']:,} − Trump voters "
        f"not for Hogan {s['trump_not_hogan']:,} (Alsobrooks {s['trump_alsobrooks']:,}, Scott "
        f"{s['trump_scott']:,}, blank or write-in {s['trump_blank_sen']:,}).",
        "",
        f"- Harris voters who chose Hogan: {pct(s['harris_voters_for_hogan'])}",
        f"- Trump voters who chose Hogan: {pct(s['trump_voters_for_hogan'])}",
        f"- Hogan voters who chose Harris: {pct(s['hogan_voters_from_harris'])}",
        "",
        f"Precincts: {recon['matched']:,} of {recon['precincts']:,} match the certified precinct "
        f"results for Harris, Trump, Alsobrooks and Hogan exactly. Outside Wicomico, whose "
        f"workbook was exported before its count finished, none is off by more than "
        f"{recon['max_gap_outside_wicomico']} votes.",
        "",
        "## By county",
        "",
        "| County | Ballots | Harris voters for Hogan | Share of Harris voters | Trump voters "
        "for Hogan | Trump voters for Alsobrooks | Trump voters for Scott | Hogan − Trump |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in county.iter_rows(named=True):
        lines.append(
            f"| {r['county']} | {r['ballots']:,} | {r['harris_hogan']:,} | "
            f"{pct(r['harris_voters_for_hogan'])} | {pct(r['trump_voters_for_hogan'])} | "
            f"{r['trump_alsobrooks']:,} | {r['trump_scott']:,} | {r['hogan_minus_trump']:+,} |"
        )
    lines += [
        "",
        "## Precincts by Harris's two-party share",
        "",
        "| Harris two-party share | Precincts | Ballots | Harris voters for Hogan | Share of "
        "Harris voters | Trump voters for Hogan | Hogan voters who chose Harris |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in band.iter_rows(named=True):
        lines.append(
            f"| {r['band']} | {r['precincts']:,} | {r['ballots']:,} | {r['harris_hogan']:,} | "
            f"{pct(r['harris_voters_for_hogan'])} | {pct(r['trump_voters_for_hogan'])} | "
            f"{pct(r['hogan_voters_from_harris'])} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    df = choices()
    pairs = (
        df.group_by("county", "pres", "sen").agg(pl.len().alias("ballots"))
        .sort("county", "ballots", descending=[False, True])
    )  # fmt: skip
    pairs.write_csv(OUT / "pairs_county.csv")

    county = tally(df, ["county"]).sort("county")
    state = tally(df.with_columns(pl.lit("Maryland").alias("county")), ["county"])
    county = pl.concat([county, state])
    check(county)
    county.write_csv(OUT / "county.csv")

    prec = tally(df, ["county", "precinct"]).sort("county", "precinct")
    check(prec)
    cert = certified_precincts()
    joined = prec.join(cert, on=["county", "precinct"], how="left", suffix="_certified")
    gap = pl.max_horizontal(
        (pl.col(c).cast(pl.Int64) - pl.col(f"{c}_certified")).abs()
        for c in ("harris", "trump", "alsobrooks", "hogan")
    ).alias("gap")
    joined = joined.with_columns(gap)
    # Wicomico's PG24 workbook was exported before its count finished (data/cvr/README.md)
    rest = joined.filter(pl.col("county") != "Wicomico")
    recon = {
        "precincts": prec.height,
        "matched": joined.filter(pl.col("gap") == 0).height,
        "max_gap_outside_wicomico": rest["gap"].max(),
    }
    band = bands(prec)
    band.write_csv(OUT / "precinct_bands.csv")
    suppress(prec).write_csv(OUT / "precinct.csv")

    md = tables(state.row(0, named=True), county, band, recon)
    (OUT / "tables.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
