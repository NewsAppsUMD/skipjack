"""The numbers in the board's Recent Reports: the 2026 precinct reference and the wait-time tables.

precincts(): the State Precinct Reference workbook for the 2026 gubernatorial primary (one row
per precinct piece and party, 7,421 rows) becomes data/reports/precincts_gp26.csv, one row per
precinct with its polling place, districts and voters by party, and polling_places_gp26.csv, one
row per polling place. Both are checked against the board's three Pre-003 PDFs, which count
precincts and polling places by county, congressional district and legislative district.

wait_times(): the Schaefer Center's estimated waits by county for the 2012 and 2014 generals
(Table 7 of the 2014 study) and its observed waits in four jurisdictions in the 2016 primary
(Tables 12 and 13 of the 2016 study) become data/reports/wait_times.csv, checked against the
printed Maryland row.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from skipjack.pipeline.fetch import MANIFEST_PATH
from skipjack.pipeline.provenance import ProvenanceSidecar, find_source, sidecar_path
from skipjack.pipeline.reports import REPORTS_DIR, Report, REPORTS
from skipjack.pipeline.results import COUNTY_CODES

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = PROJECT_ROOT / "data" / "reports"
PARSER_VERSION = "skipjack reports 1"


class ReportParseError(ValueError):
    """A report's numbers did not read as expected or did not add up to its printed totals."""


def _report(slug: str) -> Report:
    return next(r for r in REPORTS if r.slug == slug)


# --- the 2026 precinct reference -------------------------------------------------------------

REFERENCE = "precinct-reference"
COUNT_PDFS = {
    "county": "precincts-by-county",
    "congressional": "precincts-by-congressional-district",
    "legislative": "precincts-by-legislative-district",
}
PARTIES = ("DEM", "REP", "NON")

# Where the workbook (written 2026-05-06) and the Pre-003 PDFs (dated 2026-05-01) disagree.
# Prince George's 009-015 is counted by the PDFs and has certified 2026 results, but the
# workbook has no row for it. Polling places differ in three counties, by a different number
# under every reading of a polling place tried (id, name, address, name and address); the
# workbook's own count, by name and address, is the one published, and these are noted on the
# page. Any other difference raises.
MISSING_PRECINCTS = {("Prince George's", "009-015")}
PLACE_DIFFERENCES = {  # county: (workbook, PDF)
    "Baltimore County": (212, 191),
    "Frederick": (56, 57),
    "Prince George's": (236, 231),
}
# Nine precincts the workbook puts in a different legislative district from both the
# Legislative District PDF and the board's certified 2026 precinct results; the published
# district is theirs. (county, precinct): (workbook, PDF and results)
LEGISLATIVE_CORRECTIONS = {
    ("Anne Arundel", "004-018"): ("33", "21"),
    ("Dorchester", "007-005"): ("37B", "37A"),
    ("Washington", "013-001"): ("02A", "01C"),
    ("Washington", "024-001"): ("02A", "01C"),
    ("Washington", "026-001"): ("02A", "01C"),
    ("Worcester", "002-002"): ("38C", "38A"),
    ("Worcester", "002-003"): ("38C", "38A"),
    ("Worcester", "003-003"): ("38C", "38A"),
    ("Worcester", "004-002"): ("38C", "38A"),
}

PRECINCT_COLUMNS = [
    "county", "precinct", "pieces", "place_id", "legislative", "congressional",
    "councilmanic", "dem", "rep", "non", "voters",
]  # fmt: skip
PLACE_COLUMNS = [
    "county", "place_id", "name", "address", "city", "zip", "building_type",
    "college_nearby", "college_name", "precincts", "voters",
]  # fmt: skip


def precinct_code(value: object) -> str:
    """The board's ED_PRECINCT as the results files write it: 4000.2 and '04000.2.1' are
    pieces of precinct 004-000 (election district 4, precinct 0)."""
    text = value if isinstance(value, str) else f"{value:.1f}"
    number = int(text.split(".")[0])
    return f"{number // 1000:03d}-{number % 1000:03d}"


def _code(value: object, width: int = 2) -> str:
    """A district code as text: 6.0 gives '06', '01C' stays, blank gives ''."""
    if value in (None, ""):
        return ""
    if isinstance(value, float):
        return f"{int(value):0{width}d}"
    return str(value).strip()


def _normalized(text: object) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text).upper())


def read_reference(path: Path) -> tuple[list[dict], list[dict]]:
    """The workbook's precincts and polling places, as the two CSVs write them."""
    from python_calamine import CalamineWorkbook

    sheet = CalamineWorkbook.from_path(str(path)).get_sheet_by_index(0).to_python()
    header, rows = sheet[0], sheet[1:]
    expected = {"JURISDICTION", "ED_PRECINCT", "POLL_PLACE_ID", "POLL_NAME", "POLL_ADDRESS1",
                "PARTY_CODE", "VOTER_COUNT", "LEGISLATIVE_SUB_DISTRICT_CODE",
                "CONGRESSIONAL_DISTRICT_CODE", "BUILDING_TYPE", "COLLEGE_NEARBY"}  # fmt: skip
    if missing := expected - set(header):
        raise ReportParseError(f"{path.name}: no column {sorted(missing)}")
    ix = {name: i for i, name in enumerate(header)}

    precincts: dict[tuple[str, str], dict] = {}
    places: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        value = {name: row[i] for name, i in ix.items()}
        county = COUNTY_CODES[f"{int(value['JURISDICTION']):02d}"]
        if value["PARTY_CODE"] not in PARTIES:
            raise ReportParseError(f"{path.name}: party {value['PARTY_CODE']!r}")
        key = (county, precinct_code(value["ED_PRECINCT"]))
        place_key = (county, _normalized(value["POLL_NAME"]), _normalized(value["POLL_ADDRESS1"]))
        place = places.setdefault(
            place_key,
            {
                "county": county,
                "place_id": str(int(value["POLL_PLACE_ID"])),
                "name": " ".join(str(value["POLL_NAME"]).split()),
                "address": " ".join(str(value["POLL_ADDRESS1"]).split()),
                "city": " ".join(str(value["CITY"]).split()),
                "zip": _code(value["ZIP"], 5),
                "building_type": str(value["BUILDING_TYPE"] or "").strip(),
                "college_nearby": int(value["COLLEGE_NEARBY"] or 0),
                "college_name": str(value["COLLEGE_NAME"] or "").strip(),
                "precincts": set(),
                "voters": 0,
            },
        )
        precinct = precincts.setdefault(
            key,
            {
                "county": county,
                "precinct": key[1],
                "pieces": set(),
                "place_id": place["place_id"],
                "place_key": place_key,
                "legislative": set(),
                "congressional": set(),
                "councilmanic": set(),
                **{party.lower(): 0 for party in PARTIES},
            },
        )
        if precinct["place_key"] != place_key:
            raise ReportParseError(f"{path.name}: {county} {key[1]} has two polling places")
        precinct["pieces"].add(str(value["ED_PRECINCT"]))
        precinct["legislative"].add(_code(value["LEGISLATIVE_SUB_DISTRICT_CODE"]))
        precinct["congressional"].add(_code(value["CONGRESSIONAL_DISTRICT_CODE"]))
        precinct["councilmanic"].add(_code(value["COUNCILMANIC_DISTRICT_CODE"]))
        voters = int(value["VOTER_COUNT"] or 0)
        precinct[value["PARTY_CODE"].lower()] += voters
        place["precincts"].add(key[1])
        place["voters"] += voters

    precinct_rows = []
    for key, precinct in precincts.items():
        legislative = " ".join(sorted(precinct["legislative"] - {""}))
        if key in LEGISLATIVE_CORRECTIONS:
            printed, corrected = LEGISLATIVE_CORRECTIONS[key]
            if legislative != printed:
                raise ReportParseError(f"{key}: workbook now says {legislative}, not {printed}")
            legislative = corrected
        precinct_rows.append(
            {
                **{k: v for k, v in precinct.items() if k != "place_key"},
                "pieces": len(precinct["pieces"]),
                "legislative": legislative,
                "congressional": " ".join(sorted(precinct["congressional"] - {""})),
                "councilmanic": " ".join(sorted(precinct["councilmanic"] - {""})),
                "voters": sum(precinct[p.lower()] for p in PARTIES),
            }
        )
    place_rows = [{**p, "precincts": len(p["precincts"])} for p in places.values()]
    precinct_rows.sort(key=lambda r: (r["county"], r["precinct"]))
    place_rows.sort(key=lambda r: (r["county"], r["name"], r["address"]))
    return precinct_rows, place_rows


COUNT_LINE = re.compile(
    r"^(?P<county>[A-Z][A-Za-z.' ]+?(?: County| City)) (?P<precincts>\d+) (?P<ghosts>\d+) "
    r"(?P<total>\d+) (?P<places>\d+)$"
)
DISTRICT_LINE = re.compile(r"^(?:Congressional District|Legislative (?:Sub )?District) (\w+)$")
GRAND_LINE = re.compile(r"^Grand Total (\d+) (\d+) (\d+) (\d+)$")


def _county_name(printed: str) -> str:
    name = printed.removesuffix(" County") if printed != "Baltimore County" else printed
    return {"Saint Mary's": "St. Mary's"}.get(name, name)


@dataclass
class Count:
    precincts: int
    ghosts: int
    total: int
    places: int


def read_counts(text: str, by_district: bool) -> dict[tuple[str, str], Count]:
    """A Pre-003 PDF's rows, keyed (district, county); district is '' in the county report."""
    counts: dict[tuple[str, str], Count] = {}
    district = ""
    grand = None
    for line in (line.strip() for line in text.splitlines()):
        if m := DISTRICT_LINE.match(line):
            district = m[1]
        elif m := COUNT_LINE.match(line):
            if by_district and not district:
                raise ReportParseError(f"county row before any district: {line!r}")
            key = (district, _county_name(m["county"]))
            if key in counts:
                raise ReportParseError(f"two rows for {key}")
            counts[key] = Count(*(int(m[k]) for k in ("precincts", "ghosts", "total", "places")))
        elif m := GRAND_LINE.match(line):
            grand = Count(*(int(g) for g in m.groups()))
    if not counts:
        raise ReportParseError("no rows")
    if not by_district:
        if grand is None:
            raise ReportParseError("no Grand Total row")
        for attr in ("precincts", "ghosts", "total", "places"):
            if sum(getattr(c, attr) for c in counts.values()) != getattr(grand, attr):
                raise ReportParseError(f"county rows do not sum to the Grand Total's {attr}")
        if len(counts) != 24:
            raise ReportParseError(f"{len(counts)} counties, not 24")
    return counts


def _pdf_text(path: Path) -> str:
    from natural_pdf import PDF

    return "\n".join(page.extract_text() or "" for page in PDF(str(path)).pages)


def check_reference(
    precinct_rows: list[dict], place_rows: list[dict], counts: dict[str, dict]
) -> dict:
    """Raise unless the workbook agrees with the three PDFs, apart from the registered
    differences. counts is read_counts() of each PDF, by COUNT_PDFS key."""
    by_county = defaultdict(set)
    for row in precinct_rows:
        by_county[row["county"]].add(row["precinct"])
    places = defaultdict(int)
    for row in place_rows:
        places[row["county"]] += 1

    county_counts = {county: c for (_, county), c in counts["county"].items()}
    if set(county_counts) != set(by_county):
        raise ReportParseError(f"counties differ: {set(county_counts) ^ set(by_county)}")
    missing = defaultdict(int)
    for county, _ in MISSING_PRECINCTS:
        missing[county] += 1
    for county, c in county_counts.items():
        if len(by_county[county]) + missing[county] != c.total:
            raise ReportParseError(
                f"{county}: {len(by_county[county])} precincts in the workbook, "
                f"{c.total} in the PDF"
            )
        expected = PLACE_DIFFERENCES.get(county, (c.places, c.places))
        if (places[county], c.places) != expected:
            raise ReportParseError(
                f"{county}: {places[county]} polling places in the workbook, {c.places} in the PDF"
            )

    district_checks = {}
    for kind, column in (("congressional", "congressional"), ("legislative", "legislative")):
        found = defaultdict(set)
        for row in precinct_rows:
            for district in row[column].split():
                found[(district, row["county"])].add(row["precinct"])
        printed = counts[kind]
        # a missing precinct's district is not in the workbook, so each may leave one district
        # of its county one precinct short; any other difference raises
        short = [
            (key, len(found.get(key, ())), c.total)
            for key, c in printed.items()
            if len(found.get(key, ())) != c.total
        ]
        allowed = defaultdict(int, missing)
        for (_, county), have, total in short:
            allowed[county] -= total - have
        if any(v < 0 for v in allowed.values()) or any(have > total for _, have, total in short):
            raise ReportParseError(f"{kind}: precinct counts differ from the PDF: {short}")
        if extra := set(found) - set(printed):
            raise ReportParseError(f"{kind}: districts the PDF does not list: {sorted(extra)}")
        district_checks[kind] = len(printed)

    return {
        "counties": len(county_counts),
        "precincts": len(precinct_rows),
        "precincts_pdf": sum(c.total for c in county_counts.values()),
        "polling_places": len(place_rows),
        "polling_places_pdf": sum(c.places for c in county_counts.values()),
        "missing_precincts": sorted("/".join(k) for k in MISSING_PRECINCTS),
        "place_differences": {k: list(v) for k, v in PLACE_DIFFERENCES.items()},
        "legislative_corrections": len(LEGISLATIVE_CORRECTIONS),
        "districts_checked": district_checks,
    }


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _sidecar(report: Report, path: Path, method: str, checks: dict, notes: str = "") -> None:
    source = find_source(MANIFEST_PATH, report.source_id)
    if source is None:
        raise ReportParseError(f"{report.file} is not in the manifest: run skipjack reports-fetch")
    ProvenanceSidecar.from_source(
        source,
        parser_version=PARSER_VERSION,
        extraction_method=method,
        checks=checks,
        notes=notes,
    ).write(path)


def precincts(out_dir: Path = DATA_DIR, archive_dir: Path = REPORTS_DIR) -> dict:
    """Write precincts_gp26.csv and polling_places_gp26.csv, checked against the PDFs."""
    reference = _report(REFERENCE)
    precinct_rows, place_rows = read_reference(archive_dir / reference.file)
    counts = {
        kind: read_counts(_pdf_text(archive_dir / _report(slug).file), kind != "county")
        for kind, slug in COUNT_PDFS.items()
    }
    checks = check_reference(precinct_rows, place_rows, counts)
    for name, columns, rows in (
        ("precincts_gp26.csv", PRECINCT_COLUMNS, precinct_rows),
        ("polling_places_gp26.csv", PLACE_COLUMNS, place_rows),
    ):
        _write_csv(out_dir / name, columns, rows)
        _sidecar(
            reference,
            out_dir / name,
            "python-calamine; checked against the Pre-003 PDFs read with natural-pdf",
            checks,
        )
    return checks


# --- wait times -------------------------------------------------------------------------------

WAIT_COLUMNS = [
    "study", "election", "county", "period", "basis", "voted", "waited_over_30",
    "share_over_30", "median_minutes", "mode_minutes", "range_minutes",
]  # fmt: skip

WAIT_2014 = "wait-times-2014-general"
WAIT_2016 = "wait-times-2016-primary"
# Table 7's four column groups, in print order: (election, period)
TABLE_7_GROUPS = (
    ("GG12", "early"),
    ("GG12", "election_day"),
    ("GG14", "early"),
    ("GG14", "election_day"),
)
TABLE_7_ROW = re.compile(r"^(?P<county>[A-Z][A-Za-z.' ]+?) (?P<rest>[\d,]+ .*%)$")
OBSERVED_ROW = re.compile(
    r"^(?P<county>[A-Z][A-Za-z.' ]+?)(?: County)? (?P<median>\d+\.\d) (?P<mode>\d+\.\d) "
    r"(?P<range>\d+\.\d)$"
)


def _page_text(path: Path, marker: str) -> str:
    """The text of the one page of a PDF that prints marker."""
    from natural_pdf import PDF

    pages = [t for p in PDF(str(path)).pages if marker in (t := p.extract_text() or "")]
    if len(pages) != 1:
        raise ReportParseError(f"{path.name}: {len(pages)} pages print {marker!r}")
    return pages[0]


def _table_7_cells(rest: str) -> list[tuple[int, int, float]]:
    """A Table 7 row's four (voted, waited over 30 minutes, printed share) groups. The study
    leaves the waited cell blank where nobody was estimated to wait that long."""
    tokens = rest.split()
    groups = []
    while tokens:
        voted = int(tokens.pop(0).replace(",", ""))
        waited = 0 if tokens[0].endswith("%") else int(tokens.pop(0).replace(",", ""))
        share = tokens.pop(0)
        if not share.endswith("%"):
            raise ReportParseError(f"Table 7: no share where one should be: {rest!r}")
        groups.append((voted, waited, float(share.rstrip("%"))))
    if len(groups) != len(TABLE_7_GROUPS):
        raise ReportParseError(f"Table 7: {len(groups)} column groups in {rest!r}")
    return groups


def read_table_7(text: str) -> tuple[list[dict], dict]:
    """Table 7 of the 2014 study as wait_times.csv rows, checked against its Maryland row."""
    start = text.index("Table 7: Estimated")
    rows, state = [], None
    for line in text[start:].splitlines():
        if not (m := TABLE_7_ROW.match(line.strip())):
            continue
        cells = _table_7_cells(m["rest"])
        if m["county"] == "Maryland":
            state = cells
            break
        county = _county_name(m["county"])
        for (election, period), (voted, waited, share) in zip(TABLE_7_GROUPS, cells):
            if abs(round(100 * waited / voted, 1) - share) > 0.05:
                raise ReportParseError(f"Table 7: {county} {election} {period} share {share}%")
            rows.append(
                {
                    "study": WAIT_2014,
                    "election": election,
                    "county": county,
                    "period": period,
                    "basis": "estimated",
                    "voted": voted,
                    "waited_over_30": waited,
                    "share_over_30": share,
                }
            )
    if state is None:
        raise ReportParseError("Table 7: no Maryland row")
    counties = {r["county"] for r in rows}
    if len(counties) != 24:
        raise ReportParseError(f"Table 7: {len(counties)} counties")
    for (election, period), (voted, waited, _) in zip(TABLE_7_GROUPS, state):
        group = [r for r in rows if (r["election"], r["period"]) == (election, period)]
        if (
            sum(r["voted"] for r in group) != voted
            or sum(r["waited_over_30"] for r in group) != waited
        ):
            raise ReportParseError(f"Table 7: {election} {period} counties do not sum to Maryland")
    totals = {f"{e} {p}": {"voted": v, "waited_over_30": w, "share_over_30": s}
              for (e, p), (v, w, s) in zip(TABLE_7_GROUPS, state)}  # fmt: skip
    return rows, totals


def read_observed(text: str) -> list[dict]:
    """Tables 12 and 13 of the 2016 study: median, mode and range of the observed time to vote."""
    rows = []
    for table, period in (("Table 12:", "early"), ("Table 13:", "election_day")):
        start = text.index(table)
        end = text.find("Table", start + len(table))
        for line in text[start : end if end > 0 else None].splitlines():
            if m := OBSERVED_ROW.match(line.strip()):
                rows.append(
                    {
                        "study": WAIT_2016,
                        "election": "PG16",
                        "county": _county_name(m["county"] + " County")
                        if m["county"] != "Baltimore City"
                        else "Baltimore City",
                        "period": period,
                        "basis": "observed",
                        "median_minutes": float(m["median"]),
                        "mode_minutes": float(m["mode"]),
                        "range_minutes": float(m["range"]),
                    }
                )
    periods = [r["period"] for r in rows]
    if periods.count("early") != 3 or periods.count("election_day") != 4:
        raise ReportParseError(f"Tables 12 and 13: {periods.count('early')} early and "
                               f"{periods.count('election_day')} Election Day rows, not 3 and 4")  # fmt: skip
    return rows


def wait_times(out_dir: Path = DATA_DIR, archive_dir: Path = REPORTS_DIR) -> dict:
    """Write wait_times.csv from the 2014 and 2016 studies."""
    estimated, totals = read_table_7(
        _page_text(archive_dir / _report(WAIT_2014).file, "Table 7: Estimated")
    )
    observed = read_observed(
        _page_text(archive_dir / _report(WAIT_2016).file, "Table 12: Wait Time")
    )
    path = out_dir / "wait_times.csv"
    _write_csv(path, WAIT_COLUMNS, estimated + observed)
    checks = {"table_7_rows": len(estimated), "table_7_maryland": totals,
              "observed_rows": len(observed)}  # fmt: skip
    _sidecar(
        _report(WAIT_2014),
        path,
        "natural-pdf text of Table 7 (2014 study, page 19) and Tables 12 and 13 "
        "(2016 study, page 30)",
        checks,
        notes=(
            "Table 7's figures for 2012 and 2014 are the Schaefer Center's model estimates, not "
            "measurements. The 2016 rows are observed times from joining the line to casting "
            "the ballot, in four jurisdictions only, from "
            f"{_report(WAIT_2016).url}"
        ),
    )
    return checks


# --- the database -----------------------------------------------------------------------------

TABLE_FILES = {
    "report_precincts": ("precincts_gp26.csv", PRECINCT_COLUMNS),
    "report_polling_places": ("polling_places_gp26.csv", PLACE_COLUMNS),
    "report_wait_times": ("wait_times.csv", WAIT_COLUMNS),
}
INTEGER_COLUMNS = {"pieces", "dem", "rep", "non", "voters", "college_nearby", "precincts",
                   "voted", "waited_over_30"}  # fmt: skip
REAL_COLUMNS = {"share_over_30", "median_minutes", "mode_minutes", "range_minutes"}


def _typed(column: str, value: str) -> object:
    if value == "":
        return None if column in INTEGER_COLUMNS | REAL_COLUMNS else ""
    if column in INTEGER_COLUMNS:
        return int(value)
    if column in REAL_COLUMNS:
        return float(value)
    return value


def load_reports(conn, data_dir: Path) -> int:
    """Load the registry and, where their files are there, the three report tables."""
    import json

    conn.executemany(
        "INSERT INTO reports (slug, position, report_group, title, url, source_id, kind, date,"
        " author, pages, summary, required_by, data) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                r.slug,
                i,
                r.group,
                r.title,
                r.url,
                r.source_id,
                r.kind,
                r.date,
                r.author,
                r.pages or None,
                r.summary,
                r.required_by,
                r.data,
            )  # fmt: skip
            for i, r in enumerate(REPORTS)
        ],
    )
    total = 0
    for table, (name, columns) in TABLE_FILES.items():
        path = data_dir / "reports" / name
        if not path.exists():
            continue
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != columns:
                raise ReportParseError(f"{path}: unexpected columns {reader.fieldnames}")
            rows = list(reader)
        sidecar = json.loads(sidecar_path(path).read_text())
        conn.execute(
            "INSERT OR REPLACE INTO sources (source_id, source_url, source_name,"
            " document_title, fetch_date, sha256, extraction_method, checks_json, notes)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (sidecar["source_id"], sidecar["source_url"], sidecar["source_name"],
             sidecar["document_title"], sidecar["fetch_date"], sidecar["sha256_original"],
             sidecar["extraction_method"], json.dumps(sidecar["checks"]), sidecar["notes"]),
        )  # fmt: skip
        conn.executemany(
            f"INSERT INTO {table} (source_id, {', '.join(columns)})"
            f" VALUES ({', '.join('?' for _ in range(len(columns) + 1))})",
            [(sidecar["source_id"], *(_typed(c, r[c]) for c in columns)) for r in rows],
        )
        total += len(rows)
    return total
