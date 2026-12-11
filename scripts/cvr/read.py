"""Read the State Board's cast vote records from the zips in cvr-data/ into long parquet files.

The board's CVRs are .xlsx workbooks, one sheet ("Marked Sheet"), one row per ballot *card*:
``Cast Vote Record``, ``Precinct``, ``Ballot Style``, then a column per contest slot. A
vote-for-N contest takes N columns and only the first carries the header ("House of Delegates
(36) (500001869)"); the others are blank. A cell is a candidate ("Moore-Miller
(10009009.0007160)"), ``undervote``, ``overvote`` (printed in every slot of the contest),
``or write-in:``, or empty when the contest is not on that card. GG26 ballots run to two or
three cards, marked "001-001 [2]" in the ballot style, with nothing that ties a card to the
others of its ballot.

Run from the repository root::

    uv run python scripts/cvr/read.py [ELECTION ...] [--force]

Each workbook becomes ``cvr-data/derived/<ELECTION>/<member>.parquet``, one row per non-empty
cell, and each election gets ``manifest.json`` with the members read, their sha256 and card
counts. The zips are read in place; nothing is extracted. A workbook already read is skipped
unless ``--force``. An unknown cell or a card number seen twice in one county stops the run.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import polars as pl
from python_calamine import CalamineWorkbook

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    CANDIDATE_RE,
    CVR_DIR,
    DERIVED,
    ELECTIONS,
    TOKENS,
    ZIPS,
    card_of,
    county_of,
    parse_header,
)

FIXED = ("Cast Vote Record", "Precinct", "Ballot Style")


def contests_of(header: list) -> list[dict]:
    """Each slot column's contest: a blank header continues the contest to its left."""
    if tuple(str(h).strip() for h in header[:3]) != FIXED:
        raise ValueError(f"unexpected first columns: {header[:3]!r}")
    slots, current = [], None
    for i, h in enumerate(header[3:], 3):
        h = str(h).strip()
        if h:
            party, name, code = parse_header(h)
            current = {"contest": h, "contest_party": party, "contest_name": name,
                       "contest_code": code, "slots": []}  # fmt: skip
            slots.append(current)
        elif current is None:
            raise ValueError("a blank header before the first contest")
        current["slots"].append(i)
    return slots


def read_sheet(rows: list[list], *, election: str, county_code: str, county: str, file: str):
    """The long table for one sheet: one row per non-empty contest cell."""
    contests = contests_of(rows[0])
    body = [r for r in rows[1:] if any(v != "" for v in r)]
    width = len(rows[0])
    body = [list(r) + [""] * (width - len(r)) for r in body]
    cols = list(zip(*body)) if body else [()] * width
    cards = pl.DataFrame(
        {
            "cvr_id": [int(v) for v in cols[0]],
            "precinct": [str(v) for v in cols[1]],
            "ballot_style": [str(v) for v in cols[2]],
        }
    ).with_columns(pl.col("ballot_style").map_elements(card_of, pl.Int8).alias("card"))
    if cards["cvr_id"].n_unique() != cards.height:
        raise ValueError(f"{file}: a card number printed twice")
    slot_cols, meta = {}, []
    for c in contests:
        for n, i in enumerate(c["slots"], 1):
            key = f"s{i}"
            slot_cols[key] = [str(v) for v in cols[i]]
            meta.append({"key": key, "contest": c["contest"], "contest_party": c["contest_party"],
                         "contest_name": c["contest_name"], "contest_code": c["contest_code"],
                         "vote_for": len(c["slots"]), "slot": n})  # fmt: skip
    wide = pl.concat([cards, pl.DataFrame(slot_cols)], how="horizontal")
    long = (
        wide.unpivot(index=["cvr_id", "precinct", "ballot_style", "card"], variable_name="key")
        .filter(pl.col("value") != "")
        .join(pl.DataFrame(meta, schema_overrides={"contest_party": pl.Utf8}), on="key")
        .drop("key")
    )
    cand = pl.col("value").str.extract_groups(CANDIDATE_RE.pattern)
    long = long.with_columns(
        cand.struct.field("1").alias("candidate"),
        cand.struct.field("2").alias("candidate_id"),
        pl.col("value").replace_strict(TOKENS, default=None).alias("kind"),
    ).with_columns(
        pl.when(pl.col("candidate").is_not_null()).then(pl.lit("vote"))
        .otherwise(pl.col("kind")).alias("kind")
    )  # fmt: skip
    bad = long.filter(pl.col("kind").is_null())["value"].unique().to_list()
    if bad:
        raise ValueError(f"{file}: cells that are neither a candidate nor a known mark: {bad[:5]}")
    return long.drop("value").with_columns(
        pl.lit(election).alias("election"),
        pl.lit(county_code).alias("county_code"),
        pl.lit(county).alias("county"),
        pl.lit(file).alias("file"),
    ), len(body)


def members(election: str):
    """(zip path, member name) for every workbook of an election."""
    for zname, prefixes in ZIPS.items():
        for prefix, code in prefixes.items():
            if code != election:
                continue
            zpath = CVR_DIR / zname
            with zipfile.ZipFile(zpath) as z:
                names = [n for n in z.namelist() if n.startswith(prefix)]
            for n in sorted(names):
                if n.lower().endswith(".xlsx") and not Path(n).name.startswith("~$"):
                    yield zpath, n


def read_election(election: str, force: bool = False) -> dict:
    out_dir = DERIVED / election
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    seen = {}
    for zpath, member in members(election):
        county_code, county = county_of(member)
        stem = Path(member).name.removesuffix(".xlsx").replace(" ", "_")
        target = out_dir / f"{stem}.parquet"
        if target.exists() and member in manifest and not force:
            entry = manifest[member]
        else:
            with zipfile.ZipFile(zpath) as z:
                data = z.read(member)
            wb = CalamineWorkbook.from_filelike(io.BytesIO(data))
            if len(wb.sheet_names) != 1:
                raise ValueError(f"{member}: expected one sheet, found {wb.sheet_names}")
            rows = wb.get_sheet_by_index(0).to_python()
            long, ncards = read_sheet(
                rows, election=election, county_code=county_code, county=county,
                file=Path(member).name,
            )  # fmt: skip
            long.write_parquet(target)
            entry = {
                "zip": zpath.name, "member": member, "parquet": target.name,
                "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
                "county_code": county_code, "county": county, "cards": ncards,
            }  # fmt: skip
            manifest[member] = entry
            print(f"{election} {county:<16} {ncards:>7,} cards  {Path(member).name}")
        ids = pl.read_parquet(target, columns=["cvr_id"])["cvr_id"].unique()
        prior = seen.setdefault(county, set())
        dup = prior.intersection(ids.to_list())
        if dup:
            raise ValueError(f"{election} {county}: card numbers in two files, e.g. {min(dup)}")
        prior.update(ids.to_list())
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def scan(election: str) -> pl.LazyFrame:
    """Every cell of an election, read lazily from the parquet files read_election wrote."""
    files = sorted((DERIVED / election).glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"run scripts/cvr/read.py {election} first")
    return pl.scan_parquet(files)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("elections", nargs="*", default=list(ELECTIONS))
    ap.add_argument("--force", action="store_true", help="read workbooks already read again")
    args = ap.parse_args()
    for e in args.elections:
        if e not in ELECTIONS:
            raise SystemExit(f"unknown election {e!r}; one of {', '.join(ELECTIONS)}")
        m = read_election(e, args.force)
        print(f"{e}: {len(m)} workbooks, {sum(v['cards'] for v in m.values()):,} cards")


if __name__ == "__main__":
    main()
