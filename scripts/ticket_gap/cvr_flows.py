"""Where the Democrats' lead over Moore came from, ballot by ballot, from the cast vote records.

analyze.py can only bound the answer from county totals. The cast vote records
(``data/cvr/<E>/split_pairs.csv``, built by ``make cvr``) show, for every ballot card with both
contests, the governor choice and the Attorney General or Comptroller choice together. Brown's
lead over Moore on those cards splits exactly into what he gained from voters who did not
choose Moore and what Moore lost from voters who did not choose Brown:

- ``minor_in``: minor-party governor voters (GRN, WCP; in GG22 also LIB) who chose the Democrat;
- ``cox_in`` / ``moore_out``: Cox voters who chose the Democrat, Moore voters who chose the
  Republican; ``crossover_net`` is the difference;
- ``blank_in`` / ``blank_out``: governor left blank, overvoted or written in, then the Democrat;
  Moore, then the down-ballot contest left blank, overvoted or written in; ``blank_net``.

``lead = minor_in + crossover_net + blank_net``, exactly. The CVRs differ slightly from the
certified count (``data/cvr/<E>/reconciliation.csv``); Kent's GG22 workbook is about 3% short.

Run from the repository root::

    uv run python scripts/ticket_gap/cvr_flows.py

Writes ``cvr_flows.csv`` and ``cvr_tables.md`` to ``data/cvr/analyses/ticket_gap/``.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parents[2] / "data" / "cvr" / "analyses" / "ticket_gap"
GOV = "Governor / Lt. Governor"
CONTESTS = {"Attorney General": "Brown", "Comptroller": "Lierman"}
SKIP = ["undervote", "overvote", "write-in"]


def flows(election: str) -> pl.DataFrame:
    sp = pl.read_csv(ROOT / "data" / "cvr" / election / "split_pairs.csv")
    sp = sp.filter((pl.col("first_office") == GOV) & pl.col("second_office").is_in(CONTESTS))
    g, d = pl.col("first_choice"), pl.col("second_choice")
    minor = ~g.is_in(["DEM", "REP", *SKIP])
    c = pl.col("cards")
    return (
        sp.group_by("county", "second_office")
        .agg(
            c.sum().alias("cards"),
            c.filter(g == "DEM").sum().alias("moore"),
            c.filter(d == "DEM").sum().alias("down_dem"),
            c.filter(minor).sum().alias("minor_voters"),
            c.filter(minor & (d == "DEM")).sum().alias("minor_in"),
            c.filter(minor & (d == "REP")).sum().alias("minor_to_rep"),
            c.filter(minor & d.is_in(SKIP)).sum().alias("minor_skip"),
            c.filter((g == "REP") & (d == "DEM")).sum().alias("cox_in"),
            c.filter((g == "DEM") & (d == "REP")).sum().alias("moore_out"),
            c.filter(g.is_in(SKIP) & (d == "DEM")).sum().alias("blank_in"),
            c.filter((g == "DEM") & d.is_in(SKIP)).sum().alias("blank_out"),
        )
        .with_columns(
            pl.lit(election).alias("election"),
            (pl.col("down_dem") - pl.col("moore")).alias("lead"),
            (pl.col("cox_in") - pl.col("moore_out")).alias("crossover_net"),
            (pl.col("blank_in") - pl.col("blank_out")).alias("blank_net"),
        )
        .with_columns((pl.col("minor_in") / pl.col("lead")).round(4).alias("minor_share_of_lead"))
        .rename({"second_office": "contest"})
        .sort(pl.col("county") == "Maryland", "contest", "county")
    )


def check(df: pl.DataFrame) -> None:
    bad = df.filter(
        pl.col("lead") != pl.col("minor_in") + pl.col("crossover_net") + pl.col("blank_net")
    )
    if bad.height:
        raise AssertionError(f"the parts do not sum to the lead: {bad}")


def n(v: int) -> str:
    return f"{v:+,}" if v else "0"


def tables(df: pl.DataFrame) -> str:
    lines = ["# Vote flows from the cast vote records", ""]
    lines += ["## Statewide", ""]
    lines += [
        "| Election | Contest | Lead over Moore | Minor-ticket voters to the Dem | Cox voters to "
        "the Dem | Moore voters to the Rep | Crossover, net | Blank or write-in, net "
        "| Minor share of lead | Minor-ticket voters: Dem / Rep / skipped |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in df.filter(pl.col("county") == "Maryland").iter_rows(named=True):
        mv = r["minor_voters"]
        lines.append(
            f"| {r['election']} | {r['contest']} | {n(r['lead'])} | {r['minor_in']:,} | "
            f"{r['cox_in']:,} | {r['moore_out']:,} | {n(r['crossover_net'])} | "
            f"{n(r['blank_net'])} | {r['minor_share_of_lead']:.0%} | "
            f"{r['minor_in'] / mv:.0%} / {r['minor_to_rep'] / mv:.0%} / "
            f"{r['minor_skip'] / mv:.0%} |"
        )
    for contest in CONTESTS:
        lines += ["", f"## By county, GG26, {contest}", ""]
        lines += [
            "| County | Lead over Moore | Minor-ticket voters to the Dem | Crossover, net | "
            "Blank or write-in, net | Minor share of lead |",
            "|---|---|---|---|---|---|",
        ]
        sub = df.filter((pl.col("election") == "GG26") & (pl.col("contest") == contest))
        for r in sub.iter_rows(named=True):
            lines.append(
                f"| {r['county']} | {n(r['lead'])} | {r['minor_in']:,} | "
                f"{n(r['crossover_net'])} | {n(r['blank_net'])} | "
                f"{r['minor_share_of_lead']:.0%} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    df = pl.concat([flows("GG26"), flows("GG22")])
    check(df)
    cols = ["election", "county", "contest", "cards", "moore", "down_dem", "lead",
            "minor_voters", "minor_in", "minor_to_rep", "minor_skip", "cox_in", "moore_out",
            "crossover_net", "blank_in", "blank_out", "blank_net", "minor_share_of_lead"]  # fmt: skip
    OUT.mkdir(parents=True, exist_ok=True)
    df.select(cols).write_csv(OUT / "cvr_flows.csv")
    (OUT / "cvr_tables.md").write_text(tables(df))
    print((OUT / "cvr_tables.md").read_text())


if __name__ == "__main__":
    main()
