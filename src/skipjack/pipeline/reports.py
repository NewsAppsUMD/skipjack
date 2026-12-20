"""The board's Recent Reports page: what it lists, archived copies, and the numbers in two of them.

https://elections.maryland.gov/press_room/reports.html lists eleven links under seven headings.
REPORTS records each one by hand, with a summary written from the document. fetch() archives the
ten distinct files (one study is linked twice) under archives/sbe/reports/. The 2026 precinct
reference and two Schaefer Center wait-time tables are parsed into data/reports/ by
skipjack.pipeline.reports_data.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin

import httpx

from skipjack.pipeline.fetch import (
    ARCHIVES_DIR,
    MANIFEST_PATH,
    SBE_BASE,
    SOURCE_NAME,
    fetch_file,
    resolve_archived,
)
from skipjack.pipeline.provenance import SourceRecord, append_to_manifest, find_source

logger = logging.getLogger(__name__)

PAGE_URL = f"{SBE_BASE}/press_room/reports.html"
REPORTS_DIR = ARCHIVES_DIR / "sbe" / "reports"


@dataclass(frozen=True)
class Report:
    """One link on the board's Recent Reports page.

    group is the board's heading, verbatim. title is the link text without its "(PDF)" suffix
    and "Report: " prefix. date is ISO, as precise as the document gives it ("2016-08"), or ""
    where neither the page nor the document dates it. required_by is a whole
    phrase ("Required by ...", "Requested by ..."). file is the archived copy's name.
    data is the Skipjack page built from the report's numbers ("precincts", "wait-times").
    """

    slug: str
    group: str
    title: str
    path: str
    file: str
    date: str
    author: str
    pages: int
    summary: str
    required_by: str = ""
    data: str = ""

    @property
    def url(self) -> str:
        return f"{SBE_BASE}/{self.path}"

    @property
    def source_id(self) -> str:
        return f"sbe-report-{Path(self.file).stem}"

    @property
    def local_path(self) -> Path:
        return REPORTS_DIR / self.file

    @property
    def kind(self) -> str:
        return Path(self.file).suffix.lstrip(".").upper()


PRECINCTS = "2026 Gubernatorial Primary Election Polling Place and Precinct Reports"
PILOT = "Post-Election Ballot Tabulation Audit - 2016 Primary Election Pilot Program Report"
AUDIT = "Post-Election Ballot Tabulation Audit - 2016 Joint Chairman's Report"
EARLY = "Extending Early Voting through the Sunday before Election Day"
WAIT = "Wait Times"
USABILITY = "Accessibility and Usability Evaluation of the Online Ballot Delivery System"
SECURITY = "Security Analysis of Online Voter Services"
GROUPS = (PRECINCTS, PILOT, AUDIT, EARLY, WAIT, USABILITY, SECURITY)
CHAPTERS_2013 = "Required by Chapters 157 and 158 of 2013"

SCHAEFER = "Schaefer Center for Public Policy, University of Baltimore"
SBE = "Maryland State Board of Elections"

REPORTS: tuple[Report, ...] = (
    Report(
        slug="precincts-by-county",
        group=PRECINCTS,
        title="Number of Precincts by County",
        path="elections/2026/Number_of_Precincts_and_Polling_Places.pdf",
        file="Number_of_Precincts_and_Polling_Places.pdf",
        date="2026-05-01",
        author=SBE,
        pages=1,
        summary=(
            "The board's count of precincts and polling places in each county for the 2026 "
            'primary: 2,013 precincts, 34 of them "ghost" precincts left out of its totals, and 1,437 '
            "polling places. Prince George's had the most precincts, 355, and Somerset the "
            "fewest polling places, 7."
        ),
        data="precincts",
    ),
    Report(
        slug="precincts-by-congressional-district",
        group=PRECINCTS,
        title="Number of Precincts by Congressional District",
        path="elections/2026/Number_of_Precincts_by_Congressional_District.pdf",
        file="Number_of_Precincts_by_Congressional_District.pdf",
        date="2026-05-01",
        author=SBE,
        pages=2,
        summary=(
            "The same counts by congressional district, with each district's precincts and "
            "polling places broken out by county."
        ),
        data="precincts",
    ),
    Report(
        slug="precincts-by-legislative-district",
        group=PRECINCTS,
        title="Number of Precincts by Legislative District",
        path="elections/2026/Number_of_Precincts_by_Legislative_District.pdf",
        file="Number_of_Precincts_by_Legislative_District.pdf",
        date="2026-05-01",
        author=SBE,
        pages=13,
        summary=("The same counts by legislative district and subdistrict, broken out by county."),
        data="precincts",
    ),
    Report(
        slug="precinct-reference",
        group=PRECINCTS,
        title="State Precinct Reference with Polling Places and Districts",
        path="elections/2026/GP26_State_Precinct_Reference.xlsx",
        file="GP26_State_Precinct_Reference.xlsx",
        date="2026-05-06",
        author=SBE,
        pages=0,
        summary=(
            "A spreadsheet of every precinct for the 2026 primary with its polling place, "
            "address, building type and districts, and the number of voters in each precinct "
            "by party. It lists 1,978 precincts and 1,462 polling places. Skipjack checked it "
            "against the three PDFs: it lacks one Prince George's precinct, puts nine "
            "precincts in a different legislative district from the PDF and the certified "
            "results, and counts a different number of polling places in three counties."
        ),
        data="precincts",
    ),
    Report(
        slug="tabulation-audit-pilot",
        group=PILOT,
        title="Post-Election Tabulation Audit Pilot Program Report",
        path="press_room/documents/Post%20Election%20Tabulation%20Audit%20Pilot%20Program%20Report.pdf",
        file="Post_Election_Tabulation_Audit_Pilot_Program_Report.pdf",
        date="2016-10",
        author="Maryland State Board of Elections",
        pages=51,
        summary=(
            "After the April 2016 primary, the board's staff tried three ways of auditing the "
            "vote count in Carroll and Montgomery counties: a software recount of every "
            "ballot image, a hand review of a statistical sample of images, and a hand review "
            "of every ballot from randomly chosen precincts. All three confirmed the voting "
            "system's results. The software cost $75,000 for the two counties, and the staff "
            "recommended using it statewide after the 2016 general election."
        ),
    ),
    Report(
        slug="tabulation-audit",
        group=AUDIT,
        title="Post-Election Tabulation Audit: Joint Chairmen's Report",
        path="press_room/documents/PostElectionTabulationAuditLegislativeReport.pdf",
        file="PostElectionTabulationAuditLegislativeReport.pdf",
        date="2016-12-22",
        author="Linda H. Lamone, State Administrator, Maryland State Board of Elections",
        pages=32,
        summary=(
            "A letter to the General Assembly's budget and elections committees on the audit "
            "after the 2016 general election. Clear Ballot's software recounted images of "
            "4,632,199 ballot pages from all 24 jurisdictions, confirmed the winner of every "
            "contest, and accounted for every discrepancy; the largest was 1,960 pages whose "
            "images never left one Baltimore County precinct. The audit cost $275,000, about "
            "6 cents a ballot image. The board had not decided how it would audit later "
            "elections. The scanned letter carries public comments urging hand counts and "
            "risk-limiting audits."
        ),
        required_by="Required by the 2016 Joint Chairmen's Report",
    ),
    Report(
        slug="early-voting",
        group=EARLY,
        title=(
            "Voting and the Administration of Elections in Maryland - "
            "Part One: Early Voting in Maryland and Other States"
        ),
        path="press_room/documents/Schaefer%20Center%20Final%20Report.pdf",
        file="Schaefer_Center_Final_Report.pdf",
        date="2014-01-15",
        author=SCHAEFER,
        pages=118,
        summary=(
            "Part One of a study for the board looked at early voting in Maryland and other "
            "states and interviewed the election officials of all 24 jurisdictions. No state "
            "offered early voting through the Sunday before the 2012 general election, and "
            "Maryland's local directors were almost unanimous against adding it, chiefly "
            "because poll books could not be readied for Election Day. They put the cost at "
            "more than $1,000 to $25,000 a site a day. The study suggested waiting until "
            "after the 2016 election."
        ),
        required_by=CHAPTERS_2013,
    ),
    Report(
        slug="wait-times-2016-primary",
        group=WAIT,
        title="Wait Time Observations from the 2016 Primary Election",
        path="press_room/documents/2016%20Primary_%20Schaefer%20Center%20Wait%20Time%20Study_FINAL.pdf",
        file="2016_Primary_Schaefer_Center_Wait_Time_Study_FINAL.pdf",
        date="2016-08-31",
        author=SCHAEFER,
        pages=47,
        required_by="Requested by the Baltimore City Board of Elections",
        summary=(
            "Nineteen observers timed 2,216 voters at 37 polling places in Anne Arundel, "
            "Baltimore City, Baltimore County and Prince George's during the 2016 primary, "
            "the first election on paper ballots. The average voter took 8 minutes 29 seconds "
            "from joining the line to casting a ballot, and marking the paper ballot took 3.3 "
            "minutes, against 4.76 minutes on the touchscreens in 2014. Only a handful of "
            "voters took 30 minutes or more. The places were chosen because they had had long "
            "lines before, not at random."
        ),
        data="wait-times",
    ),
    Report(
        slug="administration-of-elections",
        group=WAIT,
        title="Voting and the Administration of Elections in Maryland - Parts Two, Three, and Four",
        path="press_room/documents/Schaefer%20Center%20Final%20Report.pdf",
        file="Schaefer_Center_Final_Report.pdf",
        date="2014-01-15",
        author=SCHAEFER,
        pages=118,
        summary=(
            "Parts Two to Four studied waits in the 2010 and 2012 elections, using poll book "
            "and voting machine records, a telephone survey of 1,158 voters, national surveys "
            "and a simulation of polling places. In the 2012 national surveys, 36.2% of "
            "Maryland voters reported waiting more than half an hour, against 11.6% "
            "nationwide. Long waits fell mostly on early voters and the five largest "
            "jurisdictions, and the study blamed long ballots, too few voting machines and "
            "unsuitable buildings. It proposed an Election Infrastructure Fund of up to $50 "
            "million."
        ),
        required_by=CHAPTERS_2013,
    ),
    Report(
        slug="wait-times-2014-general",
        group=WAIT,
        title="Wait Time Observations from the 2014 Maryland General Election",
        path="press_room/documents/Wait%20Time%20Obersvations%20from%202014.pdf",
        file="Wait_Time_Observations_from_2014.pdf",
        date="2015-01-15",
        author=SCHAEFER,
        pages=45,
        summary=(
            "Twenty-one observers timed voters at 15 early voting centers and 28 Election Day "
            "polling places in the five largest jurisdictions, chosen because they were "
            "expected to have problems. With low turnout, few voters waited long: the study's "
            "model estimated that 0.2% of early voters and 0.1% of Election Day voters waited "
            "more than 30 minutes, against 48.6% and 10.0% in 2012. Each 100 more words on "
            "the ballot added 16 to 26 seconds at the machine."
        ),
        required_by="Required by budget language in the 2014 Joint Chairmen's Report",
        data="wait-times",
    ),
    Report(
        slug="online-ballot-usability",
        group=USABILITY,
        title="Maryland Online Ballot Marking Tool - Usability Testing Report",
        path="press_room/documents/OnlineBallot_UsabilityTestResults.pdf",
        file="OnlineBallot_UsabilityTestResults.pdf",
        date="2014-01-13",
        author="Kathryn Summers, Caitlin Rinn, Emily Rhodes, Noël Alton and Jaime Lee, University of Baltimore User Research Lab",
        pages=44,
        summary=(
            "Researchers had voters with disabilities, low literacy or advanced age fill out "
            "a 2012 general election ballot with the online ballot marking tool: 17 in a lab "
            "with eye tracking, then 17 on their own computers at home. Problems with logging "
            "in, write-ins and finding the review screen were fixed along the way. Printing "
            "stayed the weakest step, and its instructions could not be read by screen "
            "readers. The researchers recommended more phone help with printing."
        ),
        required_by=CHAPTERS_2013,
    ),
    Report(
        slug="online-voter-services-security",
        group=SECURITY,
        title="Online Voter Services - Vulnerability Assessment and Penetration Testing",
        path="press_room/documents/Voter%20Services%20Security%20Assessment%20Executive%20Report%20_Final.pdf",
        file="Voter_Services_Security_Assessment_Executive_Report_Final.pdf",
        date="2013-12-30",
        author="Unatek, Inc.",
        pages=8,
        summary=(
            "Unatek tested the security of the board's online voter services and the servers "
            "behind them from October 14 to December 30, 2013, simulating an outside "
            "attacker, including a denial-of-service test. This executive report says it "
            "found no vulnerability that could be exploited and concluded that a remote "
            "attacker could not get in. It gives no counts of findings and no specific "
            "recommendations."
        ),
        required_by=CHAPTERS_2013,
    ),
)


def distinct_files() -> list[Report]:
    """One report per archived file: the 2014 Schaefer Center report is linked twice."""
    seen: dict[str, Report] = {}
    for report in REPORTS:
        seen.setdefault(report.file, report)
    return list(seen.values())


def fetch(force: bool = False) -> list[SourceRecord]:
    """Archive every file the page links to, recording each in the manifest once."""
    records = []
    for report in distinct_files():
        existing = find_source(MANIFEST_PATH, report.source_id)
        if existing and resolve_archived(existing).exists() and not force:
            records.append(existing)
            continue
        if not fetch_file(report.url, report.local_path, timeout=120.0):
            raise RuntimeError(f"could not fetch {report.url}")
        record = SourceRecord.create(
            source_id=report.source_id,
            source_url=report.url,
            source_name=SOURCE_NAME,
            local_path=report.local_path,
            document_title=report.title,
        )
        append_to_manifest(MANIFEST_PATH, record)
        records.append(record)
    return records


DOCUMENT_LINK = re.compile(r'href="([^"]+\.(?:pdf|xlsx|xls|docx|csv))"', re.IGNORECASE)


def _normal(url: str) -> str:
    return unquote(url).replace("results.elections.maryland.gov", "elections.maryland.gov")


def page_links(html: str) -> list[str]:
    """Every document the page links to, as absolute URLs, in page order."""
    found = dict.fromkeys(urljoin(PAGE_URL, m) for m in DOCUMENT_LINK.findall(html))
    return list(found)


def check(html: str | None = None) -> dict[str, list[str]]:
    """The board's page against the registry: documents it links that REPORTS lacks ("new"),
    and registry entries the page no longer links ("gone")."""
    if html is None:
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            response = client.get(PAGE_URL)
            response.raise_for_status()
            html = response.text
    linked = {_normal(u): u for u in page_links(html)}
    known = {_normal(r.url) for r in REPORTS}
    return {
        "new": [u for k, u in linked.items() if k not in known],
        "gone": sorted({r.url for r in REPORTS if _normal(r.url) not in linked}),
    }
