"""Build skipjack.db from cleaned CSVs in data/."""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
from pathlib import Path

import polars as pl
from polars.exceptions import PolarsError

from skipjack.models import SCHEMA_SQL
from skipjack.pipeline.officials import load_officials
from skipjack.pipeline.reports_data import load_reports
from skipjack.pipeline.provenance import sidecar_path
from skipjack.pipeline.results import (
    COUNTY_CODES,
    QUESTION_TITLE_COLUMNS,
    RESULTS_ELECTIONS,
    ROW_TOTAL_EXCEPTIONS,
    county_slug,
    question_number,
    question_third,
)

logger = logging.getLogger(__name__)


class TurnoutLoadError(RuntimeError):
    """A turnout snapshot contradicts itself or has no provenance sidecar."""


class ResultsLoadError(RuntimeError):
    """A county or precinct results CSV contradicts its sidecar or the registry, or has no sidecar."""


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = PROJECT_ROOT / "skipjack.db"

# subdirectory of data/voter_registration -> (table, columns)
TABLES = {
    "monthly": (
        "voter_registration",
        ["report_date", "county", "party", "party_name", "active_voters"],
    ),
    "activity": (
        "registration_activity",
        ["report_date", "county", "measure", "party", "value"],
    ),
    "summary": (
        "registration_summary",
        ["report_date", "section", "category", "party", "value"],
    ),
}


def create_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA_SQL)
    return conn


def load_provenance(csv_path: Path) -> dict | None:
    sidecar = sidecar_path(csv_path)
    if sidecar.exists():
        return json.loads(sidecar.read_text())
    return None


def _source_fields(prov: dict) -> tuple:
    """The provenance every source row shares, after its key columns."""
    return (
        prov["source_url"],
        prov["source_name"],
        prov["document_title"],
        prov["fetch_date"],
        prov.get("sha256_original", ""),
        prov.get("extraction_method", ""),
        json.dumps(prov.get("checks", {})),
        prov.get("notes", ""),
    )


def _upsert_source(conn: sqlite3.Connection, prov: dict) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO sources
           (source_id, source_url, source_name, document_title, fetch_date, sha256,
            extraction_method, checks_json, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (prov["source_id"], *_source_fields(prov)),
    )


def load_table(conn: sqlite3.Connection, subdir: str, data_dir: Path = DATA_DIR) -> int:
    table, columns = TABLES[subdir]
    src_dir = data_dir / "voter_registration" / subdir
    if not src_dir.exists():
        logger.warning("No data at %s", src_dir)
        return 0

    placeholders = ", ".join("?" for _ in range(len(columns) + 1))
    sql = f"INSERT INTO {table} (source_id, {', '.join(columns)}) VALUES ({placeholders})"
    total = 0
    for csv_path in sorted(src_dir.glob("*.csv")):
        prov = load_provenance(csv_path)
        source_id = prov["source_id"] if prov else csv_path.stem
        if prov:
            _upsert_source(conn, prov)
        schema = {c: pl.String for c in columns if c not in ("active_voters", "value")}
        df = pl.read_csv(csv_path, schema_overrides=schema)
        conn.executemany(sql, ((source_id, *row) for row in df.select(columns).iter_rows()))
        total += len(df)
    logger.info("Loaded %s: %d rows", table, total)
    return total


VOTER_FILE_DIMS = [
    "county", "party_group", "party", "status", "election", "age_band", "generation",
    "reg_year", "district_type", "district", "gender", "voter_type", "eligible_elections",
    "reg_window", "reg_week", "race",
]  # fmt: skip
VOTER_FILE_COLUMNS = ["snapshot_date", "metric", *VOTER_FILE_DIMS, "count", "eligible", "voters"]


def load_voter_file(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> int:
    """Load every data/voter_file/<snapshot>/ directory. Returns the number of cells loaded."""
    root = data_dir / "voter_file"
    if not root.exists():
        return 0

    sql = (
        f"INSERT INTO voter_file_counts ({', '.join(VOTER_FILE_COLUMNS)}) "
        f"VALUES ({', '.join(':' + c for c in VOTER_FILE_COLUMNS)})"
    )
    total = 0
    for snapshot_dir in sorted(p for p in root.iterdir() if (p / "snapshot.json").exists()):
        meta_path = snapshot_dir / "snapshot.json"
        meta = json.loads(meta_path.read_text())
        prov = load_provenance(meta_path)
        if prov:
            _upsert_source(conn, prov)
        conn.execute(
            "INSERT INTO voter_file_snapshots (snapshot_date, source_id, meta_json) VALUES (?, ?, ?)",
            (meta["snapshot_date"], prov["source_id"] if prov else None, json.dumps(meta)),
        )
        for metric_path in sorted(snapshot_dir.glob("*.json")):
            if metric_path.name.startswith("snapshot"):
                continue
            payload = json.loads(metric_path.read_text())
            rows = (
                {
                    "snapshot_date": payload["snapshot_date"],
                    "metric": payload["metric"],
                    **dict.fromkeys(VOTER_FILE_DIMS),
                    "count": None,
                    "eligible": None,
                    "voters": None,
                    **row,
                }
                for row in payload["rows"]
            )
            conn.executemany(sql, rows)
            total += len(payload["rows"])
        logger.info("Loaded voter file snapshot %s", meta["snapshot_date"])
    return total


def _upsert_turnout_source(conn: sqlite3.Connection, prov: dict, as_of: str) -> None:
    """The as-of date comes from the CSV's file name; the sidecar carries the rest."""
    conn.execute(
        """INSERT OR REPLACE INTO turnout_sources
           (source_id, election, family, geography, as_of, source_url, source_name,
            document_title, fetch_date, sha256, extraction_method, checks_json, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            prov["source_id"],
            prov["election"],
            prov["family"],
            prov["geography"],
            as_of,
            *_source_fields(prov),
        ),
    )


def _check_turnout_snapshot(df: pl.DataFrame, prov: dict, csv_path: Path) -> None:
    """Every snapshot must agree with its file name and its provenance sidecar."""
    as_of = csv_path.stem
    bad_as_of = df.filter(pl.col("as_of").is_null() | (pl.col("as_of") != as_of))
    if bad_as_of.height:
        found = bad_as_of["as_of"].unique().to_list()
        raise TurnoutLoadError(
            f"{csv_path}: rows carry as_of {found} but the file name says {as_of!r}"
        )
    for col in ("election", "family", "geography"):
        values = df[col].unique().to_list()
        expected = prov.get(col, "")
        if len(values) != 1 or values[0] != expected:
            raise TurnoutLoadError(
                f"{csv_path}: {col} column holds {values} but the sidecar says {expected!r}"
            )


def load_turnout(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> int:
    """Load every data/turnout/<election>/<family>/<geography>/<as-of>.csv snapshot."""
    root = data_dir / "turnout"
    if not root.exists():
        return 0
    columns = [
        "as_of",
        "election",
        "family",
        "geography",
        "county",
        "district",
        "category",
        "party",
        "measure",
        "value",
    ]
    overrides = {c: pl.String for c in columns if c != "value"}
    overrides["value"] = pl.Int64
    sql = (
        f"INSERT INTO turnout_counts (source_id, {', '.join(columns)}) "
        f"VALUES (?, {', '.join('?' * len(columns))})"
    )
    total = 0
    for csv_path in sorted(root.glob("*/*/*/*.csv")):
        prov = load_provenance(csv_path)
        if not prov:
            raise TurnoutLoadError(
                f"{csv_path}: no provenance sidecar; refusing to load an unattributable snapshot"
            )
        try:
            df = pl.read_csv(csv_path, schema_overrides=overrides).select(columns)
        except PolarsError as e:
            raise TurnoutLoadError(f"{csv_path}: {e}") from e
        _check_turnout_snapshot(df, prov, csv_path)
        _upsert_turnout_source(conn, prov, csv_path.stem)
        conn.executemany(sql, ((prov["source_id"], *row) for row in df.iter_rows()))
        total += len(df)
    logger.info("Loaded turnout: %d rows", total)
    return total


_RESULTS_TEXT = ["election", "county", "party_file", "office", "district", "candidate", "party"]


def _normalize_district(district: str) -> str:
    """A purely numeric district drops its leading zeros ("01" -> "1"); "1A" and "" stay.

    PP20's Dorchester file prints "01" where the other counties print "1". Only ASCII digits
    count (str.isdigit alone accepts "²", which int() rejects). "00" becomes "0": no contest
    uses it as a district (00 is the statewide *county* code), so it is only normalized, not
    given a meaning. The same rule numbers ballot questions, so results.question_number holds it.
    """
    return question_number(district)


def load_results(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> int:
    """Load every data/results/<CODE>/county/*.csv, melting the vote-type columns.

    Returns the number of results_county rows loaded.
    """
    root = data_dir / "results"
    if not root.exists():
        return 0
    next_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM results_county").fetchone()[0] + 1
    total = 0
    for csv_path in sorted(root.glob("*/county/*.csv")):
        prov = load_provenance(csv_path)
        if not prov:
            raise ResultsLoadError(
                f"{csv_path}: no provenance sidecar; refusing to load an unattributable file"
            )
        code = csv_path.parent.parent.name
        election = RESULTS_ELECTIONS.get(code)
        if election is None:
            raise ResultsLoadError(f"{csv_path}: unknown election code {code!r}")
        stems = [stem for _, stem in election.vote_types]
        against = election.kind == "general"
        overrides = {c: pl.String for c in _RESULTS_TEXT}
        overrides |= {"winner": pl.Int64, "write_in": pl.Int64, "total_votes": pl.Int64}
        overrides |= {f"{stem}_votes": pl.Int64 for stem in stems}
        if against:
            overrides |= {f"{stem}_against": pl.Int64 for stem in stems}
            overrides["total_against"] = pl.Int64
        try:
            df = pl.read_csv(
                csv_path, schema_overrides=overrides, missing_utf8_is_empty_string=True
            )
        except PolarsError as e:
            raise ResultsLoadError(f"{csv_path}: {e}") from e
        needed = [*overrides]
        missing = [c for c in needed if c not in df.columns]
        if missing:
            raise ResultsLoadError(f"{csv_path}: missing columns {missing} for {code}")
        if df.height == 0:
            raise ResultsLoadError(f"{csv_path}: no rows")
        _check_results_file(df, prov, csv_path, code)
        _check_results_cells(df, csv_path)
        df = df.with_columns(
            pl.col("district").map_elements(_normalize_district, return_dtype=pl.String)
        )
        _upsert_source(conn, prov)
        # the rows whose printed total the parser accepted as the board's own arithmetic
        # (results.ROW_TOTAL_EXCEPTIONS), listed in the sidecar: accepted here only as listed,
        # and only as many as the registry says that file has
        county, party_file = df["county"][0], df["party_file"][0]
        listed = prov.get("checks", {}).get("row_total_exceptions", [])
        exceptions = {}
        for i, x in enumerate(listed, start=1):
            try:
                exceptions[
                    (x["office"], _normalize_district(x["district"]), x["candidate"], x["party"])
                ] = (x["total_votes"], x["sum_of_vote_types"])
            except (KeyError, TypeError) as e:
                raise ResultsLoadError(
                    f"{csv_path}: row_total_exceptions entry {i} in the sidecar is malformed "
                    f"({e!r})"
                ) from None
        registered = ROW_TOTAL_EXCEPTIONS.get((code, county, party_file), 0)
        if len(listed) != registered:
            raise ResultsLoadError(
                f"{csv_path}: the sidecar lists {len(listed)} row-total exceptions, but the "
                f"registry lists {registered} for {code} {county} {party_file}"
            )
        unused = set(exceptions)

        county_rows, vote_rows = [], []
        for row in df.with_row_index("_line", offset=2).iter_rows(named=True):
            vote_sum = 0
            for stem in stems:
                votes = row[f"{stem}_votes"]
                if votes is None:
                    raise ResultsLoadError(
                        f"{csv_path}: blank {stem}_votes for {row['candidate']} "
                        f"(row {row['_line']})"
                    )
                vote_sum += votes
                vote_rows.append(
                    (next_id, stem, votes, row[f"{stem}_against"] if against else None)
                )
            if against:
                seen = [row[f"{stem}_against"] for stem in stems]
                seen = [a for a in seen if a is not None]
                total_against = row["total_against"]
                if seen and sum(seen) != (total_against or 0):
                    raise ResultsLoadError(
                        f"{csv_path}: row {row['_line']} ({row['candidate']}): total against "
                        f"{total_against} != sum of vote types against {sum(seen)}"
                    )
            if vote_sum != row["total_votes"]:
                key = (row["office"], row["district"], row["candidate"], row["party"])
                if exceptions.get(key) != (row["total_votes"], vote_sum):
                    raise ResultsLoadError(
                        f"{csv_path}: {row['candidate']}: total votes {row['total_votes']} "
                        f"!= sum of vote types {vote_sum}"
                    )
                unused.discard(key)
            county_rows.append(
                (
                    next_id,
                    prov["source_id"],
                    *(row[c] for c in _RESULTS_TEXT),
                    row["winner"],
                    row["write_in"],
                    row["total_votes"],
                    row["total_against"] if against else None,
                )
            )
            next_id += 1
        if unused:
            office, district, candidate, party = sorted(unused)[0]
            raise ResultsLoadError(
                f"{csv_path}: the sidecar lists a row-total exception for {office} {district} / "
                f"{candidate} ({party}), but the file has no such row with that total"
            )
        conn.executemany(
            """INSERT INTO results_county
               (id, source_id, election, county, party_file, office, district, candidate, party,
                winner, write_in, total_votes, total_against)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            county_rows,
        )
        conn.executemany(
            "INSERT INTO results_votes (result_id, vote_type, votes, votes_against) "
            "VALUES (?, ?, ?, ?)",
            vote_rows,
        )
        total += len(county_rows)
    logger.info("Loaded results: %d rows", total)
    return total


def _check_results_cells(df: pl.DataFrame, csv_path: Path) -> None:
    """Cells the schema needs must not be blank (they would reach SQLite as NULL)."""
    for column in ("winner", "write_in", "total_votes"):
        blank = df.with_row_index("_line", offset=2).filter(pl.col(column).is_null())
        if blank.height:
            first = blank.row(0, named=True)
            raise ResultsLoadError(
                f"{csv_path}: blank {column} for {first['candidate']!r} (row {first['_line']})"
            )


def _check_results_file(
    df: pl.DataFrame, prov: dict, csv_path: Path, code: str, level: str = "county"
) -> None:
    """The CSV (a county or, with level="precinct", a gzipped precinct file) must agree with its
    sidecar, its directory and its file name."""
    elections = df["election"].unique().to_list()
    if elections != [prov.get("election", "")] or elections != [code]:
        raise ResultsLoadError(
            f"{csv_path}: election column holds {elections} but the sidecar says "
            f"{prov.get('election', '')!r} and the directory says {code!r}"
        )
    name = csv_path.name.removesuffix(".gz").removesuffix(".csv")
    number, _, rest = name.partition("-")
    county = COUNTY_CODES.get(number)
    if county is None or not rest.startswith(county_slug(county) + "-"):
        raise ResultsLoadError(f"{csv_path}: file name does not match a registry county")
    counties = df["county"].unique().to_list()
    if counties != [county]:
        raise ResultsLoadError(
            f"{csv_path}: county column holds {counties} but the file is {county!r}"
        )
    party_file = rest[len(county_slug(county)) + 1 :]
    expected_id = f"sbe-results-{code}-{level}-{number}-{party_file}"
    if prov.get("source_id") != expected_id:
        raise ResultsLoadError(
            f"{csv_path}: sidecar source_id {prov.get('source_id')!r} does not match the file "
            f"name (expected {expected_id!r})"
        )
    rows = (prov.get("checks") or {}).get("rows")
    if rows is not None and rows != df.height:
        raise ResultsLoadError(
            f"{csv_path}: {df.height} data rows but the sidecar's checks say {rows}"
        )
    party_files = df["party_file"].unique().to_list()
    if party_files != [party_file]:
        raise ResultsLoadError(
            f"{csv_path}: party_file column holds {party_files} but the file name says {party_file!r}"
        )


def _check_county_source(path: Path, prov: dict) -> None:
    """A precinct file loads only beside the county file revision it was checked against: its
    sidecar's checks.county_source must name the county CSV's own source_id and sha256.

    Shared by the candidates (results/<CODE>/precinct/<stem>.csv.gz beside
    results/<CODE>/county/<stem>.csv) and the ballot questions (results/<CODE>/questions/
    precinct/ beside questions/county/): in both the county CSV is the sibling county/ folder's
    file of the same name, plain."""
    county_csv = path.parent.parent / "county" / (path.name.removesuffix(".gz"))
    recorded = (prov.get("checks") or {}).get("county_source") or {}
    county_prov = load_provenance(county_csv) if county_csv.exists() else None
    if county_prov is None:
        raise ResultsLoadError(
            f"{path}: its county file {county_csv} (or that file's sidecar) is absent; "
            "re-run skipjack results-parse"
        )
    current = {
        "source_id": county_prov.get("source_id"),
        "sha256": county_prov.get("sha256_original"),
    }
    if recorded != current:
        was = (recorded.get("sha256") or "none")[:12]
        now = (current["sha256"] or "none")[:12]
        if recorded.get("source_id") != current["source_id"]:
            was = f"{recorded.get('source_id')} {was}"
            now = f"{current['source_id']} {now}"
        raise ResultsLoadError(
            f"{path} was checked against county revision {was} but the county file is {now}; "
            "re-run skipjack results-parse"
        )


_PRECINCT_ID = r"^\d{3}-\d{3}$"


def _check_precinct_ids(df: pl.DataFrame, path: Path) -> None:
    """Every precinct value is the board's DDD-PPP (election district, precinct)."""
    bad = df.with_row_index("_line", offset=2).filter(
        ~pl.col("precinct").str.contains(_PRECINCT_ID)
    )
    if bad.height:
        first = bad.row(0, named=True)
        raise ResultsLoadError(
            f"{path}: precinct {first['precinct']!r} (row {first['_line']}) is not DDD-PPP"
        )


_PRECINCT_TEXT = [
    "election", "county", "party_file", "precinct", "congressional", "legislative",
    "office", "district", "candidate", "party",
]  # fmt: skip


def load_results_precinct(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> int:
    """Load every data/results/<CODE>/precinct/*.csv.gz, melting the vote-type columns as
    load_results does. Each row's totals must be the sums of its vote types (the parser computed
    or checked them). Returns the number of results_precinct rows loaded."""
    root = data_dir / "results"
    if not root.exists():
        return 0
    next_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM results_precinct").fetchone()[0] + 1
    total = 0
    for path in sorted(root.glob("*/precinct/*.csv.gz")):
        prov = load_provenance(path)
        if not prov:
            raise ResultsLoadError(
                f"{path}: no provenance sidecar; refusing to load an unattributable file"
            )
        code = path.parent.parent.name
        election = RESULTS_ELECTIONS.get(code)
        if election is None:
            raise ResultsLoadError(f"{path}: unknown election code {code!r}")
        stems = [stem for _, stem in election.precinct_vote_types]
        against = election.kind == "general"
        overrides = {c: pl.String for c in _PRECINCT_TEXT}
        overrides |= {"winner": pl.Int64, "write_in": pl.Int64, "total_votes": pl.Int64}
        overrides |= {f"{stem}_votes": pl.Int64 for stem in stems}
        if against:
            overrides |= {f"{stem}_against": pl.Int64 for stem in stems}
            overrides["total_against"] = pl.Int64
        try:
            # a blank text cell (written "" by the parser) reads as "", not null
            df = pl.read_csv(path, schema_overrides=overrides, missing_utf8_is_empty_string=True)
        except PolarsError as e:
            raise ResultsLoadError(f"{path}: {e}") from e
        missing = [c for c in overrides if c not in df.columns]
        if missing:
            raise ResultsLoadError(f"{path}: missing columns {missing} for {code}")
        if df.height == 0:
            raise ResultsLoadError(f"{path}: no rows")
        _check_results_file(df, prov, path, code, level="precinct")
        _check_county_source(path, prov)
        _check_results_cells(df, path)
        _check_precinct_ids(df, path)
        df = df.with_columns(
            pl.col("district").map_elements(_normalize_district, return_dtype=pl.String)
        )
        _upsert_source(conn, prov)
        precinct_rows, vote_rows = [], []
        for row in df.with_row_index("_line", offset=2).iter_rows(named=True):
            where = f"{path}: row {row['_line']} ({row['candidate']})"
            vote_sum = 0
            for stem in stems:
                votes = row[f"{stem}_votes"]
                if votes is None:
                    raise ResultsLoadError(f"{where}: blank {stem}_votes")
                vote_sum += votes
                vote_rows.append(
                    (next_id, stem, votes, row[f"{stem}_against"] if against else None)
                )
            if vote_sum != row["total_votes"]:
                raise ResultsLoadError(
                    f"{where}: total votes {row['total_votes']} != sum of vote types {vote_sum}"
                )
            if against:
                seen = [row[f"{stem}_against"] for stem in stems]
                seen = [a for a in seen if a is not None]
                if seen and sum(seen) != (row["total_against"] or 0):
                    raise ResultsLoadError(
                        f"{where}: total against {row['total_against']} != sum of vote types "
                        f"against {sum(seen)}"
                    )
            precinct_rows.append(
                (
                    next_id,
                    prov["source_id"],
                    *(row[c] for c in _PRECINCT_TEXT),
                    row["winner"],
                    row["write_in"],
                    row["total_votes"],
                    row["total_against"] if against else None,
                )
            )
            next_id += 1
        conn.executemany(
            """INSERT INTO results_precinct
               (id, source_id, election, county, party_file, precinct, congressional,
                legislative, office, district, candidate, party, winner, write_in, total_votes,
                total_against)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            precinct_rows,
        )
        conn.executemany(
            "INSERT INTO results_precinct_votes (result_id, vote_type, votes, votes_against) "
            "VALUES (?, ?, ?, ?)",
            vote_rows,
        )
        total += len(precinct_rows)
    logger.info("Loaded precinct results: %d rows", total)
    return total


_QUESTION_SIDES = ("votes", "against", "third")


def _check_question_file(
    df: pl.DataFrame, prov: dict, path: Path, code: str, geography: str
) -> None:
    """A question CSV must agree with its sidecar, its directory and its file name
    (<cc>-<slug>.csv or .csv.gz)."""
    elections = df["election"].unique().to_list()
    if elections != [prov.get("election", "")] or elections != [code]:
        raise ResultsLoadError(
            f"{path}: election column holds {elections} but the sidecar says "
            f"{prov.get('election', '')!r} and the directory says {code!r}"
        )
    if (prov.get("family"), prov.get("geography")) != ("questions", geography):
        raise ResultsLoadError(
            f"{path}: the sidecar says family {prov.get('family')!r}, geography "
            f"{prov.get('geography')!r}; expected 'questions', {geography!r}"
        )
    number, _, slug = path.name.removesuffix(".gz").removesuffix(".csv").partition("-")
    county = COUNTY_CODES.get(number)
    if county is None or slug != county_slug(county):
        raise ResultsLoadError(f"{path}: file name does not match a registry county")
    counties = df["county"].unique().to_list()
    if counties != [county]:
        raise ResultsLoadError(f"{path}: county column holds {counties} but the file is {county!r}")
    role = "question" if geography == "county" else "question-precinct"
    expected = f"sbe-results-{code}-{role}-{number}"
    if prov.get("source_id") != expected:
        raise ResultsLoadError(
            f"{path}: sidecar source_id {prov.get('source_id')!r} does not match the file name "
            f"(expected {expected!r})"
        )
    rows = (prov.get("checks") or {}).get("rows")
    if rows is not None and rows != df.height:
        raise ResultsLoadError(f"{path}: {df.height} data rows but the sidecar's checks say {rows}")


def load_results_questions(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> int:
    """Load every data/results/<CODE>/questions/county/*.csv and questions/precinct/*.csv.gz,
    melting the vote types into results_question_votes. Each row's totals must be the sums of
    its vote types (For, Against and, where the files print one, the third choice: a total_third
    with no third-choice cell printed must be blank or 0). A precinct file loads only beside the
    county question file revision it was checked against (_check_county_source). Returns the
    number of results_questions rows loaded."""
    root = data_dir / "results"
    if not root.exists():
        return 0
    next_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM results_questions").fetchone()[0] + 1
    total = 0
    paths = sorted(root.glob("*/questions/county/*.csv"))
    paths += sorted(root.glob("*/questions/precinct/*.csv.gz"))
    for path in paths:
        geography = path.parent.name
        precinct = geography == "precinct"
        prov = load_provenance(path)
        if not prov:
            raise ResultsLoadError(
                f"{path}: no provenance sidecar; refusing to load an unattributable file"
            )
        code = path.parents[2].name
        election = RESULTS_ELECTIONS.get(code)
        if election is None:
            raise ResultsLoadError(f"{path}: unknown election code {code!r}")
        types = election.precinct_vote_types if precinct else election.vote_types
        stems = [stem for _, stem in types]
        sides = _QUESTION_SIDES if question_third(election) else _QUESTION_SIDES[:2]
        text = ["election", "county", "question", "how_it_runs"]
        text += ["precinct", "congressional", "legislative"] if precinct else []
        overrides = {c: pl.String for c in text} | {"winner": pl.Int64}
        overrides |= {f"{stem}_{side}": pl.Int64 for stem in stems for side in sides}
        overrides |= {f"total_{side}": pl.Int64 for side in sides}
        try:
            # a blank text cell (written "" by the parser) reads as "", not null
            df = pl.read_csv(path, schema_overrides=overrides, missing_utf8_is_empty_string=True)
        except PolarsError as e:
            raise ResultsLoadError(f"{path}: {e}") from e
        missing = [c for c in overrides if c not in df.columns]
        if missing:
            raise ResultsLoadError(f"{path}: missing columns {missing} for {code}")
        # the titles from the unofficial count come all together or not at all
        titled = [c for c in QUESTION_TITLE_COLUMNS if c in df.columns]
        if titled and titled != QUESTION_TITLE_COLUMNS:
            raise ResultsLoadError(f"{path}: title columns {titled} without the rest")
        if titled:
            for c in titled:
                if df[c].dtype != pl.String:
                    df = df.with_columns(pl.col(c).cast(pl.String))
            blank = [c for c in titled if df[c].fill_null("").str.len_chars().min() == 0]
            if blank:
                raise ResultsLoadError(f"{path}: blank {blank}")
        # a column the election's files do not have (a *_third in a coded-layout file, a vote
        # type from another year) would be dropped unread: refuse it
        unexpected = [c for c in df.columns if c not in overrides and c not in titled]
        if unexpected:
            raise ResultsLoadError(f"{path}: unexpected columns {unexpected} for {code}")
        if df.height == 0:
            raise ResultsLoadError(f"{path}: no rows")
        _check_question_file(df, prov, path, code, geography)
        if precinct:
            _check_county_source(path, prov)
            _check_precinct_ids(df, path)
        _upsert_source(conn, prov)
        question_rows, vote_rows = [], []
        for row in df.with_row_index("_line", offset=2).iter_rows(named=True):
            where = f"{path}: row {row['_line']}, question {row['question']}"
            if row["question"] != question_number(row["question"]):
                raise ResultsLoadError(
                    f"{where}: question number not as the parser writes it "
                    f"({question_number(row['question'])!r}); parse it again"
                )
            if row["winner"] is None:
                raise ResultsLoadError(f"{where}: blank winner")
            sums: dict[str, int | None] = {"votes": 0, "against": 0, "third": None}
            for stem in stems:
                for side in sides:
                    n = row[f"{stem}_{side}"]
                    if n is None and side != "third":
                        raise ResultsLoadError(f"{where}: blank {stem}_{side}")
                    if n is not None:
                        sums[side] = (sums[side] or 0) + n
                vote_rows.append(
                    (next_id, stem, row[f"{stem}_votes"], row[f"{stem}_against"],
                     row.get(f"{stem}_third"))
                )  # fmt: skip
            for side in sides:
                printed = row[f"total_{side}"]
                if side == "third":  # a 0 over blank cells agrees, as in the reader
                    agrees = (printed or 0) == (sums[side] or 0) and (
                        printed is not None or sums[side] is None
                    )
                else:
                    agrees = printed == sums[side]
                if not agrees:
                    raise ResultsLoadError(
                        f"{where}: total {side} {printed} != sum of vote types {sums[side]}"
                    )
            question_rows.append(
                (
                    next_id, prov["source_id"], code, geography, row["county"],
                    row.get("precinct"), row.get("congressional"), row.get("legislative"),
                    row["question"], row.get("question_type"), row.get("title"),
                    row.get("text_url"), row["how_it_runs"], row["winner"],
                    row["total_votes"], row["total_against"], row.get("total_third"),
                )
            )  # fmt: skip
            next_id += 1
        conn.executemany(
            """INSERT INTO results_questions
               (id, source_id, election, geography, county, precinct, congressional, legislative,
                question, question_type, title, text_url, how_it_runs, winner, total_votes,
                total_against, total_third)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            question_rows,
        )
        conn.executemany(
            "INSERT INTO results_question_votes (question_id, vote_type, votes, votes_against, "
            "votes_third) VALUES (?, ?, ?, ?, ?)",
            vote_rows,
        )
        total += len(question_rows)
    logger.info("Loaded ballot questions: %d rows", total)
    return total


# --- the unofficial running count (see pipeline/results_unofficial.py) ------------------------

_UNOFFICIAL_INTS = {"vote_for", "precincts_reported", "precincts_total"}
_UNOFFICIAL_TEXT = [
    "election", "snapshot", "last_refreshed", "county", "kind", "office", "district", "area",
    "vote_for", "seat_rule", "candidate_heading", "detail", "text_url", "precincts_reported",
    "precincts_total", "candidate", "choice", "party",
]  # fmt: skip
_UNOFFICIAL_KINDS = {"contest", "retention", "question"}
_CANVASS_VALUES = {"complete", "partial", "not_reported"}


def _read_unofficial_csv(csv_path: Path) -> tuple[dict, list[dict]]:
    prov = load_provenance(csv_path)
    if not prov:
        raise ResultsLoadError(
            f"{csv_path}: no provenance sidecar; refusing to load an unattributable file"
        )
    with csv_path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ResultsLoadError(f"{csv_path}: no rows")
    return prov, rows


def _int_or_none(value: str, csv_path: Path, column: str) -> int | None:
    if value == "":
        return None
    if not (value.isascii() and value.isdigit()):
        raise ResultsLoadError(f"{csv_path}: {column} is not a count: {value!r}")
    return int(value)


def _check_unofficial_ids(rows: list[dict], prov: dict, csv_path: Path, code: str, snap: str):
    for column, want in (("election", code), ("snapshot", snap)):
        found = sorted({r[column] for r in rows})
        if found != [want]:
            raise ResultsLoadError(
                f"{csv_path}: {column} column holds {found} but the directory says {want!r}"
            )
    if prov.get("election") != code:
        raise ResultsLoadError(f"{csv_path}: the sidecar's election is {prov.get('election')!r}")


def load_results_unofficial(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> int:
    """Load every snapshot under data/results_unofficial/<CODE>/<snapshot>/: the county CSVs
    (melting the four vote types, NULL where not yet counted) and the canvass status.
    Returns the number of results_unofficial rows loaded."""
    from skipjack.pipeline.results_unofficial import CANVASSES, VOTE_STEMS, source_id

    root = data_dir / "results_unofficial"
    if not root.exists():
        return 0
    next_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM results_unofficial").fetchone()[0] + 1
    total = 0
    for snap_dir in sorted(p for p in root.glob("*/*") if p.is_dir() and p.name[0] != "."):
        code, snap = snap_dir.parent.name, snap_dir.name
        year = RESULTS_ELECTIONS[code].year if code in RESULTS_ELECTIONS else None
        if year is None:
            raise ResultsLoadError(f"{snap_dir}: unknown election code {code!r}")
        for csv_path in sorted((snap_dir / "county").glob("*.csv")):
            prov, rows = _read_unofficial_csv(csv_path)
            _check_unofficial_ids(rows, prov, csv_path, code, snap)
            number, _, slug = csv_path.stem.partition("-")
            county = COUNTY_CODES.get(number)
            if county is None or slug != county_slug(county):
                raise ResultsLoadError(f"{csv_path}: file name does not match a registry county")
            counties = sorted({r["county"] for r in rows})
            if counties != [county]:
                raise ResultsLoadError(
                    f"{csv_path}: county column holds {counties} but the file is {county!r}"
                )
            expected = source_id(code, snap, f"gen_results_{year}_by_county_{int(number)}.html")
            if prov.get("source_id") != expected:
                raise ResultsLoadError(
                    f"{csv_path}: sidecar source_id {prov.get('source_id')!r}, expected {expected!r}"
                )
            want_rows = (prov.get("checks") or {}).get("rows")
            if want_rows is not None and want_rows != len(rows):
                raise ResultsLoadError(
                    f"{csv_path}: {len(rows)} data rows but the sidecar's checks say {want_rows}"
                )
            _upsert_source(conn, prov)
            unofficial_rows, vote_rows = [], []
            for line, row in enumerate(rows, start=2):
                if row["kind"] not in _UNOFFICIAL_KINDS:
                    raise ResultsLoadError(f"{csv_path}: row {line}: kind {row['kind']!r}")
                if row["write_in"] not in ("0", "1"):
                    raise ResultsLoadError(f"{csv_path}: row {line}: write_in {row['write_in']!r}")
                votes = {s: _int_or_none(row[s], csv_path, s) for s in VOTE_STEMS}
                printed = _int_or_none(row["total"], csv_path, "total")
                if printed is None or sum(v or 0 for v in votes.values()) != printed:
                    raise ResultsLoadError(
                        f"{csv_path}: row {line} ({row['candidate'] or row['choice']}): the vote "
                        f"types do not add up to the total {row['total']!r}"
                    )
                text = [
                    _int_or_none(row[c], csv_path, c) if c in _UNOFFICIAL_INTS else row[c]
                    for c in _UNOFFICIAL_TEXT
                ]
                unofficial_rows.append(
                    (next_id, prov["source_id"], *text, int(row["write_in"]), printed)
                )
                vote_rows += [(next_id, s, votes[s]) for s in VOTE_STEMS]
                next_id += 1
            conn.executemany(
                f"""INSERT INTO results_unofficial
                    (id, source_id, {", ".join(_UNOFFICIAL_TEXT)}, write_in, total_votes)
                    VALUES ({", ".join("?" * (len(_UNOFFICIAL_TEXT) + 4))})""",
                unofficial_rows,
            )
            conn.executemany(
                "INSERT INTO results_unofficial_votes (result_id, vote_type, votes) VALUES (?, ?, ?)",
                vote_rows,
            )
            total += len(unofficial_rows)

        status_path = snap_dir / "canvass-status.csv"
        if not status_path.exists():
            raise ResultsLoadError(f"{snap_dir}: no canvass-status.csv")
        prov, rows = _read_unofficial_csv(status_path)
        _check_unofficial_ids(rows, prov, status_path, code, snap)
        if sorted(r["county"] for r in rows) != sorted(COUNTY_CODES.values()):
            raise ResultsLoadError(f"{status_path}: the rows are not the 24 counties")
        columns = ["ev", "en", "mib1", "prov", "mib2"]
        assert len(columns) == len(CANVASSES)
        for r in rows:
            bad = [r[c] for c in columns if r[c] not in _CANVASS_VALUES]
            if bad:
                raise ResultsLoadError(f"{status_path}: {r['county']}: canvass state {bad}")
        _upsert_source(conn, prov)
        conn.executemany(
            """INSERT INTO results_unofficial_status
               (source_id, election, snapshot, county, last_updated, precincts_reported,
                precincts_total, ev, en, mib1, prov, mib2)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    prov["source_id"],
                    code,
                    snap,
                    r["county"],
                    r["last_updated"],
                    int(r["precincts_reported"]),
                    int(r["precincts_total"]),
                    *(r[c] for c in columns),
                )
                for r in rows
            ],  # fmt: skip
        )
    logger.info("Loaded unofficial results: %d rows", total)
    return total


def build(db_path: Path = DB_PATH, data_dir: Path = DATA_DIR) -> Path:
    if db_path.exists():
        db_path.unlink()
        logger.info("Removed existing %s", db_path)

    conn = create_db(db_path)
    counts = {subdir: load_table(conn, subdir, data_dir) for subdir in TABLES}
    counts["voter_file"] = load_voter_file(conn, data_dir)
    counts["turnout"] = load_turnout(conn, data_dir)
    counts["results"] = load_results(conn, data_dir)
    counts["results_precinct"] = load_results_precinct(conn, data_dir)
    counts["results_questions"] = load_results_questions(conn, data_dir)
    counts["results_unofficial"] = load_results_unofficial(conn, data_dir)
    counts["officials"] = load_officials(conn, data_dir)
    counts["reports"] = load_reports(conn, data_dir)
    conn.commit()
    conn.close()

    logger.info("Built %s: %s", db_path, counts)
    return db_path
