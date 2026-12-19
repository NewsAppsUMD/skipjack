"""The press-room turnout stat files: fetch, parse and reconcile one election at a time.

Each snapshot is identified by the "As of: <date>" the SBE prints in the document itself.
"""

from __future__ import annotations

import logging

import datetime
import functools
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import hashlib

import httpx
import polars as pl
from python_calamine import CalamineError, CalamineWorkbook

from skipjack.pipeline.clean import COUNTY_NORMALIZE
from skipjack.pipeline.fetch import (
    ARCHIVES_DIR,
    MANIFEST_PATH,
    SOURCE_NAME,
    append_to_manifest,
    resolve_archived,
)
from skipjack.pipeline.provenance import (
    ProvenanceSidecar,
    SourceRecord,
    read_manifest,
)

logger = logging.getLogger(__name__)

# results.elections.maryland.gov redirects here.
SBE_BASE = "https://elections.maryland.gov"


@dataclass
class FamilyFile:
    """One URL of one report family of one election."""

    family: str  # "requests" or "sent-returned"
    geography: str  # "county", "congressional", "legislative"
    kind: str  # "pdf" or "xlsx"
    url: str


@dataclass
class Election:
    """One election's press-room stat files, keyed by the SBE's election code."""

    code: str  # "GG26"
    name: str  # "2026 general election"
    election_day: str  # "2026-11-03"
    files: list[FamilyFile] = field(default_factory=list)
    # True when the election is over and certified, so its page shows the final
    # turnout layout rather than the campaign's mail-in tracking
    certified: bool = False
    # The snapshot day used whenever no date could be read from one of this election's files
    # (no As-of, report date or election date the readers accept): the 2018 archive's prints
    # carry none, and its by-party sheet prints only the election date. It also covers a
    # file whose printed date is unreadable. None keeps such a file "unknown", and its parse
    # fails for want of a date.
    undated_as_of: str | None = None
    # The first of the eight early-voting days, so the eight-day files' "DAY1".."DAY8"
    # columns read as dates; None leaves them as day numbers
    early_voting_start: str | None = None
    # Earlier elections whose daily mail-in snapshots this one's page compares its pace
    # against, by days before election day
    pace_comparisons: tuple[str, ...] = ()
    # True for an earlier election whose only files here are its certified mail-in and
    # provisional reports, read for /turnout/rejections/: it gets no page of its own, which
    # would have no turnout to show
    rejections_only: bool = False


def _gg26_files() -> list[FamilyFile]:
    """The files published under press_room/2026_stats/GG26/ (see the press-room page)."""
    base = f"{SBE_BASE}/press_room/2026_stats/GG26"
    return [
        FamilyFile(
            "requests", "county", "pdf", f"{base}/Mail-in_Ballot_Request_Counts_with_Chart.pdf"
        ),
        FamilyFile(
            "sent-returned", "county", "xlsx", f"{base}/Absentees_Sent_and_Returned_by_County.xlsx"
        ),
        FamilyFile(
            "sent-returned",
            "congressional",
            "xlsx",
            f"{base}/Absentees_Sent_and_Returned_by_Congressional.xlsx",
        ),
        FamilyFile(
            "sent-returned",
            "legislative",
            "xlsx",
            f"{base}/Absentees_Sent_and_Returned_by_Legislative.xlsx",
        ),
        *(
            FamilyFile("early-voting", geography, "pdf", f"{base}/EarlyVoting_by_{stem}.pdf")
            for geography, stem in (
                ("county-party", "Party"),
                ("county", "County"),
                ("congressional", "Congressional_District"),
                ("legislative", "Legislative_District"),
                ("councilmanic", "Councilmanic_District"),
                ("location", "Location"),
            )
        ),
        *(
            FamilyFile("same-day", geography, "pdf", f"{base}/SameDayRegistration_by_{stem}.pdf")
            for geography, stem in (
                ("county-party", "Party"),
                ("county", "County"),
                ("congressional", "Congressional_District"),
                ("legislative", "Legislative_District"),
                ("councilmanic", "Councilmanic_District"),
                ("location", "Location"),
            )
        ),
        # posted after election day and re-run as the canvasses report
        FamilyFile(
            "election-night",
            "county",
            "pdf",
            f"{base}/2026-general_election_night_unofficial_turnout.pdf",
        ),
        # the certified reports, posted by 2026-12-05 under GP26's names. The press room
        # links the three by-party workbooks, but through 2026-12-07 their URLs answered
        # the site's HTML page, so the fetch skips them until they are posted. Their pdf
        # prints are up and are read (a workbook, once posted, wins its snapshot)
        *(
            FamilyFile("official-turnout", geography, "xlsx", f"{base}/Official by Party and {stem}.xlsx")
            for geography, stem in (
                ("county", "County"),
                ("congressional", "Congressional"),
                ("legislative", "Legislative"),
            )
        ),
        *(
            FamilyFile("official-turnout", geography, "pdf", f"{base}/Official by Party and {stem}.pdf")
            for geography, stem in (
                ("county", "County"),
                ("congressional", "Congressional"),
                ("legislative", "Legislative"),
            )
        ),
        *(
            FamilyFile(family, "county", "pdf", f"{base}/{stem}.pdf")
            for family, stem in (
                ("county-canvass", "Official County and Canvass"),
                ("votes-accepted", "Official Votes Accepted by County and Canvass"),
                ("mail-voting", "Official Mail-In Voting Voting"),
                ("provisional", "Official Provisional Voting"),
            )
        ),
        *(
            FamilyFile("eligible-active", geography, "xlsx", f"{base}/Eligible Active Voters by {stem} - GG26.xlsx")
            for geography, stem in (
                ("county", "County"),
                ("congressional", "Congressional"),
                ("legislative", "Legislative"),
                ("councilmanic", "Councilmanic"),
            )
        ),
        FamilyFile("eligible-inactive", "county", "xlsx", f"{base}/Eligible Inactive Voters - GG26.xlsx"),
    ]  # fmt: skip


# --- GP26 and the certified families ----------------------------------------------------------


def _gp26_files() -> list[FamilyFile]:
    """Every file published under press_room/2026_stats/GP26/ except the election-night
    unofficial turnout report (see the press-room page). Both formats where both live;
    the parse prefers the xlsx with the PDF twin as the fallback. The by-party early
    voting and same-day files are their own geography ("county-party") so the two views
    of the same counties cannot collide."""
    base = f"{SBE_BASE}/press_room/2026_stats/GP26"
    files: list[FamilyFile] = []
    for family, geographies in (
        ("requests", ("county",)),
        ("requests-pdf-twin", ("county",)),
        ("sent-returned", ("county", "congressional", "legislative")),
        ("left-to-count", ("county", "congressional", "legislative")),
        ("official-turnout", ("county", "congressional", "legislative")),
        ("eligible-active", ("county", "congressional", "legislative", "councilmanic")),
        ("eligible-inactive", ("county",)),
    ):
        for geo in geographies:
            files.append(_gp26_xlsx(family, geo, base))
    for family, geography, stem in (
        ("early-voting", "county-party", "EarlyVoting  by Party"),  # two spaces, as published
        ("early-voting", "county", "EarlyVoting by County"),
        ("early-voting", "congressional", "EarlyVoting by Congressional District"),
        ("early-voting", "legislative", "EarlyVoting  by Legislative District"),
        ("early-voting", "councilmanic", "EarlyVoting  by Councilmanic District"),
        ("early-voting", "location", "EarlyVoting  by Location"),
        ("same-day", "county-party", "SameDayRegistration by Party"),
        ("same-day", "county", "SameDayRegistration by County"),
        ("same-day", "congressional", "SameDayRegistration by Congressional District"),
        ("same-day", "legislative", "SameDayRegistration by Legislative District"),
        ("same-day", "councilmanic", "SameDayRegistration by Councilmanic District"),
        ("same-day", "location", "SameDayRegistration by Location"),
    ):
        files.append(FamilyFile(family, geography, "pdf", f"{base}/{stem}.pdf"))
    for family, geography, stem in (
        ("county-canvass", "county", "Official County and Canvass"),
        ("votes-accepted", "county", "Official Votes Accepted by County and Canvass"),
        ("mail-voting", "county", "Official Mail-In Voting Voting"),
        ("provisional", "county", "Official Provisional Voting"),
    ):
        files.append(FamilyFile(family, geography, "pdf", f"{base}/{stem}.pdf"))
    return files


_GP26_XLSX_NAMES = {
    ("requests", "county"): "Mail-in_Ballot_Request_Counts_with_Chart.xlsx",
    ("sent-returned", "county"): "Absentees_Sent_and_Returned_by_County.xlsx",
    ("sent-returned", "congressional"): "Absentees_Sent_and_Returned_by_Congressional.xlsx",
    ("sent-returned", "legislative"): "Absentees_Sent_and_Returned_by_Legislative.xlsx",
    ("left-to-count", "county"): "Absentees_Ballots_Left_To_Count_by_County.xlsx",
    ("left-to-count", "congressional"): "Absentees_Ballots_Left_To_Count_by_Congressional.xlsx",
    ("left-to-count", "legislative"): "Absentees_Ballots_Left_To_Count_by_Legislative.xlsx",
    ("official-turnout", "county"): "Official_by_Party_and_County.xlsx",
    ("official-turnout", "congressional"): "Official_by_Party_and_Congressional.xlsx",
    ("official-turnout", "legislative"): "Official_by_Party_and_Legislative.xlsx",
    ("eligible-active", "county"): "Eligible_Active_Voters_by_County_-_GP26.xlsx",
    ("eligible-active", "congressional"): "Eligible_Active_Voters_by_Congressional_-_GP26.xlsx",
    ("eligible-active", "legislative"): "Eligible_Active_Voters_by_Legislative_-_GP26.xlsx",
    ("eligible-active", "councilmanic"): "Eligible_Active_Voters_by_Councilmanic_-_GP26.xlsx",
    ("eligible-inactive", "county"): "Eligible_Inactive_Voters_-_GP26.xlsx",
}


def _gp26_xlsx(family: str, geography: str, base: str) -> FamilyFile:
    """The xlsx of one GP26 file family, from the file names as published."""
    if family == "requests-pdf-twin":
        return FamilyFile(
            "requests", "county", "pdf", f"{base}/Mail-in_Ballot_Request_Counts_with_Chart.pdf"
        )
    stem = _GP26_XLSX_NAMES[(family, geography)]
    return FamilyFile(family, geography, "xlsx", f"{base}/{stem}")


def _certified_files(
    base: str,
    code: str,
    mail_stem: str = "Official Vote-By-Mail Voting(NEW)",
    updated: bool = True,
    campaign: bool = True,
    unofficial: bool = True,
    same_day: bool = True,
) -> list[FamilyFile]:
    """The stat files of a certified election's press-room tree (see the press-room page).

    The campaign mail-in reports (when the election has them); the certified reports and, when
    the board posted them, their Updated- re-posts (the web reads each family's latest
    snapshot, so a corrected re-post becomes the newer record and the correction history stays
    archived); and the unofficial eight-day tallies, which a certified election parses and keeps
    but never publishes (``unofficial=False`` leaves them out: the 2022 and 2024 primary
    backfills never needed them, and their sheets print district headers PG24's do not).
    Not ingested: the RAW csvs, the precinct csv, the EOC report, the election-night
    unofficial turnout and the single left-to-count sheet.
    """
    files: list[FamilyFile] = []
    if campaign:
        # pdf + xlsx twins of the same published sheet
        for family, geography, stem in (
            ("requests", "county", "Mail-in Ballot Request Counts with Chart"),
            ("sent-returned", "county", "Absentees Sent and Returned by County"),
            ("sent-returned", "congressional", "Absentees Sent and Returned by Congressional"),
            ("sent-returned", "legislative", "Absentees Sent and Returned by Legislative"),
        ):
            for ext in ("pdf", "xlsx"):
                files.append(FamilyFile(family, geography, ext, f"{base}/{stem}.{ext}"))
    # the unofficial eight-day tallies: the published stems carry their own spacing
    for family, geography, stem in (
        ("early-voting", "county-party", "EarlyVoting  by Party"),  # two spaces, as published
        ("early-voting", "county", "EarlyVoting by County"),
        ("early-voting", "congressional", "EarlyVoting by Congressional District"),
        ("early-voting", "legislative", "EarlyVoting  by Legislative District"),
        ("early-voting", "councilmanic", "EarlyVoting  by Councilmanic District"),
        ("early-voting", "location", "EarlyVoting  by Location"),
        ("same-day", "county-party", "SameDayRegistration by Party"),
        ("same-day", "county", "SameDayRegistration by County"),
        ("same-day", "congressional", "SameDayRegistration by Congressional District"),
        ("same-day", "legislative", "SameDayRegistration by Legislative District"),
        ("same-day", "councilmanic", "SameDayRegistration by Councilmanic District"),
        ("same-day", "location", "SameDayRegistration by Location"),
    ):
        if same_day if family == "same-day" else unofficial:
            files.append(FamilyFile(family, geography, "pdf", f"{base}/{stem}.pdf"))
    # the certified reports, first as originally published, then the Updated- re-posts
    certified = [
        ("county-canvass", "county", "Official_CountyAndCanvass"),
        ("votes-accepted", "county", "Official_VotesAcceptedBy_CountyAndCanvass"),
        ("mail-voting", "county", mail_stem),
        ("provisional", "county", "Official Provisional Voting"),
    ]
    if updated:
        certified += [
            ("county-canvass", "county", "Updated-Official_County_And_Canvass"),
            ("votes-accepted", "county", "Updated-Official_Votes_Accepted_By_County_And_Canvass"),
            ("mail-voting", "county", "Updated-Official_Mail-In_Voting"),
            ("provisional", "county", "Updated-Official_Provisional_Voting"),
        ]
    for family, geography, stem in certified:
        files.append(FamilyFile(family, geography, "pdf", f"{base}/{stem}.pdf"))
    # the two by-party workbook families are configured xlsx-only (as GP26 spells them);
    # their pdf prints exist in the press room, and any revision the archive holds
    # beyond the file set is skipped at parse time, recorded but never parsed
    for geography, stem in (
        ("county", "County"),
        ("congressional", "Congressional"),
        ("legislative", "Legislative"),
    ):
        files.append(
            FamilyFile(
                "official-turnout", geography, "xlsx", f"{base}/Official by Party and {stem}.xlsx"
            )
        )
        if updated:
            files.append(
                FamilyFile(
                    "official-turnout",
                    geography,
                    "xlsx",
                    f"{base}/Updated-Official_by_Party_and_{stem}.xlsx",
                )
            )
    for geography, stem in (
        ("county", "County"),
        ("congressional", "Congressional"),
        ("legislative", "Legislative"),
        ("councilmanic", "Councilmanic"),
    ):
        files.append(
            FamilyFile(
                "eligible-active",
                geography,
                "xlsx",
                f"{base}/Eligible Active Voters by {stem} - {code}.xlsx",
            )
        )
    # the inactive file exists at the county grain alone
    files.append(
        FamilyFile(
            "eligible-inactive", "county", "xlsx", f"{base}/Eligible Inactive Voters - {code}.xlsx"
        )
    )
    return files


def _pg24_files() -> list[FamilyFile]:
    """press_room/2024_stats/PG24/ (the 2024 general)."""
    return _certified_files(f"{SBE_BASE}/press_room/2024_stats/PG24", "PG24")


def _gg22_files() -> list[FamilyFile]:
    """press_room/2022_stats/GG22/ (the 2022 general): the same layout as PG24's tree.
    (Two of its archived posts stay unparsed: see UNRECONCILED_SNAPSHOTS.)"""
    return _certified_files(f"{SBE_BASE}/press_room/2022_stats/GG22", "GG22", unofficial=False)


def _pp24_files() -> list[FamilyFile]:
    """The 2024 primary's files sit loose in press_room/2024_stats/, beside the later
    elections' folders; the board posted no Updated- re-posts for it."""
    return _certified_files(
        f"{SBE_BASE}/press_room/2024_stats", "PP24", updated=False, unofficial=False
    )


def _gp22_files() -> list[FamilyFile]:
    """The 2022 primary's files sit loose in press_room/2022_stats/. Its mail-in voting report
    is named without PG24's "(NEW)"; the board posted no Updated- re-posts for it."""
    return _certified_files(
        f"{SBE_BASE}/press_room/2022_stats",
        "GP22",
        mail_stem="Official Vote-By-Mail Voting",
        updated=False,
        unofficial=False,
    )


def _gg18_files() -> list[FamilyFile]:
    """The 2018 general's certified reports, from the board's election archive (the press
    room keeps no 2018 tree): the three by-party workbooks and the four one-page canvass
    reports under their 2018 names, as the archive's 2018 index lists them. Nothing else
    was published there: no eligible-voter workbooks and no campaign mail-in files."""
    base = f"{SBE_BASE}/elections/archive/2018/turnout/general"
    files = [
        FamilyFile(
            "official-turnout", geography, "xlsx", f"{base}/Official by Party and {stem}.xlsx"
        )
        for geography, stem in (
            ("county", "County"),
            ("congressional", "Congressional"),
            ("legislative", "Legislative"),
        )
    ]
    for family, stem in (
        ("county-canvass", "Official Turnout"),
        ("votes-accepted", "Official Accepted Turnout"),
        ("mail-voting", "Official ABSENTEE Voting"),
        ("provisional", "Official Provisional Voting"),
    ):
        files.append(FamilyFile(family, "county", "pdf", f"{base}/{stem}.pdf"))
    return files


def _rejection_files(base: str, mail_stem: str, provisional_stem: str) -> list[FamilyFile]:
    """An earlier election's two certified reports behind /turnout/rejections/: its mail-in
    (absentee) and provisional voting PDFs, each a county table and a reasons table."""
    return [
        FamilyFile("mail-voting", "county", "pdf", f"{base}/{mail_stem}.pdf"),
        FamilyFile("provisional", "county", "pdf", f"{base}/{provisional_stem}.pdf"),
    ]


ELECTIONS: dict[str, Election] = {
    "GG26": Election(
        code="GG26",
        name="2026 general election",
        election_day="2026-11-03",
        files=_gg26_files(),
        certified=True,
        early_voting_start="2026-10-22",
        pace_comparisons=("GG22", "PG24"),
    ),
    "GP26": Election(
        code="GP26",
        name="2026 primary election",
        election_day="2026-06-23",
        files=_gp26_files(),
        certified=True,
    ),
    "PG24": Election(
        code="PG24",
        name="2024 general election",
        election_day="2024-11-05",
        files=_pg24_files(),
        certified=True,
    ),
    "PP24": Election(
        code="PP24",
        name="2024 primary election",
        election_day="2024-05-14",
        files=_pp24_files(),
        certified=True,
    ),
    "GG22": Election(
        code="GG22",
        name="2022 general election",
        election_day="2022-11-08",
        files=_gg22_files(),
        certified=True,
    ),
    "GP22": Election(
        code="GP22",
        name="2022 primary election",
        election_day="2022-07-19",
        files=_gp22_files(),
        certified=True,
    ),
    "GG18": Election(
        code="GG18",
        name="2018 general election",
        election_day="2018-11-06",
        files=_gg18_files(),
        certified=True,
        undated_as_of="2018-11-06",
    ),
    # Earlier elections, for their rejected mail-in and provisional ballots only. The 2020
    # reports sit loose in press_room/2020_stats/ (the primary's prefixed PP20); 2016's and
    # 2018's primary in the election archive under the 2018 general's names, but for the 2016
    # primary's. None but the 2020 primary's prints a date, so the rest file under Election Day.
    "PG20": Election(
        code="PG20",
        name="2020 general election",
        election_day="2020-11-03",
        files=_rejection_files(
            f"{SBE_BASE}/press_room/2020_stats",
            "Official Vote-By-Mail Voting",
            "Official Provisional Voting",
        ),
        certified=True,
        undated_as_of="2020-11-03",
        rejections_only=True,
    ),
    "PP20": Election(
        code="PP20",
        name="2020 primary election",
        election_day="2020-06-02",
        files=_rejection_files(
            f"{SBE_BASE}/press_room/2020_stats",
            "PP20 Official Vote-By-Mail Voting",
            "PP20 Official Provisional Voting",
        ),
        certified=True,
        rejections_only=True,
    ),
    "GP18": Election(
        code="GP18",
        name="2018 primary election",
        election_day="2018-06-26",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2018/turnout/primary",
            "Official ABSENTEE Voting",
            "Official Provisional Voting",
        ),
        certified=True,
        undated_as_of="2018-06-26",
        rejections_only=True,
    ),
    "PG16": Election(
        code="PG16",
        name="2016 general election",
        election_day="2016-11-08",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2016/turnout/general",
            "Official ABSENTEE Voting",
            "Official Provisional Voting",
        ),
        certified=True,
        undated_as_of="2016-11-08",
        rejections_only=True,
    ),
    "PP16": Election(
        code="PP16",
        name="2016 primary election",
        election_day="2016-04-26",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2016/turnout/primary",
            "Absentee Voting by County",
            "Provisional Voting by County",
        ),
        certified=True,
        undated_as_of="2016-04-26",
        rejections_only=True,
    ),
    # 2010-2014 sit in the election archive under each year's own names ("Statistisc" is the
    # board's spelling of the 2012 primary's file name).
    # GG14's absentee sheet is left out, as GG10's below: its printed reasons total 811, four
    # short of its 815 rejected ballots
    "GG14": Election(
        code="GG14",
        name="2014 general election",
        election_day="2014-11-04",
        files=[
            FamilyFile(
                "provisional",
                "county",
                "pdf",
                f"{SBE_BASE}/elections/archive/2014/turnout/general/GG14_Provisional Voting by County.pdf",
            )
        ],
        certified=True,
        undated_as_of="2014-11-04",
        rejections_only=True,
    ),
    "GP14": Election(
        code="GP14",
        name="2014 primary election",
        election_day="2014-06-24",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2014/turnout/primary",
            "GP14_Absentee Voting by County",
            "GP14_Provisional Voting by County",
        ),
        certified=True,
        undated_as_of="2014-06-24",
        rejections_only=True,
    ),
    "PG12": Election(
        code="PG12",
        name="2012 general election",
        election_day="2012-11-06",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2012/turnout/general",
            "2012General_Absentee Statistics",
            "2012General_Provisional_Statistics",
        ),
        certified=True,
        undated_as_of="2012-11-06",
        rejections_only=True,
    ),
    "PP12": Election(
        code="PP12",
        name="2012 primary election",
        election_day="2012-04-03",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2012/turnout/primary",
            "2012Primary_Absentee Statistisc",
            "2012Primary_Provisional Statistics",
        ),
        certified=True,
        undated_as_of="2012-04-03",
        rejections_only=True,
    ),
    "GP10": Election(
        code="GP10",
        name="2010 primary election",
        election_day="2010-09-14",
        files=_rejection_files(
            f"{SBE_BASE}/elections/archive/2010",
            "2010 Primary Election Absentee Statistics",
            "2010 Primary Election Provisional Statistics",
        ),
        certified=True,
        undated_as_of="2010-09-14",
        rejections_only=True,
    ),
    # GG10's absentee sheet is left out: its printed reasons total 1,709, two short of its
    # 1,711 rejected ballots, with no row to tell which reason is short
    "GG10": Election(
        code="GG10",
        name="2010 general election",
        election_day="2010-11-02",
        files=[
            FamilyFile(
                "provisional",
                "county",
                "pdf",
                f"{SBE_BASE}/elections/archive/2010/2010 General Election Provisional Statistics.pdf",
            )
        ],
        certified=True,
        undated_as_of="2010-11-02",
        rejections_only=True,
    ),
}

# The board's eight-day early-voting and same-day registration files are campaign-time
# tallies printed "Unofficial".
UNOFFICIAL_TALLY_FAMILIES = ("early-voting", "same-day")

# A certified election's early-voting figures come from its certified canvass reports, so
# its unofficial early-voting tallies stay in the archive and out of the pages and
# downloads. Same-day registrations and address changes have no certified counterpart:
# the unofficial tally is the board's only count of them, so it publishes for every
# election, labelled unofficial.
#
# The election-night turnout report is the board's running count of ballot cards cast while
# the canvass goes on; a certified election's turnout of record is its certified reports, so
# it too stays in the archive once the election is certified.
UNPUBLISHED_WHEN_CERTIFIED = ("early-voting", "election-night")


def may_publish(election: str, family: str) -> bool:
    """Whether the site may publish this report family's figures for the election."""
    return family not in UNPUBLISHED_WHEN_CERTIFIED or not (
        election in ELECTIONS and ELECTIONS[election].certified
    )


AS_OF_RE = re.compile(r"As of:?\s*([A-Z][a-z]+ \d{1,2}, \d{4})")


def extract_as_of_text(text: str) -> str | None:
    """The as-of date "YYYY-MM-DD" from an "As of: October 9, 2026 6 PM" line, else None.

    The colon is optional: the eligible exports print "**As of October 20, 2024" under
    the election date. The match stays case-sensitive on the capital "As", so the
    press-room footnotes' lowercase "are as of :" stays unread. The regex accepts
    month/day shapes strptime rejects ("Sept 30, 2026", "October 32, 2026"); those are
    treated as no date, not a parse error.
    """
    if not (found := AS_OF_RE.search(text)):
        return None
    try:
        parsed = datetime.datetime.strptime(found.group(1), "%B %d, %Y")
    except ValueError:
        return None
    return parsed.date().isoformat()


def extract_as_of_xlsx(path: Path) -> str | None:
    """The as-of date from the header cells of an SBE xlsx, None when absent or unreadable.

    The exports put the header block in odd spots (observed: sheet named after the file,
    the cell a few rows and columns in). Two failures mean "no date" and are caught here,
    never propagated: OSError from the filesystem, CalamineError from a corrupt,
    password-protected or malformed workbook (SBE's own exports are sometimes zip-corrupt,
    raising "ZipError: could not find EOCD", a CalamineError subclass). A file with no
    parseable date is not an error — the parse command decides later what it means.
    """
    try:
        wb = CalamineWorkbook.from_path(str(path))
        for sheet in wb.sheet_names:
            rows = wb.get_sheet_by_name(sheet).to_python(skip_empty_area=False)[:20]
            for row in rows:
                for cell in row[:20]:
                    if isinstance(cell, str) and "As of" in cell:
                        return extract_as_of_text(cell)
    except (OSError, CalamineError):
        return None
    return None


class TurnoutParseError(RuntimeError):
    """A turnout file did not parse with its own printed totals."""


# The site's canonical spelling (see the monthly reports); the SBE prints "Saint
# Mary's" in these files, and its 2010-2014 prints "Baltimore" for Baltimore County beside
# "Baltimore City" (a second Baltimore County row still fails as a duplicate).
COUNTY_FIXES = {"Saint Mary's": "St. Mary's", "Baltimore": "Baltimore County"}

# The canonical county spellings, as the monthly-report parser's SBE-label fixes
# normalize to: a requests row whose county is not one of these is a misread cell,
# not a 25th county.
CANONICAL_COUNTIES = frozenset(COUNTY_NORMALIZE.values())


def canonical_county(name: str) -> str:
    """Title-cased site spelling of a county name ("Saint Mary's" -> "St. Mary's").

    The sheets wrap long labels inside one cell ("Baltimore\nCounty"), so whitespace
    collapses first. str.title() capitalizes the letter after an apostrophe ("Prince
    George'S"), so that is undone before the spelling fixes are applied; upper-case SBE
    spellings reach the fixes in the same shape as title-cased ones.
    """
    # the 2010-2014 prints set a typographic apostrophe ("Prince George’s")
    name = " ".join(name.replace("’", "'").split()).title().replace("'S", "'s")
    return COUNTY_FIXES.get(name, name)


# Column order as printed by the requests PDF's header row.
REQUESTS_METHODS = ["agent", "faxed", "in-person", "mailed", "others", "print-at-home", "total"]

REQUESTS_ROW_RE = re.compile(
    r"^(?P<county>[A-Z][A-Za-z' .]+?)\s+(?P<numbers>(?:\d[\d,]*\s+){6}\d[\d,]*)\s*$"
)


def parse_requests_text(text: str, election: str) -> tuple[str, pl.DataFrame]:
    """The county x delivery-method table of one requests report's text.

    Returns the report's as-of date and one row per county and delivery method,
    party and category always "ALL" (the delivery method is the measure). The
    table is reconciled against itself before anything is returned: every county's
    methods must sum to that county's printed total, every printed TOTAL cell must
    equal the sum of its column, and every county label must be one of Maryland's
    canonical county names — a repeated, missing, mislabeled or misread county row
    fails the parse instead of publishing an unreconcilable table.
    """
    as_of = extract_as_of_text(text)
    if as_of is None:
        raise TurnoutParseError("No 'As of:' line in the requests report")
    rows: list[dict[str, str | int]] = []
    state_total: list[int] | None = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("TOTAL"):
            tokens = line.split()[1:]
            # A TOTAL-prefixed line is the totals row only when every following
            # token is a number; a footnote or heading that merely starts with
            # TOTAL is skipped like other header noise, and a table whose real
            # totals row never appears fails the guard below.
            if tokens and all(t.replace(",", "").isdigit() for t in tokens):
                state_total = [int(t.replace(",", "")) for t in tokens]
                if len(state_total) != len(REQUESTS_METHODS):
                    raise TurnoutParseError(
                        f"Unexpected TOTAL row in the requests report: {line!r}"
                    )
            continue
        if matched := REQUESTS_ROW_RE.match(line):
            county = canonical_county(matched["county"])
            if county not in CANONICAL_COUNTIES:
                raise TurnoutParseError(
                    f"Unrecognized county label {matched['county']!r} in the requests report"
                )
            nums = [int(n.replace(",", "")) for n in matched["numbers"].split()]
            if nums[-1] != sum(nums[:-1]):
                raise TurnoutParseError(f"{county}'s request counts do not add up: {nums}")
            for measure, value in zip(REQUESTS_METHODS, nums, strict=True):
                rows.append(
                    {
                        "as_of": as_of,
                        "election": election,
                        "family": "requests",
                        "geography": "county",
                        "county": county,
                        "district": "",
                        "category": "ALL",
                        "party": "ALL",
                        "measure": measure,
                        "value": value,
                    }
                )
    if state_total is None or not rows:
        raise TurnoutParseError("The requests report has no county rows or no TOTAL row")
    # One row set per county: a repeated county line (say, a two-page repeat of the
    # table) would reconcile through the per-county checks but publish duplicates.
    if len(rows) != len(REQUESTS_METHODS) * len({r["county"] for r in rows}):
        raise TurnoutParseError("A county row appears more than once in the requests report")
    for measure, printed in zip(REQUESTS_METHODS, state_total, strict=True):
        collected = sum(r["value"] for r in rows if r["measure"] == measure)
        if collected != printed:
            raise TurnoutParseError(
                f"County {measure} counts sum to {collected}, not the printed statewide total {printed}"
            )
    return as_of, pl.DataFrame(rows)


# The request workbook's delivery-method header labels as printed, each to its measure.
# The GG26 export spells the web column PRINT-AT-HOME (the PDF text above) and the GP26
# workbooks print WEB DELIVERY where their fixtures re-print WEB DELIVERED; both web
# spellings are one measure so a family's vocabulary does not fork on the SBE's wording.
REQUESTS_METHOD_CELLS: dict[str, str] = {
    "AGENT": "agent",
    "FAXED": "faxed",
    "IN PERSON": "in-person",
    "MAILED": "mailed",
    "OTHERS": "others",
    "WEB DELIVERED": "web-delivered",
    "WEB DELIVERY": "web-delivered",
    "PRINT AT HOME": "print-at-home",
    "PRINT-AT-HOME": "print-at-home",
    "TOTAL": "total",
}


def parse_requests_bytes(data: bytes, election: str) -> tuple[str | None, pl.DataFrame]:
    """One Mail-in Ballot Requests workbook as long rows, the way parse_requests_text
    does its PDF.

    The exports print the county table against a two-line header -- a COUNTY row (its
    own next rows can carry only the merged HOW THE BALLOTS WILL BE DELIVERED caption)
    and the delivery-method labels on a following line -- and shift every label from
    column to column, so the county column and each method's column are read from the
    header they were printed under, never by position. Rows are published for the
    county rows alone (geography "county", party and category "ALL"). Nothing comes
    out until the table has been reconciled: a county's methods must sum to its
    printed total, and every printed totals row must equal the counties' column sums
    (the totals rows omit columns they do not print; columns with no county data fail).
    """
    try:
        workbook = CalamineWorkbook.from_object(io.BytesIO(data))
    except (OSError, CalamineError) as err:
        raise TurnoutParseError(f"the requests workbook could not be read: {err}") from err
    as_of = None
    published: list[dict] = []
    seen: set[str] = set()  # per document: a repeated county table would publish twice
    for sheet in workbook.sheet_names:
        rows = workbook.get_sheet_by_name(sheet).to_python(skip_empty_area=False)
        if as_of is None:
            as_of = _first_as_of(rows)
        published += _requests_sheet_rows(sheet, rows, election, as_of, seen)
    if not published:
        raise TurnoutParseError("the requests workbook has no county rows")
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def _printed_cells(
    sheet: str, index: int, row: list, mapping: dict[int, str], *, strict: bool
) -> dict[str, int]:
    """One row's printed cells as integers.

    A data row's cells are all required (strict: a blank or non-numeric cell is a
    misread cell and fails); the printed totals row keeps only the cells it printed --
    its own label cell and any blank cells are not totals -- but a cell that does carry
    a number must still be an integer.
    """
    cells: dict[str, int] = {}
    for position, measure in mapping.items():
        raw = row[position] if position < len(row) else None
        if raw in (None, ""):
            if strict:
                raise TurnoutParseError(f"{sheet} row {index}: the {measure} cell is blank")
            continue
        if not strict:
            try:
                as_float = float(str(raw))
            except (TypeError, ValueError):
                continue
        else:
            try:
                as_float = float(str(raw))
            except (TypeError, ValueError):
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {measure} cell is not a number ({raw!r})"
                ) from None
        if as_float != int(as_float):
            raise TurnoutParseError(
                f"{sheet} row {index}: the {measure} cell is not an integer ({raw!r})"
            )
        cells[measure] = int(as_float)
    return cells


# --- the certified official-turnout family (xlsx) -------------------------------------------
# A certified snapshot: seven party blocks per sheet (the Statewide block plus one per
# SBE party), each its own little table closed by a printed TOTAL(S) row. The block
# label's text cell, the area column's header label and the measure columns all shift
# between blocks, so every block is read from its own printed row names.

AS_OF_CERTIFIED_RE = re.compile(r"As of:?\s*([A-Z][a-z]+ \d{1,2}, \d{4})")


def extract_as_of_cell(text: str) -> str | None:
    """A certified report cell's snapshot date, "YYYY-MM-DD", else None.

    The live-updated families print "As of: July 7, 2026 6 PM" (colon required, as
    extract_as_of_text reads); the certified exports print the date either beside the
    election date in the same cell ("Election Date: June 23, 2026\\nAs of: July 23,
    2026") or colonless under its own asterisks ("Election Date: June 23, 2026\\n**As
    of June 6, 2026"), so the colon is optional here. The election date itself is not
    a snapshot: a cell that carries only "Election Date: ..." returns None, and an
    unparseable month shape is no date, as in extract_as_of_text.
    """
    if not (found := AS_OF_CERTIFIED_RE.search(text)):
        return None
    try:
        parsed = datetime.datetime.strptime(found.group(1), "%B %d, %Y")
    except ValueError:
        return None
    return parsed.date().isoformat()


def _first_snapshot_date(rows: list[list]) -> str | None:
    """The first As-of cell of a certified sheet's header region, in reading order."""
    for row in rows[:25]:
        for cell in row[:25]:
            if isinstance(cell, str) and "As of" in cell:
                found = extract_as_of_cell(cell)
                if found:
                    return found
    return None


# A block's party code, from its label row as the live GP26 files print it (the county
# file spells the Green block GRN; the congressional and legislative files spell Green).
# 2024's presidential-general sheet spelled Libertarian out and added the NLM block.
OFFICIAL_BLOCK_CELLS: dict[str, str] = {
    "STATEWIDE": "ALL",
    "DEMOCRAT": "DEM",
    "REPUBLICAN": "REP",
    "WCP": "WCP",
    "WORKING CLASS": "WCP",  # 2022 prints the party out, as "Working Class Party" in the county sheet
    "WORKING CLASS PARTY": "WCP",
    "NLM": "NLM",
    "LIBERTARIAN": "LIB",
    "OTHER PARTIES": "OTH",
    "UNAFFILIATED": "UNA",
    "GRN": "GRN",
    "GREEN": "GRN",
}
# The area column's header label, one printed spelling per geography.
OFFICIAL_AREA_CELLS: dict[str, str] = {
    "LBE": "county",
    "CONGRESSIONAL DISTRICT CODE": "district",
    "LEGISLATIVE DISTRICT CODE": "district",
}
# The five printed measures; the TURNOUT column's printed shares are not a measure.
# The 2018 sheets print the board's older abbreviations (POLLS, EV, ABS, PROV); their
# ELIGIBLE VOTERS is active registration, as on the 2022 and 2024 sheets.
OFFICIAL_MEASURE_CELLS: dict[str, str] = {
    "ELECTION DAY": "election-day",
    "EARLY VOTING": "early-voting",
    "VOTE BY MAIL": "vote-by-mail",
    "PROVISIONAL": "provisional",
    "ELIGIBLE VOTERS": "eligible",
    "POLLS": "election-day",
    "EV": "early-voting",
    "ABS": "vote-by-mail",
    "PROV": "provisional",
}


# Official by Party sheets whose party blocks do not add up to their Statewide block in one
# cell: the board's own prints, checked against the archived workbooks. Key: (election,
# geography, area, measure, the party blocks' sum, the printed Statewide figure). The
# sheet publishes as printed; a different mismatch outside this registry still fails.
_OFFICIAL_BLOCK_PRINT_ERRORS: set[tuple[str, str, str, str, int, int]] = {
    ("PP24", "county", "Carroll", "vote-by-mail", 10312, 10311),
    ("PP24", "county", "Montgomery", "vote-by-mail", 80537, 80536),
    ("PP24", "county", "Prince George's", "vote-by-mail", 54006, 54004),
    ("PP24", "county", "Washington", "vote-by-mail", 8363, 8362),
    ("PP24", "congressional", "02", "vote-by-mail", 56206, 56205),
    ("PP24", "congressional", "04", "vote-by-mail", 36786, 36785),
    ("PP24", "congressional", "05", "vote-by-mail", 53113, 53112),
    ("PP24", "congressional", "08", "vote-by-mail", 65478, 65476),
    ("PP24", "legislative", "26", "vote-by-mail", 9639, 9637),
    ("PP24", "legislative", "30A", "vote-by-mail", 8176, 8175),
    ("PP24", "legislative", "43B", "vote-by-mail", 3235, 3234),
    ("PP24", "legislative", "45", "vote-by-mail", 6949, 6948),
    ("GP22", "county", "Montgomery", "eligible", 670467, 670472),
}


def parse_turnout_official_bytes(
    data: bytes, election: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One Official Turnout (By Party and ...) workbook as long rows.

    Returns the snapshot date (None when no sheet carries one) and the rows. Nothing
    comes out until every printed total has been checked: each block's TOTAL(S) row
    must equal its area rows' column sums, and -- the identity the SBE prints its own
    Statewide block against -- each area's Statewide row must equal the sum of the
    party blocks' rows for that area within the sheet carrying them (verified against
    the live GP26 files, including the congressional and legislative Undetermined rows,
    whose provisional counts appear in every party block). A workbook that does not
    add up, or a block label that is not one of the SBE's, raises.
    """
    if geography not in ("county", "congressional", "legislative"):
        raise TurnoutParseError(f"no official-turnout files for geography {geography!r}")
    try:
        workbook = CalamineWorkbook.from_object(io.BytesIO(data))
    except (OSError, CalamineError) as err:
        raise TurnoutParseError(f"the official-turnout workbook could not be read: {err}") from err
    as_of = None
    published: list[dict] = []
    seen: set[tuple[str, str]] = set()  # (party, area) per document, not per sheet
    for sheet in workbook.sheet_names:
        rows = workbook.get_sheet_by_name(sheet).to_python(skip_empty_area=False)
        if as_of is None:
            as_of = _first_snapshot_date(rows)
        published += _official_sheet_rows(sheet, rows, election, geography, as_of, seen)
    if not published:
        raise TurnoutParseError("the official-turnout workbook has no area rows")
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_turnout_official_rows(
    rows: list[list[str]], text: str, election: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One Official Turnout (By Party and County / Congressional / Legislative District)
    PDF print as long rows: the same sheet the workbook carries, read through the same
    block-by-block checks.

    The print's tables hold each block's header, area and TOTAL rows, but the block
    labels ("Statewide", "Democrat", ...) print above the tables as text, so they are
    read from the text in order and set before each header row; a print whose labels
    and headers do not pair up fails. A block that runs onto the next page continues
    there without a header, and the rows simply follow, or under its header printed again
    (the GG26 legislative print's Statewide block): a header that arrives while a block
    is still open, before its TOTAL(S) row, repeats the block's own and is dropped. It
    must print the same labels; a block left open by a different header still fails in
    the sheet's checks. The counts print with commas,
    the TURNOUT column as a percentage (never stored, as on the workbook). The GG26
    congressional print wraps one block's area header, leaving "CONGRESSIONAL DISTRICT"
    in the header and "CODE\n01" in the first district's cell; the word goes back up.
    """
    if geography not in ("county", "congressional", "legislative"):
        raise TurnoutParseError(f"no official-turnout PDF parse for geography {geography!r}")
    rows = [list(row) for row in rows]
    for index, row in enumerate(rows[:-1]):
        below = rows[index + 1]
        if (
            row
            and below
            and _normalize_label(row[0]) == "CONGRESSIONAL DISTRICT"
            and isinstance(below[0], str)
            and (wrapped := re.fullmatch(r"CODE\s+(\S+)", below[0].strip()))
        ):
            row[0], below[0] = f"{row[0]} CODE", wrapped.group(1)
    labels = [
        line.strip() for line in text.splitlines() if _normalize_label(line) in OFFICIAL_BLOCK_CELLS
    ]
    headers: list[int] = []
    repeated: set[int] = set()
    open_header: list | None = None  # the open block's header, until its TOTAL(S) row
    for index, row in enumerate(rows):
        first = _normalize_label(row[0]) if row else None
        if first in OFFICIAL_AREA_CELLS:
            same = open_header is not None and [_normalize_label(c) for c in row] == [
                _normalize_label(c) for c in open_header
            ]
            if same:
                repeated.add(index)
            else:
                headers.append(index)
                open_header = row
        elif first in ("TOTAL", "TOTALS"):
            open_header = None
    if len(labels) != len(headers):
        raise TurnoutParseError(
            f"the official-turnout PDF prints {len(labels)} party block labels "
            f"and {len(headers)} block headers"
        )
    sheet: list[list] = []
    pending = iter(labels)
    for index, row in enumerate(rows):
        if index in repeated:
            continue
        if index in headers:
            sheet.append([next(pending)])
            sheet.append(list(row))
            continue
        sheet.append(
            [
                cell.replace(",", "")
                if position and re.fullmatch(r"[\d,]+", (cell or "").strip())
                else cell
                for position, cell in enumerate(row)
            ]
        )
    as_of = pdf_snapshot_date(text)
    published = _official_sheet_rows("pdf", sheet, election, geography, as_of, set())
    if not published:
        raise TurnoutParseError("the official-turnout PDF has no area rows")
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_turnout_official_pdf(
    path: Path, election: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One Official Turnout (By Party and County) PDF, table rows first, its date and
    block labels from its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the official-turnout PDF ({err})") from err
    return parse_turnout_official_rows(rows, text, election, geography)


def _official_sheet_rows(
    sheet: str,
    rows: list[list],
    election: str,
    geography: str,
    as_of: str | None,
    seen: set[tuple[str, str]],
) -> list[dict]:
    """The published rows of one sheet, party block by party block.

    A block-label row carries one text cell and no numbers; its label must be one of
    the SBE's (an unrecognized one fails, either at once or when the block's header
    arrives). A block's header row carries the area label and at least three of the
    five measures, and every other label in it must be one the SBE prints, so a
    renamed column fails instead of going silently unread. An area row publishes its
    measures; the block's TOTAL(S) row -- the label sits in the block's own area
    column -- closes it against the rows it printed. A block that ends without its
    totals row (the next block's label row, a new header, or the sheet's end) fails
    the sheet.
    """
    published: list[dict] = []
    party: str | None = None
    bad_block_label: str | None = None  # an unrecognized block-label row, until a header
    area_col: int | None = None
    mapping: dict[int, str] | None = None
    block_sums: dict[str, int] = {}  # measure -> the block's area rows printed so far
    sheet_rows: dict[str, dict[str, dict[str, int]]] = {}  # party -> area -> measure -> value

    def close_open_block(index: int, why: str) -> None:
        if mapping is not None and block_sums:
            raise TurnoutParseError(
                f"{sheet} row {index}: the {party} block's rows are left without a "
                f"printed TOTAL(S) row by {why}"
            )

    for index, row in enumerate(rows, start=1):
        row = row or []
        labels = [_normalize_label(cell) for cell in row]
        text_labels = [label for label in labels if label]
        one_label_row = len(text_labels) == 1 and not any(
            isinstance(cell, (int, float)) for cell in row
        )
        measures = {
            position: OFFICIAL_MEASURE_CELLS[label]
            for position, label in enumerate(labels)
            if label in OFFICIAL_MEASURE_CELLS
        }
        areas = {
            position: OFFICIAL_AREA_CELLS[label]
            for position, label in enumerate(labels)
            if label in OFFICIAL_AREA_CELLS
        }
        if one_label_row:
            if text_labels[0] in OFFICIAL_BLOCK_CELLS:
                close_open_block(index, "the next block's label row")
                party = OFFICIAL_BLOCK_CELLS[text_labels[0]]
                bad_block_label = None
            else:
                # a title row above the first block, or a block label the parser does
                # not know: it fails only if a header still claims it
                bad_block_label = text_labels[0]
            continue
        if len(measures) >= 3 and len(areas) == 1:
            close_open_block(index, "a new header row")
            if party is None or bad_block_label:
                raise TurnoutParseError(
                    f"{sheet} row {index}: "
                    + (
                        f"unrecognized party block label {bad_block_label!r}"
                        if bad_block_label
                        else "a header row with no party block label above it"
                    )
                )
            bad_block_label = None
            unknown = [
                label
                for label in labels
                if label
                and label not in OFFICIAL_MEASURE_CELLS
                and label not in OFFICIAL_AREA_CELLS
                and label != "TURNOUT"
            ]
            if unknown:
                raise TurnoutParseError(
                    f"{sheet} row {index}: unrecognized column label {unknown[0]!r} in "
                    f"the {party} block's header"
                )
            # an old and a new spelling of one measure side by side would let one column
            # silently overwrite the other
            if len(set(measures.values())) != len(measures):
                doubled = next(m for m in measures.values() if list(measures.values()).count(m) > 1)
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {party} block's header prints more than one "
                    f"column for {doubled}"
                )
            (area_col, mapping) = (next(iter(areas)), measures)
            block_sums = {}
            continue
        if mapping is None:
            continue  # title rows, dates, and sheet notes before a block's header
        area_raw = row[area_col] if area_col is not None and area_col < len(row) else None
        if str(area_raw or "").strip().upper() in ("TOTAL", "TOTALS"):
            printed = _printed_cells(sheet, index, row, mapping, strict=True)
            missing = [measure for measure in block_sums if measure not in printed]
            if missing:
                raise TurnoutParseError(
                    f"{sheet} row {index}: the printed TOTAL row omits the {missing[0]} total"
                )
            for measure, value in printed.items():
                collected = block_sums.get(measure, 0)
                if collected != value:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: the printed {measure} total says {value}, "
                        f"but the block's rows sum to {collected}"
                    )
            block_sums = {}
            continue
        if not str(area_raw or "").strip():
            if any(isinstance(cell, (int, float)) for cell in row):
                raise TurnoutParseError(f"{sheet} row {index}: a row of counts with no area")
            continue  # blank lines between blocks carry no cells
        cells = _printed_cells(sheet, index, row, mapping, strict=True)
        area = _identity_cell(area_raw)
        if not area:
            raise TurnoutParseError(f"{sheet} row {index}: an area row with no printed area")
        if geography == "county":
            area_key = canonical_county(area)
            if area_key not in CANONICAL_COUNTIES:
                raise TurnoutParseError(f"{sheet} row {index}: unrecognized county label {area!r}")
            county, district = area_key, ""
        else:
            # the area keeps its printed text, down to the file's Undetermined rows
            area_key, county, district = area, "", area
        if (party, area_key) in seen:
            raise TurnoutParseError(
                f"{sheet} row {index}: a {party} row for {area!r} appears more than once"
            )
        seen.add((party, area_key))
        for measure, value in cells.items():
            block_sums[measure] = block_sums.get(measure, 0) + value
        sheet_rows.setdefault(party, {})[area] = dict(cells)
        for measure, value in cells.items():
            published.append(
                {
                    "as_of": as_of or "",
                    "election": election,
                    "family": "official-turnout",
                    "geography": geography,
                    "county": county,
                    "district": district,
                    "category": "ALL",
                    "party": party,
                    "measure": measure,
                    "value": value,
                }
            )
    close_open_block(len(rows), "the end of the sheet")
    # The Statewide block is the file's own arithmetic: each area's row there must
    # equal the sum of the party blocks' rows for that area, per measure, within the
    # sheet that carries the blocks together.
    if (statewide := sheet_rows.get("ALL")) is not None:
        for area in sorted({a for party_rows in sheet_rows.values() for a in party_rows}):
            if area not in statewide:
                raise TurnoutParseError(
                    f"{sheet}: a party block prints {area!r} and the Statewide block does not"
                )
        for area, sw_row in statewide.items():
            for measure, printed in sw_row.items():
                collected = sum(
                    party_rows[area][measure]
                    for party, party_rows in sheet_rows.items()
                    if party != "ALL" and area in party_rows and measure in party_rows[area]
                )
                if (
                    collected != printed
                    and (election, geography, area, measure, collected, printed)
                    not in _OFFICIAL_BLOCK_PRINT_ERRORS
                ):
                    raise TurnoutParseError(
                        f"{sheet}: the party blocks' {area} {measure} counts sum to "
                        f"{collected}, not the Statewide block's {printed}"
                    )
    return published


def _requests_sheet_rows(
    sheet: str, rows: list[list], election: str, as_of: str | None, seen: set[str]
) -> list[dict]:
    """The county rows of one sheet, reconciled against the sheet's printed totals rows.

    The totals row announces itself in whatever cell the export prints its label under
    (the county cell in the GP26 file, a method column in the fixture's layout). A
    county block left open by the sheet's end is missing its totals row and fails: rows
    are published only against the totals they add up to.
    """
    published: list[dict] = []
    mapping: dict[int, str] | None = None  # column -> measure, from the header row(s)
    county_col: int | None = None
    county_pending: int | None = None  # a COUNTY header row before the method-label row
    run: list[dict[str, int]] = []  # county rows printed since the last totals row

    for index, row in enumerate(rows, start=1):
        row = row or []
        labels = [_normalize_label(cell) for cell in row]
        if mapping is None:
            methods = {
                position: REQUESTS_METHOD_CELLS[label]
                for position, label in enumerate(labels)
                if label in REQUESTS_METHOD_CELLS
            }
            if county_pending is None:
                if "COUNTY" in labels:
                    if len(methods) >= 3:  # one-line header: COUNTY and the labels together
                        mapping, county_col = methods, labels.index("COUNTY")
                    else:
                        county_pending = labels.index("COUNTY")  # two-line header
                continue
            if len(methods) >= 3:  # the method-label row of a two-line header
                mapping, county_col = methods, county_pending
                county_pending = None
            continue  # title rows, notes, and blank lines have no label to read

        if any(label in ("TOTAL", "TOTALS") for label in labels):
            if not run:
                raise TurnoutParseError(
                    f"{sheet} row {index}: the printed TOTAL row has no county rows above it"
                )
            printed = _printed_cells(sheet, index, row, mapping, strict=False)
            for measure, value in printed.items():
                collected = sum(one[measure] for one in run)
                if collected != value:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: the printed {measure} total says {value}, "
                        f"but the counties sum to {collected}"
                    )
            run = []
            continue

        county_raw = row[county_col] if county_col is not None and county_col < len(row) else None
        if county_raw in (None, ""):
            continue  # blank lines and the notes under the table have no county cell
        cells = _printed_cells(sheet, index, row, mapping, strict=True)
        county_text = str(county_raw).strip()
        county = canonical_county(county_text)
        if county not in CANONICAL_COUNTIES:
            raise TurnoutParseError(
                f"{sheet} row {index}: unrecognized county label {county_text!r}"
            )
        if county in seen:
            raise TurnoutParseError(
                f"{sheet} row {index}: a county row for {county} appears more than once"
            )
        seen.add(county)
        methods_sum = sum(value for measure, value in cells.items() if measure != "total")
        if methods_sum != cells["total"]:
            raise TurnoutParseError(
                f"{sheet} row {index}: {county}'s request counts do not add up "
                f"({methods_sum} != {cells['total']})"
            )
        run.append(dict(cells))
        published += _requests_rows(county, cells, election, as_of)
    if run:
        raise TurnoutParseError(
            f"{sheet}: {len(run)} county rows at the sheet's end have no printed TOTAL row"
        )
    return published


def _requests_rows(
    county: str, cells: dict[str, int], election: str, as_of: str | None
) -> list[dict]:
    """The published rows of one county's request row set."""
    return [
        {
            "as_of": as_of or "",
            "election": election,
            "family": "requests",
            "geography": "county",
            "county": county,
            "district": "",
            "category": "ALL",
            "party": "ALL",
            "measure": measure,
            "value": value,
        }
        for measure, value in cells.items()
    ]


# --- the sent-returned family (xlsx) --------------------------------------------------------

# The five voter categories every sent-returned export uses, in printed order.
SENT_CATEGORIES = (
    "ALL",
    "Civilian Overseas",
    "Domestic Civilian",
    "Military Overseas",
    "Military US",
)
SENT_MEASURES = ("sent", "received", "accepted")
TURNOUT_COLUMNS = {
    "as_of": pl.String,
    "election": pl.String,
    "family": pl.String,
    "geography": pl.String,
    "county": pl.String,
    "district": pl.String,
    "category": pl.String,
    "party": pl.String,
    "measure": pl.String,
    "value": pl.Int64,
}
# Header labels mapped to (party, measure): the exports print OTH and OTHR, and
# party totals into a TOTAL column.
SENT_MEASURE_CELLS: dict[str, tuple[str, str]] = {
    f"{label} {measure.upper()}": (party, measure)
    for measure in SENT_MEASURES
    for label, party in (
        ("DEM", "DEM"),
        ("REP", "REP"),
        ("OTH", "OTH"),
        ("OTHR", "OTH"),
        ("TOTAL", "ALL"),
    )
}
# The left-to-count exports add one more printed column, as their own single count:
# LEFT TO COUNT, with no DEM/REP/OTH breakdown to its name.
SENT_LEFT_TO_COUNT_CELLS: dict[str, tuple[str, str]] = {"LEFT TO COUNT": ("ALL", "left-to-count")}
SENT_IDENTITY_CELLS = {"CATEGORY": "category", "COUNTY NAME": "county", "DISTRICT": "district"}


def parse_sent_returned_bytes(
    data: bytes,
    election: str,
    geography: str,
    measures: tuple[str, ...] = SENT_MEASURES,
    family: str = "sent-returned",
) -> tuple[str | None, pl.DataFrame]:
    """One Absentees Sent and Returned workbook as long rows.

    Returns the as-of date (None when no sheet carries one) and the published rows. The
    exports repeat a CATEGORY header before every block and shift their physical
    columns between blocks, so each block is read against its own header. Rows are
    published at one grain only -- county rows, or district rows (where the file reads
    ALL or nothing in the county cell); a district's county detail is reconciled
    against the district's printed total but never published. Nothing comes out until
    every printed total has been checked; a workbook that does not add up raises.

    `measures` carries the printed columns to read: the sent-returned files' three, or
    -- for the left-to-count files, the same shape re-printed wider -- the three plus
    the LEFT TO COUNT column (then the row's own printed arithmetic -- left-to-count
    equals the accepted total subtracted from the received total, negative where the
    canvass sat between the two -- and the column's printed totals are checked too).
    """
    try:
        workbook = CalamineWorkbook.from_object(io.BytesIO(data))
    except (OSError, CalamineError) as err:
        raise TurnoutParseError(f"the sent-returned workbook could not be read: {err}") from err
    as_of = None
    published: list[dict] = []
    seen: set[tuple[str, str, str]] = set()  # per document, not per sheet: the
    # legislative file's detail region reprints districts the sections already carry
    for sheet in workbook.sheet_names:
        rows = workbook.get_sheet_by_name(sheet).to_python(skip_empty_area=False)
        if as_of is None:
            as_of = _first_as_of(rows)
        published += _sent_sheet_rows(
            sheet, rows, election, family, geography, as_of, seen, measures
        )
    if not published:
        raise TurnoutParseError(f"the {family} workbook has no county or district rows")
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_left_to_count_bytes(
    data: bytes, election: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One Mail-in Ballots Left To Count workbook: the sent-returned exports' shape plus
    the 13th printed column, LEFT TO COUNT, which the SBE prints as one count without a
    party breakdown. The sent-returned machinery reads it with the extra measure: the
    column's totals are printed and reconciled at every printed Total row (366 of them
    in the live GP26 files), and each row carries the file's own arithmetic -- the left
    to count equals the row's accepted total subtracted from its received total, a
    printed identity that sits at -52 in the live county file's Anne Arundel row. The
    DEM+REP+OTH == ALL identity stays with the three tallied measures.
    """
    return parse_sent_returned_bytes(
        data,
        election,
        geography,
        measures=(*SENT_MEASURES, "left-to-count"),
        family="left-to-count",
    )


def _first_as_of(rows: list[list]) -> str | None:
    """The first "As of" cell of a sheet's header region, in reading order."""
    for row in rows[:25]:
        for cell in row[:25]:
            if isinstance(cell, str) and "As of" in cell:
                return extract_as_of_text(cell)
    return None


def _normalize_label(text: object) -> str | None:
    """A header cell's label: upper-cased, underscores and runs of space collapsed."""
    if not isinstance(text, str):
        return None
    label = " ".join(text.split()).replace("_", " ").strip().upper()
    return label or None


def _identity_cell(value: object) -> str:
    """An identity cell's text. Statewide and ALL -- the SBE's two spellings of "the
    whole geography" -- collapse to nothing, so a row reads as county-plus-no-district
    or district-plus-no-county."""
    if value in (None, ""):
        return ""
    text = str(value).strip()
    return "" if text.upper() in ("STATEWIDE", "ALL") else text


def _sent_section(
    labels: list[str | None], measures: tuple[str, ...] = SENT_MEASURES
) -> dict[int, tuple[str, object]]:
    """One block's column map. Unknown labels (notes, headings) are ignored; the
    left-to-count label maps only where the caller asks for its measure."""
    mapping: dict[int, tuple[str, object]] = {}
    for index, label in enumerate(labels):
        if label is None:
            continue
        if label in SENT_IDENTITY_CELLS:
            mapping[index] = ("id", SENT_IDENTITY_CELLS[label])
        elif label in SENT_MEASURE_CELLS and SENT_MEASURE_CELLS[label][1] in measures:
            mapping[index] = ("cell", SENT_MEASURE_CELLS[label])
        elif "left-to-count" in measures and label in SENT_LEFT_TO_COUNT_CELLS:
            mapping[index] = ("cell", SENT_LEFT_TO_COUNT_CELLS["LEFT TO COUNT"])
    return mapping


def _sent_add(target: dict[tuple[str, str], int], cells: dict[tuple[str, str], int]) -> None:
    for cell, value in cells.items():
        target[cell] = target.get(cell, 0) + value


def _sent_text(value: object) -> str:
    return "not printed" if value is None else str(value)


def _sent_check(
    sheet: str,
    index: int,
    label: str,
    expected: dict[tuple[str, str], int],
    printed: dict[tuple[str, str], int | None],
) -> None:
    """One printed total row against the rows it is meant to close."""
    for cell, value in expected.items():
        if printed.get(cell, "not printed") != value:
            raise TurnoutParseError(
                f"{sheet} row {index}: the printed {label} says {cell[0]} {cell[1]} "
                f"{_sent_text(printed.get(cell))}, but the rows it closes sum to {value}"
            )
    for cell, value in printed.items():
        if (cell not in expected or not expected[cell]) and value not in (None, 0):
            raise TurnoutParseError(
                f"{sheet} row {index}: the printed {label} has a {cell[0]} {cell[1]} column "
                f"({_sent_text(value)}) the rows it closes do not"
            )


def _sent_sheet_rows(
    sheet: str,
    rows: list[list],
    election: str,
    family: str,
    geography: str,
    as_of: str | None,
    seen: set[tuple[str, str, str]],
    measures: tuple[str, ...] = SENT_MEASURES,
) -> list[dict]:
    """All the data rows of one sheet, reconciled against the sheet's printed totals.

    A printed total announces itself in an identity cell. A plain "Total", or a
    "Something Total" in the county or district cell, closes the rows printed above it.
    A category's "X Total" row closes everything the category has accumulated at county
    grain. A "Grand Total" row must add up to the printed category totals. Rows that
    carry both a county and a district (a district's county detail, and the district's
    own aggregate row printed under it) are checked but never published.
    """
    published: list[dict] = []
    mapping: dict[int, tuple[str, object]] | None = None
    run: list[dict[tuple[str, str], int]] = []  # rows printed since the last total
    detail: dict[tuple[str, str], dict[tuple[str, str], int]] = {}  # (category, district) -> sums
    open_detail: set[tuple[str, str]] = set()
    category_sums: dict[str, dict[tuple[str, str], int]] = {}  # county-grain rows only
    printed_totals: dict[str, dict[tuple[str, str], int]] = {}  # "X Total" rows, for the grand
    last_category = ""

    for index, row in enumerate(rows, start=1):
        row = row or []
        labels = [_normalize_label(cell) for cell in row]
        if "CATEGORY" in labels:
            mapping = _sent_section(labels, measures)
            run = []  # a new section resets what its "Total" rows will close
            continue
        if mapping is None:
            continue

        ids = {"category": "", "county": "", "district": ""}
        cells: dict[tuple[str, str], int | None] = {}
        for position, (kind, payload) in mapping.items():
            if kind == "id":
                # identity cells keep their printed text; the ALL/Statewide collapsing
                # that a county or district cell gets happens where it is used
                ids[payload] = str(row[position]).strip() if position < len(row) else ""
                continue
            raw = row[position] if position < len(row) else None
            if raw in (None, ""):
                cells[payload] = None
                continue
            try:
                as_float = float(str(raw))
            except (TypeError, ValueError):
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {payload[0]} {payload[1]} cell is not a "
                    f"number ({raw!r})"
                ) from None
            if as_float != int(as_float):
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {payload[0]} {payload[1]} cell is not an "
                    f"integer ({raw!r})"
                )
            cells[payload] = int(as_float)
        if all(value is None for value in cells.values()):
            continue  # a heading, not a row of numbers

        total_key = next(
            (
                key
                for key in ("category", "county", "district")
                if (text := ids[key]) and (text == "Total" or text.endswith(" Total"))
            ),
            None,
        )

        if total_key:
            ids_text = ids[total_key]
            if ids_text == "Grand Total":
                if not printed_totals:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: a grand total with no category totals before it"
                    )
                expected: dict[tuple[str, str], int] = {}
                for closed in printed_totals.values():
                    _sent_add(expected, closed)
                _sent_check(sheet, index, "grand total", expected, cells)
            elif ids_text in ("Total",) or total_key != "category":
                if not run:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: the printed {ids_text or 'total'} row has no "
                        "rows above it"
                    )
                expected = {}
                for above in run:
                    _sent_add(expected, above)
                _sent_check(
                    sheet,
                    index,
                    f"{_sent_text(ids_text).strip() or 'total'} total",
                    expected,
                    cells,
                )
                run = []
            else:
                category = ids_text.removesuffix("Total").strip()
                if category not in SENT_CATEGORIES:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: unrecognized category {category!r}"
                    )
                if not category_sums.get(category):
                    raise TurnoutParseError(
                        f"{sheet} row {index}: the printed {category} total has no detail rows"
                    )
                _sent_check(sheet, index, f"{category} total", category_sums[category], cells)
                printed_totals[category] = {
                    cell: value for cell, value in cells.items() if value is not None
                }
                del category_sums[category]
            continue

        category = ids["category"] or last_category
        if not category:
            raise TurnoutParseError(f"{sheet} row {index}: no category for a data row")
        if category not in SENT_CATEGORIES:
            raise TurnoutParseError(f"{sheet} row {index}: unrecognized category {category!r}")
        district = _identity_cell(ids["district"])
        county = (
            canonical_county(_identity_cell(ids["county"])) if _identity_cell(ids["county"]) else ""
        )
        if county and county not in CANONICAL_COUNTIES:
            raise TurnoutParseError(
                f"{sheet} row {index}: unrecognized county label {ids['county']!r}"
            )
        if not county and not district:
            raise TurnoutParseError(
                f"{sheet} row {index}: a {category} row with no county or district"
            )
        printed_measures = {payload[1] for kind, payload in mapping.items() if kind != "id"}
        for measure in measures:
            if measure == "accepted" and measure not in printed_measures:
                continue  # the 2022 sheets print no accepted columns (the board added them in 2024)
            if measure == "left-to-count":
                # the left-to-count column is one count with no party breakdown; its
                # printed identity is the row's own arithmetic, not a three-way sum
                left = cells.get(("ALL", "left-to-count"))
                if left is None:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: the {category} left-to-count cell is blank"
                    )
                received_total = cells.get(("ALL", "received"))
                accepted_total = cells.get(("ALL", "accepted"))
                if None not in (received_total, accepted_total) and (
                    left != received_total - accepted_total
                ):
                    raise TurnoutParseError(
                        f"{sheet} row {index}: the {category} left-to-count cell says "
                        f"{left}, but the row's received {received_total} minus its "
                        f"accepted {accepted_total} is {received_total - accepted_total}"
                    )
                continue
            four = {party: cells.get((party, measure)) for party in ("DEM", "REP", "OTH", "ALL")}
            if any(value is None for value in four.values()):
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {category} {measure} counts are incomplete"
                )
            if four["DEM"] + four["REP"] + four["OTH"] != four["ALL"]:
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {category} {measure} counts do not add up "
                    f"({four['DEM']} + {four['REP']} + {four['OTH']} != {four['ALL']})"
                )
        if county and district:
            # A district's county detail: checked when the district's own row appears,
            # and against the category's total, but never published.
            _sent_add(detail.setdefault((category, district), {}), cells)
            open_detail.add((category, district))
            _sent_add(category_sums.setdefault(category, {}), cells)
            run.append(dict(cells))  # the district's printed total closes these
        elif county:
            if county not in CANONICAL_COUNTIES:
                raise TurnoutParseError(
                    f"{sheet} row {index}: unrecognized county label {county!r}"
                )
            identity = (category, county, district)
            if identity in seen:
                raise TurnoutParseError(
                    f"{sheet} row {index}: a {category} row for {county} appears more than once"
                )
            seen.add(identity)
            run.append(dict(cells))
            for (party, measure), value in cells.items():
                published.append(
                    {
                        "as_of": as_of or "",
                        "election": election,
                        "family": family,
                        "geography": geography,
                        "county": county,
                        "district": district,
                        "category": category,
                        "party": party,
                        "measure": measure,
                        "value": value,
                    }
                )
        else:
            if (category, district) in open_detail:
                _sent_check(
                    sheet,
                    index,
                    f"{category} {district} total",
                    detail[(category, district)],
                    cells,
                )
                del detail[(category, district)]
                open_detail.discard((category, district))
            else:
                identity = (category, "", district)
                if identity in seen:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: a {category} row for {district} appears more than once"
                    )
                seen.add(identity)
                run.append(dict(cells))
                for (party, measure), value in cells.items():
                    published.append(
                        {
                            "as_of": as_of or "",
                            "election": election,
                            "family": family,
                            "geography": geography,
                            "county": "",
                            "district": district,
                            "category": category,
                            "party": party,
                            "measure": measure,
                            "value": value,
                        }
                    )
        last_category = category

    return published


# --- the eligible-voters family (xlsx) -------------------------------------------------------
# One reader covers the county, inactive, and district files the press room publishes:
# a header row (County, an optional District column for the district files, the six
# party columns DEM..WCP, Total) read from wherever the export printed it, then rows
# until the section's next header. The district files' first section prints the district
# grain against a COUNTY cell that reads STATEWIDE; a later section re-prints the same
# population at district x county grain, checked and never published -- the way the
# sent-returned exports hand over their detail regions.

# 2024's sheet vocabulary grew by the parties Maryland added that cycle: Libertarian
# (LIB) and No Labels (NLM). WCP is the 2026 vocabulary's write-in party column.
ELIGIBLE_PARTIES = (
    "DEM",
    "REP",
    "LIB",
    "NLM",
    "GRN",
    "OTH",
    "UNA",
    "WCP",
    "BAR",
)  # BAR: Bread and Roses, on the 2022 rolls
ELIGIBLE_MEASURES = {"eligible-active": "active", "eligible-inactive": "inactive"}
ELIGIBLE_GEOGRAPHIES = ("county", "congressional", "legislative", "councilmanic")


def label_upper(text: str) -> str:
    """A district label's key for matching a file's own spellings of it (and for the
    two sections that spell 'councilmanic' differently in the live file)."""
    return " ".join(text.split()).upper()


def parse_eligible_bytes(
    data: bytes, election: str, family: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One Eligible Active/Inactive Voters workbook as long rows.

    Returns the date the file prints ('**As of June 6, 2026' under the election date in
    the live GP26 files; None when no sheet carries one) and the rows: one row per
    printed cell of the file's own grain -- county rows for the county and inactive
    files, district rows (verbatim codes, STATEWIDE county cell collapsed) for the
    district files. Blank party cells publish nothing: the export suppresses cells, and
    the legislative file's suppressed GRN cell for district 01C is a real 32 (the
    Statewide export prints it), not a zero -- so the row checks hold only over the
    cells that did print, a suppressed row staying under its printed Total. The grand
    total rows' party columns are the one printed layer this family does not reconcile:
    the live inactive file's DEM cell is 1327 under its own rows while its Total column
    and every county row add up, so the rows and the Total columns are what is enforced.
    """
    if family not in ELIGIBLE_MEASURES:
        raise TurnoutParseError(f"no eligible-voters family {family!r}")
    if geography not in ELIGIBLE_GEOGRAPHIES:
        raise TurnoutParseError(f"no eligible-voters files for geography {geography!r}")
    try:
        workbook = CalamineWorkbook.from_object(io.BytesIO(data))
    except (OSError, CalamineError) as err:
        raise TurnoutParseError(f"the eligible-voters workbook could not be read: {err}") from err
    as_of = None
    published: list[dict] = []
    seen: set[tuple[str, str]] = set()  # (party, county) or (party, district), per document
    for sheet in workbook.sheet_names:
        rows = workbook.get_sheet_by_name(sheet).to_python(skip_empty_area=False)
        if as_of is None:
            as_of = _first_snapshot_date(rows)
        published += _eligible_sheet_rows(
            sheet, rows, election, family, ELIGIBLE_MEASURES[family], geography, as_of, seen
        )
    if not published:
        raise TurnoutParseError("the eligible-voters workbook has no county or district rows")
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def _eligible_section(
    labels: list[str | None],
) -> tuple[dict[int, tuple[str, object]], int | None, int | None]:
    """One section's column map: the identity cells and the party columns.

    Returns the map and the district/county columns (None where the section has none).
    A header must carry at least three party columns, one of the two identity labels,
    and its Total column; every other label it carries fails -- a party the parser
    does not know means a file the parser should not read.
    """
    mapping: dict[int, tuple[str, object]] = {}
    district_col = county_col = None
    for index, label in enumerate(labels):
        if label is None:
            continue
        if label == "DISTRICT":
            district_col, mapping[index] = index, ("id", "district")
        elif label == "COUNTY":
            county_col, mapping[index] = index, ("id", "county")
        elif label == "TOTAL":
            mapping[index] = ("cell", "ALL")
        elif label in ELIGIBLE_PARTIES:
            mapping[index] = ("cell", label)
        else:
            raise TurnoutParseError(f"unrecognized column label {label!r} in the header row")
    if sum(1 for kind, _ in mapping.values() if kind == "cell") < 3:
        raise TurnoutParseError("a header row with fewer than three party columns")
    if district_col is None and county_col is None:
        raise TurnoutParseError("a header row with no COUNTY or DISTRICT column")
    if not any(mapping[index] == ("cell", "ALL") for index in mapping):
        raise TurnoutParseError("a header row with no Total column")
    return mapping, district_col, county_col


def _eligible_sheet_rows(
    sheet: str,
    rows: list[list],
    election: str,
    family: str,
    measure: str,
    geography: str,
    as_of: str | None,
    seen: set[tuple[str, str]],
) -> list[dict]:
    """One sheet's published rows, section by section.

    Within a section: the section's printed Total row (the label sits in the county or
    district column) must equal the rows' Total column, exactly. The district files'
    detail rows -- a district's label over its county rows -- are checked while they
    open against the district's printed grain row wherever that is on the sheet, and
    never published.
    """
    published: list[dict] = []
    mapping: dict[int, tuple[str, object]] | None = None
    district_col = county_col = None
    grain: dict[str, dict[str, int]] = {}  # upper-cased district label -> party -> printed cell
    open_group: tuple[str, str, dict[str, int], dict[str, bool]] | None = None
    section_rows: list[dict[str, int]] = []

    def close_group(index: int) -> None:
        nonlocal open_group
        if open_group is None:
            return
        label, sums, full = open_group
        open_group = None
        if (grain_row := grain.get(label_upper(label))) is None:
            raise TurnoutParseError(
                f"{sheet} row {index}: the detail rows for {label!r} have no printed "
                "district row above them"
            )
        for party, printed in grain_row.items():
            if not full.get(party) or printed is None:
                continue  # a suppressed cell on either side is not a count to compare
            if sums.get(party, 0) != printed:
                raise TurnoutParseError(
                    f"{sheet} row {index}: the detail rows sum to {sums.get(party, 0)} for "
                    f"{party}, not the printed {label}'s {printed}"
                )

    def check_row_total(index: int, county_or_district: str, cells: dict[str, int | None]) -> None:
        total = cells.get("ALL")
        printed = {party: value for party, value in cells.items() if party != "ALL"}
        if any(value is None for value in printed.values()):
            collected = sum(value for value in printed.values() if value is not None)
            if collected > total:
                raise TurnoutParseError(
                    f"{sheet} row {index}: {county_or_district}'s printed party cells sum to "
                    f"{collected}, over the printed Total {total}"
                )
            return  # the row's Total covers cells the export did not print
        collected = sum(printed.values())
        if collected != total:
            raise TurnoutParseError(
                f"{sheet} row {index}: {county_or_district}'s party cells sum to {collected}, "
                f"not the printed Total {total}"
            )

    def publish(kind_key: str, label: str, cells: dict[str, int | None]) -> None:
        county, district = (label, "") if kind_key == "county" else ("", label)
        for party, value in cells.items():
            if value is None:
                continue  # a cell the export did not print
            published.append(
                {
                    "as_of": as_of or "",
                    "election": election,
                    "family": family,
                    "geography": geography,
                    "county": county,
                    "district": district,
                    "category": "ALL",
                    "party": party,
                    "measure": measure,
                    "value": value,
                }
            )

    for index, row in enumerate(rows, start=1):
        row = row or []
        labels = [_normalize_label(cell) for cell in row]
        if sum(1 for label in labels if label and label in ELIGIBLE_PARTIES) >= 3:
            mapping, district_col, county_col = _eligible_section(labels)
            section_rows = []  # a new header closes what the last one reconciled
            continue
        if mapping is None:
            continue  # title rows, the date cell, blank lines

        cells: dict[str, int] = {}
        for index_col, (kind, key) in mapping.items():
            raw = row[index_col] if index_col < len(row) else None
            if kind == "id":
                cells[key] = raw if isinstance(raw, str) else None
            elif raw in (None, ""):
                cells[key] = None
            elif isinstance(raw, (int, float)) and raw == int(raw):
                cells[key] = int(raw)
            else:
                raise TurnoutParseError(
                    f"{sheet} row {index}: the {key} cell is not an integer ({raw!r})"
                )

        district_text = (cells["district"] or "").strip() if "district" in cells else ""
        county_text = (cells["county"] or "").strip() if "county" in cells else ""
        total_label = district_text.upper() in ("TOTAL", "TOTALS") or county_text.upper() in (
            "TOTAL",
            "TOTALS",
        )
        counts: dict[str, int | None] = {party: cells.get(party) for party in ELIGIBLE_PARTIES}
        counts["ALL"] = cells.get("ALL")
        if total_label and "ALL" in counts and counts["ALL"] is not None:
            close_group(index)
            collected = sum(one["ALL"] or 0 for one in section_rows)
            printed = counts["ALL"]
            if collected != printed:
                raise TurnoutParseError(
                    f"{sheet} row {index}: the printed Total row says {printed}, but the "
                    f"section's rows sum to {collected}"
                )
            section_rows = []
            continue
        if counts["ALL"] is None:
            if all(value is None for value in counts.values()):
                continue  # a note row under the table carries no counts
            raise TurnoutParseError(
                f"{sheet} row {index}: the Total cell is blank over printed party cells"
            )
        district = _identity_cell(district_text)
        county_text = _identity_cell(county_text)
        if county_text:
            county = canonical_county(county_text)
            if county not in CANONICAL_COUNTIES:
                raise TurnoutParseError(
                    f"{sheet} row {index}: unrecognized county label {county_text!r}"
                )
        else:
            county = ""
        if district and county:
            # the file's detail grain: same population, finer breakdown, not published
            if open_group is None or open_group[0].upper() != district.upper():
                close_group(index)
                open_group = (district, {}, {})
            label, sums, full = open_group
            for party, value in counts.items():
                if party == "ALL":
                    continue
                if value is not None:
                    sums[party] = sums.get(party, 0) + value
                full[party] = full.get(party, True) and value is not None
            open_group = (label, sums, full)
            section_rows.append(dict(counts))
        elif not district and county and open_group is not None:
            # the district's label is merged to blank on the rows after its first row:
            # the detail group continues
            label, sums, full = open_group
            for party, value in counts.items():
                if party == "ALL":
                    continue
                if value is not None:
                    sums[party] = sums.get(party, 0) + value
                full[party] = full.get(party, True) and value is not None
            open_group = (label, sums, full)
            section_rows.append(dict(counts))
        elif district:
            close_group(index)
            if geography == "county":
                section_rows.append(dict(counts))
                continue  # a district-grain row in a county file is not this file's grain
            check_row_total(index, f"district {district!r}", counts)
            grain[label_upper(district)] = {p: v for p, v in counts.items()}
            for party in ELIGIBLE_PARTIES + ("ALL",):
                if (party, district) in seen:
                    raise TurnoutParseError(
                        f"{sheet} row {index}: a {party} row for {district!r} appears more "
                        "than once"
                    )
                seen.add((party, district))
            publish("district", district, counts)
            section_rows.append(dict(counts))
        else:  # a county row (no district printed over it)
            close_group(index)
            if geography == "county":
                check_row_total(index, county, counts)
                for party in ELIGIBLE_PARTIES + ("ALL",):
                    if (party, county) in seen:
                        raise TurnoutParseError(
                            f"{sheet} row {index}: a {party} row for {county} appears more "
                            "than once"
                        )
                    seen.add((party, county))
                publish("county", county, counts)
            section_rows.append(dict(counts))
    close_group(len(rows) + 1)
    if section_rows:
        raise TurnoutParseError(
            f"{sheet}: {len(section_rows)} rows at the sheet's end have no printed Total row"
        )
    return published


# --- the GP26 PDF families -------------------------------------------------------------------
# Six of the GP26 report families ship as PDFs only: the four one-page "Official"
# sheets (the two canvass tables, the mail-in sheet and the provisional sheet, which
# share one shape -- a county column, printed count cells, and the unlabelled % cell
# right of each count it is a share of), and the eight-day early-voting and same-day
# files, one sheet per file at five grains each. The cells come through
# pdf_table_rows(), and the parsers take those rows -- lists of the strings the file
# prints -- so every parse is testable against fixtures copied from the live files.


def pdf_table_rows(path: Path) -> list[list[str]]:
    """Every page's extracted tables' rows of a PDF, flattened, cells as strings.

    natural-pdf has no error taxonomy; an unreadable page raises whatever its own
    reader raises and the callers turn that into a TurnoutParseError. Every cell that
    printed nothing reads as "", and a row of all-empty cells is dropped. The sheets'
    header lines carry inside them ("# Accepted in Full", "ADDRCHG\\nDAY1"); the
    parsers normalize them the way the workbook families do theirs.
    """
    from natural_pdf import PDF

    rows: list[list[str]] = []
    for page in PDF(str(path)).pages:
        for table in page.extract_tables():
            for row in table:
                cells = ["" if cell is None else str(cell) for cell in row]
                if any(cell.strip() for cell in cells):
                    rows.append(cells)
    return rows


def read_pdf_text(path: Path) -> str:
    """Every page's text of a PDF: the report and election dates print above its tables."""
    from natural_pdf import PDF

    return "\n".join(page.extract_text() or "" for page in PDF(str(path)).pages)


REPORT_DATE_RE = re.compile(r"Report Date:\s*(?:Updated\s*)?(\d{1,2}/\d{1,2}/\d{4})")
ELECTION_DATE_RE = re.compile(r"Election Date:\s*([A-Z][a-z]+ \d{1,2}, \d{4})")


def extract_report_date_text(text: str) -> str | None:
    """The date a "Report Date: 7/23/2026" line carries, "YYYY-MM-DD", else None.

    The four Official one-pagers print the day they were run, as month/day/year --
    a shape neither "As of" reader accepts -- and their snapshots carry no "As of" of
    their own, so this is the date the parse reads.
    """
    if not (found := REPORT_DATE_RE.search(text)):
        return None
    try:
        parsed = datetime.datetime.strptime(found.group(1), "%m/%d/%Y")
    except ValueError:
        return None
    return parsed.date().isoformat()


def extract_election_date_text(text: str) -> str | None:
    """The date an "Election Date: June 23, 2026" line carries, "YYYY-MM-DD", else None.

    The eight-day early-voting and same-day files print their election date and no
    snapshot date of their own; the eligible-actives footnote under a file's header
    ("County-Wide Eligible Active Voters are as of : June 18, 2026") is lower-case,
    which a case-sensitive "As of" match lets pass.
    """
    if not (found := ELECTION_DATE_RE.search(text)):
        return None
    try:
        parsed = datetime.datetime.strptime(found.group(1), "%B %d, %Y")
    except ValueError:
        return None
    return parsed.date().isoformat()


def pdf_snapshot_date(text: str) -> str | None:
    """A GP26 PDF's snapshot date: its Report Date when it prints one, else its "As of",
    else the Election Date the file is headed by.

    The one date the four Official sheets print is the report's own; the eight-day
    files print only their election date, which is both the period they cover and the
    only snapshot they carry.
    """
    return (
        extract_report_date_text(text)
        or extract_as_of_text(text)
        or extract_election_date_text(text)
    )


ELIGIBLE_AS_OF_RE = re.compile(
    r"Eligible Active Voters are as of\s*:?\s*([A-Z][a-z]+ \d{1,2}, \d{4})"
)


def extract_eligible_as_of_text(text: str) -> str | None:
    """The eight-day files' eligible-actives footnote date ("County-Wide Eligible Active
    Voters are as of : October 23, 2026"), "YYYY-MM-DD", else None."""
    if not (found := ELIGIBLE_AS_OF_RE.search(text)):
        return None
    try:
        parsed = datetime.datetime.strptime(found.group(1), "%B %d, %Y")
    except ValueError:
        return None
    return parsed.date().isoformat()


def eight_day_snapshot_date(text: str, election: str) -> str | None:
    """An eight-day (early-voting or same-day) file's snapshot date.

    While the election is in flight the board re-posts the same files every night, each
    headed by the same election date, so a campaign snapshot is dated by its
    eligible-actives footnote instead: the board moves it to the last early-voting day
    the file counts. An election tracked so (early_voting_start set: GG26) keeps that rule
    once certified, so a re-parse names its nightly snapshots as they were archived. An
    election certified before it was tracked keeps its election date (the rule its
    archived snapshots were named by)."""
    config = ELECTIONS.get(election)
    if config is not None and (not config.certified or config.early_voting_start):
        if found := extract_eligible_as_of_text(text):
            return found
    return pdf_snapshot_date(text)


def _pdf_number(where: str, measure: str, cell: str) -> int:
    """One printed count cell as an integer: the counts print with or without commas."""
    text = (cell or "").strip()
    if not text:
        raise TurnoutParseError(f"{where}: the {measure} cell is blank")
    if re.fullmatch(r"[\d,]+(\s+[\d,]+)+", text):
        # a long figure the PDF wrapped inside its cell ("1,046,15\n3"): the sheet's own row
        # arithmetic still has to close over the joined number
        text = re.sub(r"\s+", "", text)
    try:
        return int(text.replace(",", ""))
    except ValueError:
        raise TurnoutParseError(f"{where}: the {measure} cell is not a number ({cell!r})") from None


def _pdf_share(where: str, measure: str, cell: str) -> float | None:
    """One printed share cell as a fraction ("60.99%" -> 0.6099), None when not printed."""
    text = (cell or "").strip()
    if not text:
        return None
    try:
        return float(text.rstrip("%")) / 100.0
    except ValueError:
        raise TurnoutParseError(
            f"{where}: the {measure} share cell is not a percentage ({cell!r})"
        ) from None


def share_matches(count: int, denom: int, printed: float, tolerance: float = 0.01) -> bool:
    """Whether a printed share equals count over denom, within the tolerance.

    The printed shares are percentages read as fractions, so the tolerance is a
    percentage point: it leaves room for the two printings' rounding (the live GP26
    shares sit within 0.0005 of count/total) but not for a count over the wrong
    denominator.
    """
    if denom == 0:
        return printed == 0
    return abs(printed - count / denom) <= tolerance


# The county cell of the four sheets' own state rows ("Statewide" in the two canvass
# sheets and the mail-in sheet, "State Totals" in the provisional sheet).
PDF_STATE_CELLS = frozenset({"STATEWIDE", "STATE TOTALS"})


class PrintedSheet:
    """One printed sheet's columns: the labelled counts and what its shares are of.

    The SBE prints a count cell, then the labelless % cell that belongs to it, so every
    count's share column is the count column's own right neighbor unless another count
    sits there. The "modes" counts make up the base count -- a canvass row's modes sum
    to its printed total, a mail-in row's accepted and rejected sum to its received --
    and the printed shares are checked against the count over the measure named here.
    """

    def __init__(
        self,
        cells: dict[str, str],
        base: str,
        modes: tuple[str, ...],
        share_of: dict[str, str],
    ) -> None:
        self.cells = cells
        self.base = base
        self.modes = modes
        self.share_of = share_of

    def section(self, where: str, labels: list[str]) -> tuple[int, dict[int, str], dict[int, str]]:
        """One header row's county column, count columns, and share columns.

        Every non-empty label must be one the sheet prints: a renamed column is a sheet
        the parser should not read, not a column to skip.
        """
        county_col: int | None = None
        counts: dict[int, str] = {}
        for index, label in enumerate(labels):
            if not label:
                continue
            if label == "COUNTY":
                county_col = index
                continue
            if label not in self.cells:
                raise TurnoutParseError(f"{where}: unrecognized column label {label!r}")
            if self.cells[label] in counts.values():
                # an old and a new spelling of one measure would overwrite each other
                raise TurnoutParseError(
                    f"{where}: the header prints more than one column for {self.cells[label]}"
                )
            counts[index] = self.cells[label]
        if county_col is None or not counts:
            raise TurnoutParseError(
                f"{where}: a header row with no county column or no count column"
            )
        shares = {
            index + 1: measure for index, measure in counts.items() if index + 1 not in counts
        }
        return county_col, counts, shares

    def cells_of(
        self, where: str, counts: dict[int, str], shares: dict[int, str], row: list[str]
    ) -> tuple[dict[str, int], dict[str, float]]:
        """One row's printed counts as integers and its printed shares as fractions."""
        printed = {
            measure: _pdf_number(where, measure, row[index] if index < len(row) else "")
            for index, measure in counts.items()
        }
        printed_shares: dict[str, float] = {}
        for index, measure in shares.items():
            found = _pdf_share(where, measure, row[index] if index < len(row) else "")
            if found is not None:
                printed_shares[measure] = found
        return printed, printed_shares


CANVASS_SHEET = PrintedSheet(
    cells={
        "EARLY VOTING": "early-voting",
        "ELECTION DAY": "election-day",
        "VOTE BY MAIL": "vote-by-mail",
        "PROVISIONAL": "provisional",
        "TOTAL": "total",
        # the 2018 prints' names for the same two modes
        "POLLING PLACE (ELECTION DAY)": "election-day",
        "ABSENTEE": "vote-by-mail",
    },
    base="total",
    modes=("early-voting", "election-day", "vote-by-mail", "provisional"),
    share_of={
        "early-voting": "total",
        "election-day": "total",
        "vote-by-mail": "total",
        "provisional": "total",
    },
)


# Rows of the certified one-page reports whose printed modes do not sum to the printed
# total, or whose printed share is not the count over its base: the board's own prints
# (2022 and 2024 certified PDFs), each checked against its archived file's text layer.
# The row publishes as printed. The key is (election, family, the row's county label, the
# modes' sum or the printed share in basis points, the printed base count or measure);
# a different mismatch outside this registry still fails.
_TALLIED_PRINT_ERRORS: set[tuple[str, str, str, int, int]] = {
    ("PP24", "county-canvass", "Cecil", 19214, 19216),
    ("PP24", "county-canvass", "Frederick", 50506, 50503),
    ("PP24", "county-canvass", "Howard", 65118, 65119),
    ("PP24", "county-canvass", "Prince George's", 137712, 137713),
    ("PP24", "county-canvass", "St. Mary's", 19775, 19774),
    ("PP24", "votes-accepted", "Baltimore County", 135794, 135795),
    ("PP24", "votes-accepted", "Carroll", 30965, 30966),
    ("PP24", "votes-accepted", "Cecil", 18773, 18772),
    ("PP24", "votes-accepted", "Frederick", 50390, 50391),
    ("PP24", "votes-accepted", "Howard", 64625, 64624),
    ("PP24", "votes-accepted", "Montgomery", 171706, 171704),
    ("PP24", "votes-accepted", "Prince George's", 135453, 135454),
    ("PP24", "votes-accepted", "Queen Anne's", 9556, 9557),
    ("PP24", "votes-accepted", "Talbot", 7928, 7929),
    ("PP24", "votes-accepted", "Washington", 24497, 24495),
    ("PP24", "mail-voting", "Calvert", 7056, 7055),
    ("PP24", "mail-voting", "Carroll", 10311, 10312),
    ("PP24", "mail-voting", "Cecil", 4838, 4836),
    ("PP24", "mail-voting", "Garrett", 1435, 1436),
    ("PP24", "mail-voting", "Harford", 13425, 13424),
    ("PP24", "mail-voting", "Kent", 1389, 1390),
    ("PP24", "mail-voting", "Prince George's", 54006, 54005),
    ("PP24", "mail-voting", "Queen Anne's", 2778, 2779),
    ("PP24", "mail-voting", "Talbot", 2960, 2961),
    ("PP24", "provisional", "Baltimore County", 4518, 4517),
    ("PP24", "provisional", "Montgomery", 6562, 6563),
    # PP16's absentee sheet prints Montgomery's 19,037 accepted and 459 rejected against
    # 19,497 received, and carries the slip into its Statewide row
    ("PP16", "mail-voting", "Montgomery", 19496, 19497),
    ("PP16", "mail-voting", "Statewide", 60447, 60448),
    # the 2012 and 2014 primaries' absentee sheets' accepted and rejected miss their received by one to
    # three ballots in these rows, each carried into the Statewide row
    ("GP14", "mail-voting", "Anne Arundel", 1741, 1744),
    ("GP14", "mail-voting", "Baltimore County", 2928, 2926),
    ("GP14", "mail-voting", "Frederick", 946, 945),
    ("GP14", "mail-voting", "Montgomery", 5702, 5699),
    ("GP14", "mail-voting", "Statewide", 22442, 22439),
    ("PP12", "mail-voting", "Anne Arundel", 1389, 1388),
    ("PP12", "mail-voting", "Statewide", 19761, 19760),
}
_TALLIED_SHARE_PRINT_ERRORS: set[tuple[str, str, str, str, int]] = {
    # GP22's provisional sheet prints Talbot's three shares (57.6%, 1.2%, 41.2%) over a base its
    # own counts (114, 3 and 106 of 223) do not make; the counts themselves add up
    ("GP22", "provisional", "Talbot", "accepted-in-full", 5760),
    ("GP22", "provisional", "Talbot", "accepted-in-part", 120),
    ("GP22", "provisional", "Talbot", "rejected", 4120),
}


def _tallied_check(
    where: str,
    county: str,
    cells: dict[str, int],
    shares: dict[str, float],
    sheet: PrintedSheet,
    election: str = "",
    family: str = "",
) -> None:
    """One row's own arithmetic: its modes sum to its base count, and every printed share
    is that count over the base's measure."""
    modes_sum = sum(cells[measure] for measure in sheet.modes)
    if (
        modes_sum != cells[sheet.base]
        and (
            election,
            family,
            county,
            modes_sum,
            cells[sheet.base],
        )
        not in _TALLIED_PRINT_ERRORS
    ):
        raise TurnoutParseError(
            f"{where}: {county}'s counts do not add up ({modes_sum} != {cells[sheet.base]})"
        )
    for measure, printed in shares.items():
        base = sheet.share_of[measure]
        if (
            not share_matches(cells[measure], cells[base], printed)
            and (
                election,
                family,
                county,
                measure,
                round(printed * 10000),
            )
            not in _TALLIED_SHARE_PRINT_ERRORS
        ):
            raise TurnoutParseError(
                f"{where}: the printed {measure} share is not {cells[measure]} of "
                f"{cells[base]} ({printed:.2%} printed)"
            )


def _tallied_rows(
    family: str,
    rows: list[tuple[int, list[str]]],
    election: str,
    geography: str,
    as_of: str | None,
    sheet: PrintedSheet,
) -> tuple[dict[str, int] | None, list[dict]]:
    """One sheet's county rows, read against its own header, with the file's own checks.

    Every county row publishes one value per printed count, and the row's base count
    must equal the sum of its modes; the state row is checked against the counties'
    column sums and not published -- nothing is returned until the sheet adds up.
    """
    county_col: int | None = None
    if geography != "county":
        raise TurnoutParseError(f"no {family} files for geography {geography!r}")
    counts: dict[int, str] = {}
    shares: dict[int, str] = {}
    sums: dict[str, int] = {}
    seen: set[str] = set()
    published: list[dict] = []
    state_cells: dict[str, int] | None = None
    for index, row in rows:
        where = f"{family} row {index}"
        labels = [_normalize_label(cell) for cell in row]
        if "COUNTY" in labels:
            county_col, counts, shares = sheet.section(where, labels)
            sums = {}
            continue
        if county_col is None:
            continue  # title and date lines print before any table
        county_text = str(row[county_col] if county_col < len(row) else "").strip()
        if county_text.upper() in PDF_STATE_CELLS:
            printed, printed_shares = sheet.cells_of(where, counts, shares, row)
            _tallied_check(where, county_text, printed, printed_shares, sheet, election, family)
            if not sums:
                raise TurnoutParseError(
                    f"{where}: the printed {county_text} row has no county rows above it"
                )
            for measure, value in printed.items():
                collected = sums.get(measure, 0)
                if collected != value:
                    raise TurnoutParseError(
                        f"{where}: the counties' {measure} counts sum to {collected}, not "
                        f"the printed {county_text} total {value}"
                    )
            state_cells = dict(printed)
            sums = {}
            continue
        if state_cells is not None:
            raise TurnoutParseError(f"{where}: a county row after the sheet's printed state row")
        if not county_text:
            raise TurnoutParseError(f"{where}: a row of counts with no county")
        county = canonical_county(county_text)
        if county not in CANONICAL_COUNTIES:
            raise TurnoutParseError(f"{where}: unrecognized county label {county_text!r}")
        if county in seen:
            raise TurnoutParseError(f"{where}: a county row for {county} appears more than once")
        seen.add(county)
        printed, printed_shares = sheet.cells_of(where, counts, shares, row)
        _tallied_check(where, county, printed, printed_shares, sheet, election, family)
        for measure, value in printed.items():
            sums[measure] = sums.get(measure, 0) + value
        published += _county_rows(county, printed, election, family, geography, as_of)
    if state_cells is None:
        raise TurnoutParseError(
            f"{family}: the county rows have no printed Statewide row to reconcile them"
        )
    return state_cells, published


def _county_rows(
    county: str,
    printed: dict[str, int],
    election: str,
    family: str,
    geography: str,
    as_of: str | None,
    district: str = "",
    party: str = "ALL",
) -> list[dict]:
    """One printed row set as TURNOUT_COLUMNS long rows, category always ALL."""
    return [
        {
            "as_of": as_of or "",
            "election": election,
            "family": family,
            "geography": geography,
            "county": county,
            "district": district,
            "category": "ALL",
            "party": party,
            "measure": measure,
            "value": value,
        }
        for measure, value in printed.items()
    ]


def parse_county_canvass_rows(
    rows: list[list[str]],
    election: str,
    geography: str = "county",
    as_of: str | None = None,
) -> tuple[str | None, pl.DataFrame]:
    """One Official County and Canvass PDF's table rows as long rows.

    Returns the snapshot date passed in (the report's own date, read from the file's
    text by the pdf wrapper) and the rows: one per county and printed measure -- the
    four canvass modes plus the county's total, the official-turnout measures' shared
    vocabulary. The published shares stay out of the frame; the printed Statewide row
    is the counties' own sums and not a row of them.
    """
    _, published = _tallied_rows(
        "county-canvass",
        list(enumerate(rows, start=1)),
        election,
        geography,
        as_of,
        CANVASS_SHEET,
    )
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_county_canvass_pdf(
    path: Path, election: str, geography: str = "county"
) -> tuple[str | None, pl.DataFrame]:
    """One Official County and Canvass PDF, table rows first, its date from its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the county-canvass PDF ({err})") from err
    return parse_county_canvass_rows(rows, election, geography, as_of=pdf_snapshot_date(text))


def parse_votes_accepted_rows(
    rows: list[list[str]],
    election: str,
    geography: str = "county",
    as_of: str | None = None,
) -> tuple[str | None, pl.DataFrame]:
    """One Official Votes Accepted by County and Canvass PDF's table rows as long rows.

    The canvass sheet's shape at its "Total Votes Counted" table: the same columns as
    the county canvass, the same five measures, and the same checks against itself --
    each county's modes must sum to its printed total (which this sheet prints with or
    without a comma), the printed shares must still be their counts over the row's
    total, and the printed Statewide row must be the counties' sums.
    """
    _, published = _tallied_rows(
        "votes-accepted",
        list(enumerate(rows, start=1)),
        election,
        geography,
        as_of,
        CANVASS_SHEET,
    )
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_votes_accepted_pdf(
    path: Path, election: str, geography: str = "county"
) -> tuple[str | None, pl.DataFrame]:
    """One Official Votes Accepted by County and Canvass PDF, rows first, its date from
    its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the votes-accepted PDF ({err})") from err
    return parse_votes_accepted_rows(rows, election, geography, as_of=pdf_snapshot_date(text))


# The rejection-reason tables ("Reasons for Rejecting Mail-In Ballots",
# "Reasons for Rejecting Provisional Ballots") print no header of their own: each row
# is the reason's text, its count, and its share of the sheet's rejected ballots.

REASON_TOTAL_CELLS = frozenset({"TOTAL", "GRAND TOTAL"})


def _reason_text(text: str) -> str:
    """A reason's text as the file prints it, the extraction's line wrap collapsed.

    The live file wraps a long reason ("Identification was received but did not
    satisfy the identification requirements") inside its cell; the wrap is an
    artifact of the print, and the published reason is one line of the printed text.
    """
    return " ".join((text or "").split())


def _rejection_rows(
    family: str,
    indexed_rows: list[tuple[int, list[str]]],
    rejected_total: int,
    election: str,
    geography: str,
    as_of: str | None,
) -> list[dict]:
    """One rejection-reason table as long rows.

    The reasons are the sheet's own printed breakdown of its rejected ballots, so
    their counts must sum to the printed rejected total the county table carries: the
    table's printed Total row (checked against the reasons' sum and against that
    printed rejected count) is not itself published. Every printed share must be its
    reason's count over the sheet's rejected count, and a printed reason publishes a
    row of its own -- county and district empty, category the reason's text -- so the
    breakdown reads off the state's rejected cell.
    """
    published: list[dict] = []
    collected = 0
    for index, row in indexed_rows:
        where = f"{family} row {index}"
        label = str(row[0]).strip() if row else ""
        count = _pdf_number(where, "rejected", row[1] if len(row) > 1 else "")
        if label.upper() in REASON_TOTAL_CELLS:
            if collected != count:
                raise TurnoutParseError(
                    f"{where}: the printed reasons total says {count}, but the reasons "
                    f"above it sum to {collected}"
                )
            if count != rejected_total:
                raise TurnoutParseError(
                    f"{where}: the printed reasons total says {count}, not the sheet's "
                    f"printed rejected count {rejected_total}"
                )
            continue
        reason = _reason_text(label)
        if not reason:
            raise TurnoutParseError(f"{where}: a rejection row with no printed reason")
        share = _pdf_share(where, "rejected", row[2] if len(row) > 2 else "")
        if share is not None and not share_matches(count, rejected_total, share):
            raise TurnoutParseError(
                f"{where}: the printed share of the {reason!r} reasons is not "
                f"{count} of {rejected_total} ({share:.2%} printed)"
            )
        collected += count
        published.append(
            {
                "as_of": as_of or "",
                "election": election,
                "family": family,
                "geography": geography,
                "county": "",
                "district": "",
                "category": reason,
                "party": "ALL",
                "measure": "rejected",
                "value": count,
            }
        )
    if collected != rejected_total:
        raise TurnoutParseError(
            f"{family}: the printed rejection reasons sum to {collected}, not the "
            f"sheet's printed rejected count {rejected_total}"
        )
    return published


def _split_reason_table(
    rows: list[list[str]],
) -> tuple[list[tuple[int, list[str]]], list[tuple[int, list[str]]]]:
    """A sheet's two tables, told apart by their printed widths.

    The county tables print eight cells (the county and every count with its share);
    the reason tables print three (the reason, its count, its share). A row of some
    other width is a sheet the parser cannot read, not one to skip.
    """
    county_rows: list[tuple[int, list[str]]] = []
    reason_rows: list[tuple[int, list[str]]] = []
    for index, row in enumerate(rows, start=1):
        if len(row) > 3:
            county_rows.append((index, row))
        else:
            reason_rows.append((index, row))
    return county_rows, reason_rows


MAIL_VOTING_SHEET = PrintedSheet(
    cells={
        "BALLOTS SENT": "sent",
        "BALLOTS RECEIVED": "received",
        "BALLOTS ACCEPTED": "accepted",
        "BALLOTS REJECTED": "rejected",
    },
    base="received",
    modes=("accepted", "rejected"),
    share_of={"received": "sent", "accepted": "received", "rejected": "received"},
)


def parse_mail_voting_rows(
    rows: list[list[str]],
    election: str,
    geography: str = "county",
    as_of: str | None = None,
) -> tuple[str | None, pl.DataFrame]:
    """One Official Mail-In Voting PDF's two tables as long rows.

    The county table's rows publish the sent, received, accepted and rejected counts
    of each county's mail-in ballots: a county's accepted and rejected must sum to its
    received, and the printed shares are the counts over the bases the file chooses
    (received over sent, accepted and rejected over received). The state row is the
    counties' sums, checked and not published. The reasons table (the state's rejected
    ballots broken down by the rejection reasons) publishes one row per printed
    reason, category the reason as printed; its counts must sum to the state's
    rejected cell.
    """
    county_rows, reason_rows = _split_reason_table(rows)
    state_rows, published = _tallied_rows(
        "mail-voting", county_rows, election, geography, as_of, MAIL_VOTING_SHEET
    )
    rejected_total = (state_rows or {}).get("rejected", 0)
    if rejected_total and not reason_rows:
        raise TurnoutParseError(
            "mail-voting: the sheet's rejected ballots have no printed reason table"
        )
    published += _rejection_rows(
        "mail-voting", reason_rows, rejected_total, election, geography, as_of
    )
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_mail_voting_pdf(
    path: Path, election: str, geography: str = "county"
) -> tuple[str | None, pl.DataFrame]:
    """One Official Mail-In Voting PDF, table rows first, its date from its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the mail-voting PDF ({err})") from err
    return parse_mail_voting_rows(rows, election, geography, as_of=pdf_snapshot_date(text))


# Provisional: the same two-table sheet, at a county table whose columns are the
# ballots cast and the three dispositions (their shares all cast ballots).
PROVISIONAL_SHEET = PrintedSheet(
    cells={
        "PROVISIONAL BALLOTS CAST": "cast",
        "PROVISIONAL": "cast",  # PG20's sheet heads the column "Provisional" alone
        "# ACCEPTED IN FULL": "accepted-in-full",
        "# ACCEPTED IN PART": "accepted-in-part",
        "# REJECTED": "rejected",
    },
    base="cast",
    modes=("accepted-in-full", "accepted-in-part", "rejected"),
    share_of={
        "accepted-in-full": "cast",
        "accepted-in-part": "cast",
        "rejected": "cast",
    },
)


def parse_provisional_rows(
    rows: list[list[str]],
    election: str,
    geography: str = "county",
    as_of: str | None = None,
) -> tuple[str | None, pl.DataFrame]:
    """One Official Provisional Voting PDF's two tables as long rows.

    The county table's rows publish the ballots cast and the three dispositions --
    accepted in full, accepted in part, rejected -- whose counts must sum to the row's
    cast cell, with the printed shares checked at the same cast cell (the file prints
    them at one decimal). The state row, printed as "State Totals", is the counties'
    sums, checked and not published. The reasons table is the state's rejected
    provisional ballots by their printed reason codes, published like the mail-in
    sheet's: one row per reason, category the code as printed, their counts summing to
    the sheet's rejected cell.
    """
    county_rows, reason_rows = _split_reason_table(rows)
    state_rows, published = _tallied_rows(
        "provisional", county_rows, election, geography, as_of, PROVISIONAL_SHEET
    )
    rejected_total = (state_rows or {}).get("rejected", 0)
    if rejected_total and not reason_rows:
        raise TurnoutParseError(
            "provisional: the sheet's rejected ballots have no printed reason table"
        )
    published += _rejection_rows(
        "provisional", reason_rows, rejected_total, election, geography, as_of
    )
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_provisional_pdf(
    path: Path, election: str, geography: str = "county"
) -> tuple[str | None, pl.DataFrame]:
    """One Official Provisional Voting PDF, table rows first, its date from its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the provisional PDF ({err})") from err
    return parse_provisional_rows(rows, election, geography, as_of=pdf_snapshot_date(text))


# --- the eight-day early-voting and same-day files (PDF) -------------------------------------
# One printed sheet of eight days at five grains each: a county's rows at the county
# grain, a county x party block (a PARTY CODE column, each county closed by a TOTAL
# row) at the county-party grain, a county x district table at the three district
# grains, and the county's early-voting centers at the location grain. The same-day
# files print every day twice -- NEW registrations and ADDRCHG (registered voters with
# an address change) -- plus three totals of their own.
#
# The grains' county cells print on a block's first row (and again after a page break)
# and stay empty on the rows after it, so a block's county is its own cell or its
# inherited one. The published rows are the printed detail rows and nothing else: the
# rollups (a block's TOTAL row, a district file's county "Total" row, a sheet's
# Statewide row) are reconciled against the rows they close, but the frame only ever
# publishes one grain.

DAILY_GEOGRAPHIES = (
    "county",
    "county-party",
    "congressional",
    "legislative",
    "councilmanic",
    "location",
)

# The county slot's own spellings of "the whole state".
DAILY_STATE_CELLS = frozenset({"TOTAL", "GRAND TOTAL"})

# A rollup row's label in the party column (a county block's TOTAL row) and in the
# district or location column (a district file's county "Total" row).
DAILY_ROLLUP_CELLS = frozenset({"TOTAL", "GRAND TOTAL"})

DAILY_IDENTITY_CELLS = {
    "COUNTY": "county",
    "COUNTYNAME": "county",
    "PARTYCODE": "party",
    "CONGRESSIONALDISTRICT": "district",
    "LEGISLATIVEDISTRICT": "district",
    "COUNCILMANICDISTRICT": "district",
    "COUNCILMANIACDISTRICT": "district",
    # the 2022 and 2024-primary same-day sheets print "... DISTRICT CODE", the
    # congressional one misspelled as published
    "CONGRESSIONALDISTTICTCODE": "district",
    "CONGRESSIONALDISTRICTCODE": "district",
    "LEGISLATIVEDISTRICTCODE": "district",
    "LOCATIONNAME": "district",
}

EARLY_VOTING_LABEL_CELLS = {
    **DAILY_IDENTITY_CELLS,
    **{f"DAY{day}": f"day-{day}" for day in range(1, 9)},
    "TOTAL": "total",
    "ELIGIBLEACTIVES": "eligible",
}

# The same-day measures, the family's own printed vocabulary: every printed column
# names its population -- the NEW registrations and the ADDRCHG (registered voters
# with an address change) per day, the election day's NEW registrations ("NEW ED"),
# and the three printed totals.
SAME_DAY_LABEL_CELLS = {
    **DAILY_IDENTITY_CELLS,
    **{f"NEWDAY{day}": f"new-day-{day}" for day in range(1, 9)},
    **{f"ADDRCHGDAY{day}": f"addrchg-day-{day}" for day in range(1, 9)},
    "NEWED": "new-election-day",
    "NEWTOTAL": "new-total",
    "ADDRCHGTOTAL": "addrchg-total",
    "TOTAL": "total",
}

EARLY_VOTING_MEASURES = (*(f"day-{n}" for n in range(1, 9)), "total", "eligible")
SAME_DAY_MEASURES = (
    *(f"new-day-{n}" for n in range(1, 9)),
    *(f"addrchg-day-{n}" for n in range(1, 9)),
    "new-election-day",
    "new-total",
    "addrchg-total",
    "total",
)


def _label_key(label: str) -> str:
    """A header label's key, spelling out what the print's own spacing carries apart.

    The "%" of a share cell stays in the key: "%Day5" and "DAY5" print as two different
    columns and only one of them is a count.
    """
    return re.sub(r"[^A-Z0-9%]+", "", label.upper())


def _daily_section(
    where: str,
    labels: list[str],
    geography: str,
    label_cells: dict[str, str],
    expected: tuple[str, ...],
) -> dict[int, str]:
    """One daily sheet's header row: its identity columns and its count columns.

    The identity columns are the geography's own: the county files print none but the
    county, the county-party file adds a PARTY CODE, and the district and location
    files print a district (or location) column instead of a party one. Every label
    the file prints must be one of these, or one of the share cells ("%Day1", "%
    Total"), which are accepted and not read -- these files' printed shares are parts
    of their own eligible denominators per grain and do not reconcile with their rows
    -- and every measure the family counts must sit in the map: a header that lost a
    day's column is a sheet the parser cannot read.
    """
    mapped: dict[int, str] = {}
    identity: set[str] = set()
    for index, label in enumerate(labels):
        if not label:
            continue
        key = _label_key(label)
        if key.startswith("%"):
            # a day share cell ("%DAY1", "% Day4") or the total's ("%Total")
            if re.fullmatch(r"%DAY[1-8]", key) or key in ("%TOTAL", "%NEWTOTAL", "%ADDRCHGTOTAL"):
                continue
            raise TurnoutParseError(f"{where}: unrecognized column label {label!r}")
        if key not in label_cells:
            raise TurnoutParseError(f"{where}: unrecognized column label {label!r}")
        mapped[index] = label_cells[key]
        if key in DAILY_IDENTITY_CELLS:
            identity.add(DAILY_IDENTITY_CELLS[key])
    if "county" not in identity:
        raise TurnoutParseError(f"{where}: a header row with no county column")
    party = "party" in identity
    district = "district" in identity
    if geography == "county":
        if party or district:
            raise TurnoutParseError(
                f"{where}: no county file prints a {'PARTY CODE' if party else 'district'} column"
            )
    elif geography == "county-party":
        if district:
            raise TurnoutParseError(f"{where}: no county-party file prints a district column")
        if not party:
            raise TurnoutParseError(f"{where}: a county-party header row with no PARTY CODE")
    else:  # the district and location geographies
        if party:
            raise TurnoutParseError(f"{where}: no district file prints a PARTY CODE column")
        if not district:
            raise TurnoutParseError(f"{where}: a district header row with no district column")
    counted = set(mapped.values())
    if missing := [measure for measure in expected if measure not in counted]:
        raise TurnoutParseError(f"{where}: a header row without the {missing[0]} column")
    return mapped


def _daily_rollup(
    where: str,
    label: str,
    printed: dict[str, int],
    sums: dict[str, int],
    noun: str,
) -> None:
    """One printed rollup row against the rows it closes, per column."""
    if not sums:
        raise TurnoutParseError(f"{where}: the printed {label} row has no {noun} rows above it")
    for measure, value in printed.items():
        collected = sums.get(measure, 0)
        if collected != value:
            raise TurnoutParseError(
                f"{where}: the printed {label} says the {measure} count is {value}, but "
                f"its {noun} rows sum to {collected}"
            )


def _daily_rows(
    family: str,
    indexed_rows: list[tuple[int, list[str]]],
    election: str,
    geography: str,
    as_of: str | None,
    label_cells: dict[str, str],
    expected: tuple[str, ...],
    check_row: Callable[[str, str, dict[str, int]], None],
) -> tuple[dict[str, int] | None, list[dict]]:
    """One sheet's rows at its own grain, with the file's own checks.

    A row's county is its own cell, or the county the sheet was already printing (the
    county cell stays empty on the rows after a block's first row, and re-prints on a
    block's first row after a page break). A row's counts are published at the file's
    grain -- party by party at the county-party grain, district by district -- while
    the rollups the sheet prints (a county block's TOTAL row, a district file's county
    "Total" row, the sheet's own Statewide row) are reconciled against the rows above
    them and not published. Nothing is returned until the printed totals agree.
    """
    if geography not in DAILY_GEOGRAPHIES:
        raise TurnoutParseError(f"no {family} files for geography {geography!r}")
    mapping: dict[int, str] | None = None
    county = ""
    county_sums: dict[str, dict[str, int]] = {}
    state_sums: dict[str, int] = {}
    seen: set[tuple[str, str, str]] = set()
    published: list[dict] = []
    state_cells: dict[str, int] | None = None
    for index, row in indexed_rows:
        where = f"{family} row {index}"
        labels = [_normalize_label(cell) for cell in row]
        if {_label_key(label) for label in labels if label} & {"COUNTY", "COUNTYNAME"}:
            # the sheet's header re-prints on every page of a multi-page file: the
            # columns are re-read, the county region starts over, and the rows the
            # pages below it carry keep accumulating into their rollups
            mapping = _daily_section(where, labels, geography, label_cells, expected)
            county = ""
            continue
        if mapping is None:
            continue  # title rows, the date cell, and the footnotes print above
        raw = {slot: (row[index] if index < len(row) else "") for index, slot in mapping.items()}
        county_cell = str(raw.get("county") or "").strip()
        printed = _daily_counts(where, raw)
        if county_cell.upper() in DAILY_STATE_CELLS:
            # the sheet's own state row: the counties' sums, checked and not published
            check_row(where, county_cell.title(), printed)
            _daily_rollup(where, county_cell.title(), printed, state_sums, "county")
            state_cells = dict(printed)
            state_sums = {}
            continue
        county = canonical_county(county_cell or county)
        if county not in CANONICAL_COUNTIES:
            raise TurnoutParseError(f"{where}: unrecognized county label {county_cell or county!r}")
        rollup: str | None = None
        party_cell = district_cell = ""
        for slot, kind in (("party", "party"), ("district", "district")):
            if slot not in raw:
                continue
            cell = " ".join(str(raw[slot] or "").split())
            if cell.upper() in DAILY_ROLLUP_CELLS:
                rollup = kind
                break
            if kind == "party":
                party_cell = cell
            else:
                district_cell = cell
        if rollup is not None:
            # a county block's own rollup: the rows it closes, per column
            check_row(where, f"the printed {county} {rollup} total", printed)
            _daily_rollup(
                where,
                f"{county}'s printed {rollup} total",
                printed,
                county_sums.get(county, {}),
                f"{rollup} detail",
            )
            county_sums[county] = {}
            continue
        if "party" in raw and party_cell.upper() not in ELIGIBLE_PARTIES:
            raise TurnoutParseError(f"{where}: unrecognized party code {party_cell!r}")
        check_row(where, county, printed)
        sums = county_sums.setdefault(county, {})
        for measure, value in printed.items():
            state_sums[measure] = state_sums.get(measure, 0) + value
            sums[measure] = sums.get(measure, 0) + value
        unknown_subcounty = "district" in raw and not district_cell
        if geography == "location" and (county, party_cell, district_cell) in seen:
            # a site the sheet lists twice, once as an early-voting center and once as
            # an election-day polling place: the location's counts are both rows'
            for entry in published:
                if (entry["county"], entry["party"], entry["district"]) == (
                    county,
                    party_cell or "ALL",
                    district_cell,
                ):
                    entry["value"] += printed[entry["measure"]]
            continue
        if not unknown_subcounty and (county, party_cell, district_cell) in seen:
            raise TurnoutParseError(
                f"{where}: a {party_cell or 'ALL'} row for {county} {district_cell!r} "
                "appears more than once"
            )
        seen.add((county, party_cell, district_cell))
        published += _daily_published(
            county, district_cell, party_cell, printed, election, family, geography, as_of
        )
    if state_cells is None and geography == "county":
        raise TurnoutParseError(
            f"{family}: the county rows have no printed Statewide row to reconcile them"
        )
    return state_cells, published


def _daily_counts(where: str, raw: dict[str, str]) -> dict[str, int]:
    """One row's printed counts: every day's cell as an integer, and the eligible cell
    the one count a row may print without -- the live councilmanic file's rows leave
    it blank where their county's eligible snapshot does not print."""
    printed: dict[str, int] = {}
    for measure in sorted(set(raw) - {"county", "party", "district"}):
        cell = raw.get(measure, "")
        if measure == "eligible" and not str(cell).strip():
            continue
        printed[measure] = _pdf_number(where, measure, cell)
    return printed


def _early_voting_check(where: str, county: str, printed: dict[str, int]) -> None:
    """One row's own arithmetic: the eight day counts sum to the row's printed total."""
    days = sum(printed[f"day-{day}"] for day in range(1, 9))
    if days != printed["total"]:
        raise TurnoutParseError(
            f"{where}: {county}'s day counts do not add up ({days} != {printed['total']})"
        )


def parse_early_voting_rows(
    rows: list[list[str]],
    election: str,
    geography: str,
    as_of: str | None = None,
) -> tuple[str | None, pl.DataFrame]:
    """One EarlyVoting PDF's table rows as long rows, whatever grain the file prints.

    Returns the snapshot date passed in (the file's election date, read from its text
    by the pdf wrapper) and the rows of the file's own grain: the county rows publish
    party ALL and no district; the by-Party file's rows publish one party per row;
    the district files' rows publish their printed district code -- congressional
    '06', legislative '01A', councilmanic '001' or 'A'; the location file's rows
    publish the voting location, as the subcounty identity the district column is
    for. Every row publishes its eight day counts (day-1 .. day-8), the row's total
    and -- where the file prints the cell -- the eligible actives it is turned out
    against. The printed shares are never stored, and neither are the printed
    rollups: the state row (a by-County file's TOTAL row, required) and the county
    blocks' rollups are the checks they are checked against.
    """
    _, published = _daily_rows(
        "early-voting",
        list(enumerate(rows, start=1)),
        election,
        geography,
        as_of,
        EARLY_VOTING_LABEL_CELLS,
        EARLY_VOTING_MEASURES,
        _early_voting_check,
    )
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_early_voting_pdf(
    path: Path, election: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One EarlyVoting PDF, table rows first, its date from its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the early-voting PDF ({err})") from err
    return parse_early_voting_rows(
        rows, election, geography, as_of=eight_day_snapshot_date(text, election)
    )


# PG24's same-day sheets: Prince George's address-change totals (and the sheets' own
# totals over them) are higher than the printed day columns' sum — the totals carry the
# election day's own address changes, which the sheets do not itemize in any column
# (GP26's same sheets reconciled exactly). Every row below was checked against its
# archived print: the key is (election, geography, the row's county label — the sheet
# totals' own 'Total'/'Grand Total' — and the printed day cells' sum), the value is the
# printed total the waiver asserts. A mismatch outside this registry still fails.
_SAME_DAY_ADDRCHG_SURPLUS: dict[tuple[str, str, str, int], int] = {
    ("PG24", "county", "Prince George's", 634): 643,
    ("PG24", "county", "Total", 7520): 7529,
    ("PG24", "county-party", "Prince George's", 497): 500,
    ("PG24", "county-party", "Prince George's", 29): 30,
    ("PG24", "county-party", "Prince George's", 101): 105,
    ("PG24", "county-party", "Prince George's", 6): 7,
    ("PG24", "congressional", "Prince George's", 483): 492,
    ("PG24", "councilmanic", "Prince George's", 53): 61,
    ("PG24", "councilmanic", "Prince George's", 64): 65,
    ("PG24", "legislative", "Prince George's", 65): 74,
    ("PG24", "location", "Prince George's", 45): 54,
    ("PG24", "location", "Grand Total", 7520): 7529,
}


def _same_day_check(
    where: str, county: str, printed: dict[str, int], election: str, geography: str
) -> None:
    """One row's own arithmetic, as the same-day sheets print it.

    NEW TOTAL is the eight day counts' sum plus the election day's NEW registrations;
    ADDRCHG TOTAL is the eight address-change counts' sum (the sheet prints no
    election-day column for them) — or, where the board's own print adds the election
    day's unitemized address changes to it, the row's verified waiver (see
    _SAME_DAY_ADDRCHG_SURPLUS); TOTAL is the two totals together.
    """
    days = sum(printed[f"new-day-{day}"] for day in range(1, 9))
    if days + printed["new-election-day"] != printed["new-total"]:
        raise TurnoutParseError(
            f"{where}: {county}'s new registration counts do not add up "
            f"({days} + {printed['new-election-day']} != {printed['new-total']})"
        )
    moved = sum(printed[f"addrchg-day-{day}"] for day in range(1, 9))
    if (
        moved != printed["addrchg-total"]
        and _SAME_DAY_ADDRCHG_SURPLUS.get((election, geography, county, moved))
        != printed["addrchg-total"]
    ):
        raise TurnoutParseError(
            f"{where}: {county}'s address-change counts do not add up "
            f"({moved} != {printed['addrchg-total']})"
        )
    if printed["new-total"] + printed["addrchg-total"] != printed["total"]:
        raise TurnoutParseError(
            f"{where}: {county}'s new total {printed['new-total']} plus its "
            f"address-change total {printed['addrchg-total']} is not the printed "
            f"total {printed['total']}"
        )


def parse_same_day_rows(
    rows: list[list[str]],
    election: str,
    geography: str,
    as_of: str | None = None,
) -> tuple[str | None, pl.DataFrame]:
    """One SameDayRegistration PDF's table rows as long rows, at the file's grain.

    Returns the snapshot date passed in (the file's election date, read from its text
    by the pdf wrapper) and the rows of the file's own grain, as parse_early_voting_rows
    does for the early-voting files. Every printed column names its own population, so
    the measures are that vocabulary, and nothing else: new-day-1 .. new-day-8 (the day's
    NEW registrations), addrchg-day-1 .. addrchg-day-8 (the day's currently registered
    voters with an address change), new-election-day (the election day's NEW
    registrations), new-total, addrchg-total, and total -- the row's two totals
    together. The checks: each row's new counts (with its election day) sum to its new
    total, its address-change counts sum to their printed total, and the two together
    sum to the row's total; the state row (a county file's TOTAL row, the location
    file's Grand Total) is the rows' sums, checked and not published.
    """
    _, published = _daily_rows(
        "same-day",
        list(enumerate(rows, start=1)),
        election,
        geography,
        as_of,
        SAME_DAY_LABEL_CELLS,
        SAME_DAY_MEASURES,
        functools.partial(_same_day_check, election=election, geography=geography),
    )
    return as_of, pl.DataFrame(published, schema=TURNOUT_COLUMNS, strict=True)


def parse_same_day_pdf(
    path: Path, election: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One SameDayRegistration PDF, table rows first, its date from its text."""
    try:
        rows, text = pdf_table_rows(path), read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the same-day PDF ({err})") from err
    return parse_same_day_rows(
        rows, election, geography, as_of=same_day_snapshot_date(rows, text, election, geography)
    )


def same_day_snapshot_date(
    rows: list[list[str]], text: str, election: str, geography: str
) -> str | None:
    """A same-day file's snapshot date.

    The live files print neither an As-of line nor the early-voting files' eligible
    footnote, only the election date, so while the election is in flight a snapshot is
    dated by the last early-voting day it counts: the first early-voting day plus the
    last day column with any registration or address change in the file's rows (election
    day, once its NEW column counts). A file with no counts yet has no date. An election
    tracked so (early_voting_start set) keeps this rule once certified; any other keeps its
    election date, as eight_day_snapshot_date dates it.
    """
    config = ELECTIONS.get(election)
    if config is None or not config.early_voting_start:
        return eight_day_snapshot_date(text, election)
    if found := extract_eligible_as_of_text(text):
        return found
    _, published = _daily_rows(
        "same-day",
        list(enumerate(rows, start=1)),
        election,
        geography,
        None,
        SAME_DAY_LABEL_CELLS,
        SAME_DAY_MEASURES,
        functools.partial(_same_day_check, election=election, geography=geography),
    )
    counted = {r["measure"] for r in published if r["value"]}
    if "new-election-day" in counted:
        return config.election_day
    days = [n for n in range(1, 9) if {f"new-day-{n}", f"addrchg-day-{n}"} & counted]
    if not days:
        return None
    start = datetime.date.fromisoformat(config.early_voting_start)
    return (start + datetime.timedelta(days=max(days) - 1)).isoformat()


def _daily_published(
    county: str,
    district: str,
    party: str,
    printed: dict[str, int],
    election: str,
    family: str,
    geography: str,
    as_of: str | None,
) -> list[dict]:
    """One printed detail row's cell values as long rows, at the family's grain."""
    return [
        {
            "as_of": as_of or "",
            "election": election,
            "family": family,
            "geography": geography,
            "county": county,
            "district": district,
            "category": "ALL",
            "party": party or "ALL",
            "measure": measure,
            "value": value,
        }
        for measure, value in printed.items()
    ]


# --- the election-night unofficial turnout report ----------------------------------------------
#
# One page, one row per county: "Allegany County (30 of 30) 21,179 44,679 47.40%" -- the
# county, its election-day precincts reported of its total, the ballot cards cast so far,
# the eligible voters and the printed share -- and a closing "Total" row. Its title names
# the canvasses the count holds ("Unofficial MIB 1, Early Voting, Election Day, and MIB2
# Turnout"), which changes as the board re-runs it, and its only date is the run's own
# ("Run Date: 11/8/2026 7:44 pm"). The table extractor reads each row as one cell and drops
# the Total row, so the report is read from its text lines.

ELECTION_NIGHT_TITLE_RE = re.compile(r"^Unofficial (?P<counts>.+) Turnout$", re.MULTILINE)
ELECTION_NIGHT_ELECTION_RE = re.compile(r"^Election:\s*(?P<title>.+)$", re.MULTILINE)
ELECTION_NIGHT_RUN_RE = re.compile(r"Run Date:\s*(\d{1,2}/\d{1,2}/\d{4})")
ELECTION_NIGHT_ROW_RE = re.compile(
    r"^(?P<county>[A-Z][A-Za-z.' ]+?) \((?P<reported>[\d,]+) of (?P<precincts>[\d,]+)\)\s+"
    r"(?P<cards>[\d,]+)\s+(?P<eligible>[\d,]+)\s+(?P<share>[\d.]+)%$",
    re.MULTILINE,
)
ELECTION_NIGHT_TOTAL_RE = re.compile(
    r"^Total\s+(?P<cards>[\d,]+)\s+(?P<eligible>[\d,]+)\s+(?P<share>[\d.]+)%$", re.MULTILINE
)
# The title's canvass names, in the canvass-status table's own keys (results_unofficial).
ELECTION_NIGHT_CANVASSES = {
    "MIB 1": "mib1",
    "MIB1": "mib1",
    "EARLY VOTING": "ev",
    "ELECTION DAY": "en",
    "MIB 2": "mib2",
    "MIB2": "mib2",
    "PROVISIONAL": "prov",
}
ELECTION_NIGHT_MEASURES = ("cards-cast", "eligible", "precincts-reported", "precincts-total")


def election_night_run_date(text: str) -> str | None:
    """The report's "Run Date: 11/8/2026 7:44 pm" as "YYYY-MM-DD", else None."""
    if not (found := ELECTION_NIGHT_RUN_RE.search(text)):
        return None
    try:
        return datetime.datetime.strptime(found.group(1), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return None


def election_night_canvasses(text: str) -> list[str]:
    """The canvasses the report's title says it counts, as canvass keys, in printed order.

    A canvass name the title prints that is not known fails: the page says what the count
    holds, so an unread name cannot be dropped silently."""
    if not (found := ELECTION_NIGHT_TITLE_RE.search(text)):
        raise TurnoutParseError("no 'Unofficial ... Turnout' title")
    names = re.split(r",\s*(?:and\s+)?|\s+and\s+", found.group("counts"))
    keys = []
    for name in names:
        key = ELECTION_NIGHT_CANVASSES.get(" ".join(name.split()).upper())
        if key is None:
            raise TurnoutParseError(f"the title names an unknown canvass {name!r}")
        keys.append(key)
    return keys


def _comma_int(text: str) -> int:
    return int(text.replace(",", ""))


def parse_election_night_text(text: str, election: str) -> tuple[str | None, pl.DataFrame]:
    """The election-night unofficial turnout report's county rows as long rows.

    Every county publishes its cards cast, eligible voters, and election-day precincts
    reported and in all, at the county grain with no party. The printed shares and the
    Total row are not stored; they are what the rows are checked against: each share
    against its own cards over eligible voters, every column's county sum against the Total
    row, and the 24 counties once each. The report's printed election must be the one it
    is filed under, and its title's canvasses must all be known (election_night_canvasses).
    """
    as_of = election_night_run_date(text)
    if not (printed := ELECTION_NIGHT_ELECTION_RE.search(text)):
        raise TurnoutParseError("no 'Election:' line")
    code = election_code_from_title(f"{printed.group('title').strip()} Election")
    if code != election:
        raise TurnoutParseError(f"the report is for {printed.group('title')!r}, not {election}")
    election_night_canvasses(text)
    rows: list[dict] = []
    seen: set[str] = set()
    sums = {"cards-cast": 0, "eligible": 0}
    for m in ELECTION_NIGHT_ROW_RE.finditer(text):
        label = " ".join(m.group("county").split())
        if label != "Baltimore County":
            label = label.removesuffix(" County")
        county = canonical_county(label)
        if county not in CANONICAL_COUNTIES:
            raise TurnoutParseError(f"unknown county {m.group('county')!r}")
        if county in seen:
            raise TurnoutParseError(f"{county} prints twice")
        seen.add(county)
        values = {
            "cards-cast": _comma_int(m.group("cards")),
            "eligible": _comma_int(m.group("eligible")),
            "precincts-reported": _comma_int(m.group("reported")),
            "precincts-total": _comma_int(m.group("precincts")),
        }
        if values["precincts-reported"] > values["precincts-total"]:
            raise TurnoutParseError(f"{county}: more precincts reported than it has")
        if not share_matches(
            values["cards-cast"], values["eligible"], float(m.group("share")) / 100, 0.0001
        ):
            raise TurnoutParseError(f"{county}: the printed share is not cards over eligible")
        sums["cards-cast"] += values["cards-cast"]
        sums["eligible"] += values["eligible"]
        rows += _daily_published(
            county, "", "", values, election, "election-night", "county", as_of
        )
    if seen != CANONICAL_COUNTIES:
        missing = ", ".join(sorted(CANONICAL_COUNTIES - seen))
        raise TurnoutParseError(f"counties not printed (or not read): {missing}")
    if not (total := ELECTION_NIGHT_TOTAL_RE.search(text)):
        raise TurnoutParseError("no Total row")
    for measure in ("cards", "eligible"):
        key = "cards-cast" if measure == "cards" else measure
        if sums[key] != _comma_int(total.group(measure)):
            raise TurnoutParseError(
                f"the counties' {key} sum to {sums[key]}, the Total row prints {total.group(measure)}"
            )
    if not share_matches(
        sums["cards-cast"], sums["eligible"], float(total.group("share")) / 100, 0.0001
    ):
        raise TurnoutParseError("the Total row's share is not cards over eligible")
    return as_of, pl.DataFrame(rows, schema=TURNOUT_COLUMNS, strict=True)


def parse_election_night_pdf(path: Path, election: str) -> tuple[str | None, pl.DataFrame]:
    """One election-night unofficial turnout PDF, from its text."""
    try:
        text = read_pdf_text(path)
    except ImportError:  # no PDF reader installed is not a broken PDF
        raise
    except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
        raise TurnoutParseError(f"could not read the election-night PDF ({err})") from err
    return parse_election_night_text(text, election)


TURNOUT_DATA_DIR = Path(__file__).resolve().parents[3] / "data"
PARSER_VERSION = "skipjack 0.2.0"

# Notes the parsers know about a family's own numbers, recorded with its snapshots.
FAMILY_SNAPSHOT_NOTES = {
    ("early-voting", "location"): ". No printed county rollup to reconcile the locations against.",
}

# The same, for one election's snapshot of a family: the by-party same-day files count
# fewer new registrations than the county files they parallel (every other grain matches
# the county file), and nothing printed in them checks the difference.
_SAME_DAY_PARTY_GAP = (
    ". The by-party file undercounts the county file it parallels ({}); nothing printed "
    "in it checks the difference."
)
ELECTION_SNAPSHOT_NOTES = {
    ("GP26", "same-day", "county-party"): _SAME_DAY_PARTY_GAP.format(
        "2162 vs 2179 new registrations: Baltimore County -6, Charles -3, Howard -3, "
        "Anne Arundel -2, and -1 each in Calvert, Carroll and St. Mary's"
    ),
    ("PG24", "same-day", "county-party"): _SAME_DAY_PARTY_GAP.format(
        "57901 vs 57902 new registrations: Prince George's -1"
    ),
    ("PP24", "same-day", "county-party"): _SAME_DAY_PARTY_GAP.format(
        "3628 vs 3708 new registrations: Baltimore City -43, Baltimore County -23, "
        "Harford -5, Carroll -3, Allegany -2, Queen Anne's -2, Caroline -1, Cecil -1"
    ),
    ("GP22", "same-day", "county-party"): _SAME_DAY_PARTY_GAP.format(
        "2901 vs 2909 new registrations: Anne Arundel -6, Talbot -2"
    ),
}


def download(url: str, timeout: float = 30.0) -> bytes:
    """One press-room file's bytes. SBE answers 200 with an HTML page for files that do
    not exist yet, so the caller sniffs the content, not the status code."""
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    return response.content


def sniff(data: bytes) -> str | None:
    """The file kind from its first bytes; None when it is SBE's HTML placeholder."""
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK"):
        return "xlsx"
    return None


def extract_as_of_bytes(
    data: bytes,
    kind: str,
    election: str | None = None,
    family: str | None = None,
    geography: str | None = None,
) -> str | None:
    """A downloaded file's as-of date, read the way the parse command reads the file.

    A workbook SBE exported unreadably reads as unknown (the parse command decides what
    a snapshot with no date means); a PDF's text layer does not appear in the raw
    bytes, so the text is extracted with natural-pdf from a temp copy. An eight-day
    file is dated as its parse dates it (eight_day_snapshot_date, same_day_snapshot_date).
    """
    if kind == "pdf":
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".pdf") as fh:
            fh.write(data)
            fh.flush()
            try:
                text = read_requests_pdf(Path(fh.name))
            except ImportError:  # no PDF reader installed is not an unreadable file
                raise
            except Exception:  # natural-pdf has no error taxonomy; unreadable reads as unknown
                return None
            if election is not None and family == "same-day" and geography is not None:
                try:
                    return same_day_snapshot_date(
                        pdf_table_rows(Path(fh.name)), text, election, geography
                    )
                except TurnoutParseError:
                    return None  # the parse command reports what does not reconcile
            if family == "election-night":
                return election_night_run_date(text)
            if election is not None and family in UNOFFICIAL_TALLY_FAMILIES:
                return eight_day_snapshot_date(text, election)
            return pdf_snapshot_date(text)
    try:
        workbook = CalamineWorkbook.from_object(io.BytesIO(data))
        for sheet in workbook.sheet_names:
            if found := _first_as_of(
                workbook.get_sheet_by_name(sheet).to_python(skip_empty_area=False)
            ):
                return found
    except (OSError, CalamineError):
        return None
    return None


def turnout_fetch(force: bool = False, election: str | None = None) -> list[SourceRecord]:
    """Download every configured turnout file whose content changed since the archive's
    newest revision and record it.

    An unchanged file (same bytes as the newest archived revision) is skipped, as is a
    file SBE has not published yet (their server answers with an HTML page). Archived
    files are named by content (`__<sha>.<ext>`), so two revisions fetched in the same
    second can never write the same path.
    """
    fetched: list[SourceRecord] = []
    failed: list[str] = []
    for e in ELECTIONS.values() if election is None else [ELECTIONS[election]]:
        for f in e.files:
            try:
                data = download(f.url)
            except httpx.HTTPError as err:
                logger.error("Download failed for %s: %s", f.url, err)
                failed.append(f.url)
                continue
            kind = sniff(data)
            if kind is None:
                logger.info("Not published yet: %s", f.url)
                continue
            as_of = (
                extract_as_of_bytes(data, kind, e.code, f.family, f.geography) or e.undated_as_of
            )
            digest = hashlib.sha256(data).hexdigest()
            if not force and _latest_sha(e.code, f.family, f.geography, kind, f.url) == digest:
                logger.info("Already archived: %s (%s)", f.family, f.geography)
                continue
            dest = (
                ARCHIVES_DIR
                / "sbe"
                / "campaign_stats"
                / e.code
                / f"{f.family}__{f.geography}__{as_of or 'unknown'}__{digest[:12]}.{kind}"
            )
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                dest.write_bytes(data)
            record = SourceRecord.create(
                source_id=(
                    f"sbe-turnout-{e.code.lower()}-{f.family}-{f.geography}-"
                    f"{(as_of or 'unknown').replace('-', '')}-{digest[:12]}"
                ),
                source_url=f.url,
                source_name=SOURCE_NAME,
                local_path=dest,
                document_title=f"{e.code} {f.family} ({f.geography}) as of {as_of or 'unknown'}",
            )
            append_to_manifest(MANIFEST_PATH, record)
            fetched.append(record)
            logger.info("Archived %s (as of %s)", dest.name, as_of or "unknown")
    if failed:
        raise TurnoutParseError(f"downloads failed for: {', '.join(failed)}")
    return fetched


def _latest_sha(
    election: str, family: str, geography: str, kind: str, url: str | None = None
) -> str | None:
    """The SHA-256 of the newest archived revision of this file, from the manifest.

    The id ends with a YYYYMMDD date segment and a sha prefix, so the geography is
    anchored: "county" is not a prefix-collision of "county-party" here. Given its url,
    only that file's own revisions count: a family's original and Updated- posts share
    the key, and so do revisions backfilled from elsewhere (turnout_backfill), so without
    it every fetch read each of the pair as changed against the other's bytes.
    """
    pattern = re.compile(
        rf"^sbe-turnout-{re.escape(election.lower())}-{re.escape(family)}-"
        rf"{re.escape(geography)}-(?:\d{{8}}|unknown)-[0-9a-f]{{12}}$"
    )
    for record in reversed(read_manifest(MANIFEST_PATH)):
        if (
            pattern.fullmatch(record.source_id)
            and Path(record.local_path).suffix == "." + kind
            and (url is None or record.source_url == url)
        ):
            return record.sha256
    return None


# --- backfilling a campaign's daily mail-in reports from a scraper's git history -----------

BACKFILL_REPO = "dwillis/maryland_git_scraping"
BACKFILL_URL_PREFIX = "https://raw.githubusercontent.com/"
ELECTION_TITLE_RE = re.compile(r"(\d{4}) (Gubernatorial|Presidential) (Primary|General) Election")


def election_code_from_title(title: str) -> str | None:
    """The board's election code for a printed election title: "2022 Gubernatorial
    General Election" is GG22, "2024 Presidential Primary Election" PP24; else None."""
    if not (m := ELECTION_TITLE_RE.fullmatch(title.strip())):
        return None
    return f"{m.group(2)[0]}{m.group(3)[0]}{m.group(1)[2:]}"


def _printed_election(data: bytes) -> str | None:
    """A sent-and-returned workbook's "Election: ..." title cell, else None."""
    try:
        workbook = CalamineWorkbook.from_object(io.BytesIO(data))
        rows = workbook.get_sheet_by_name(workbook.sheet_names[0]).to_python(skip_empty_area=False)
    except (OSError, CalamineError, IndexError):
        return None
    for row in rows[:6]:
        for cell in row:
            if isinstance(cell, str) and cell.strip().startswith("Election:"):
                return cell.strip().removeprefix("Election:").strip()
    return None


def _added_by(repo_dir: Path, relative: str) -> tuple[str, str]:
    """The commit that added a file to a git checkout, and its time in UTC (the moment the
    scraper saved it): (sha, "YYYY-MM-DDTHH:MM:SS+00:00")."""
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo_dir), "log", "--diff-filter=A", "--format=%H %aI", "--", relative],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    if len(out) < 2:
        raise TurnoutParseError(f"{relative} has no commit that added it in {repo_dir}")
    commit, when = out[-2], out[-1]  # the first add, should the file have come and gone
    stamp = datetime.datetime.fromisoformat(when).astimezone(datetime.timezone.utc)
    return commit, stamp.isoformat(timespec="seconds")


def turnout_backfill(
    repo_dir: Path, folder: str = "absentee", repo: str = BACKFILL_REPO
) -> list[SourceRecord]:
    """Archive the daily county sent-and-returned workbooks a scraper saved to git, as the
    campaign snapshots the press room no longer holds (it keeps only each election's last).

    The scraper named its files by the day it ran, so a report can sit under several names;
    each distinct file (by sha) is archived under the as-of day its own sheet prints and the
    election its title names, the way turnout_fetch archives one. Its source url is the raw
    file at the commit that added it, and its fetch date that commit's time. Skipped: a file
    whose bytes are archived already, an election skipjack does not configure, and any as-of
    day the board's own press-room fetch archived (that file stays the record).
    """
    family, geography, kind = "sent-returned", "county", "xlsx"
    records = read_manifest(MANIFEST_PATH)
    known = {r.sha256 for r in records}
    fetched_days = set()
    for r in records:
        if r.source_id.startswith("sbe-turnout-") and not r.source_url.startswith(
            BACKFILL_URL_PREFIX
        ):
            try:
                fetched_days.add(_split_snapshot_name(Path(r.local_path)))
            except ValueError:
                continue
    backfilled: list[SourceRecord] = []
    for path in sorted((repo_dir / folder).glob("*.xlsx")):
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest in known:
            continue
        title = _printed_election(data)
        code = election_code_from_title(title) if title else None
        if code not in ELECTIONS:
            logger.info("Skipped (no configured election for %r): %s", title, path.name)
            continue
        as_of = extract_as_of_bytes(data, kind)
        if as_of is None:
            logger.info("Skipped (no As-of date): %s", path.name)
            continue
        if (code, family, geography, as_of) in fetched_days:
            logger.info("Skipped (the board's own file is archived): %s %s", code, as_of)
            continue
        commit, when = _added_by(repo_dir, f"{folder}/{path.name}")
        dest = (
            ARCHIVES_DIR
            / "sbe"
            / "campaign_stats"
            / code
            / f"{family}__{geography}__{as_of}__{digest[:12]}.{kind}"
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes(data)
        record = SourceRecord.create(
            source_id=(
                f"sbe-turnout-{code.lower()}-{family}-{geography}-"
                f"{as_of.replace('-', '')}-{digest[:12]}"
            ),
            source_url=f"{BACKFILL_URL_PREFIX}{repo}/{commit}/{folder}/{path.name}",
            source_name=SOURCE_NAME,
            local_path=dest,
            document_title=f"{code} {family} ({geography}) as of {as_of}",
            notes=f"The board's file as github.com/{repo} saved it on {when[:10]}.",
        )
        record.fetch_date = when
        append_to_manifest(MANIFEST_PATH, record)
        known.add(digest)
        backfilled.append(record)
        logger.info("Backfilled %s (as of %s)", dest.name, as_of)
    return backfilled


def read_requests_pdf(path: Path) -> str:
    """Every page's text of a requests PDF, read the same way."""
    return read_pdf_text(path)


# Archived posts that are parsed nowhere because the board's own file does not add up against
# its printed totals by more than a print slip a waiver can name. They stay in the archive
# (and in the manifest) as the record of what the board posted; the web reads each family's
# latest parsed snapshot, so the corrected re-post (or the original, where the re-post is the
# broken one) is the figure of record. Key: (election, family, geography, as-of day).
UNRECONCILED_SNAPSHOTS: dict[tuple[str, str, str, str], str] = {
    ("GG22", "votes-accepted", "county", "2022-12-08"): (
        "the original's counties' vote-by-mail counts sum 792 short of its printed Statewide "
        "total; the April 2026 re-post is the corrected one"
    ),
    **{
        ("GG22", "official-turnout", geography, "2026-04-29"): (
            "the April 2026 re-post's party blocks differ from its Statewide block by hundreds "
            "in nearly every area; the December 2022 original reconciles"
        )
        for geography in ("county", "congressional", "legislative")
    },
}


def turnout_parse(
    as_of: str | None = None,
    force: bool = False,
    data_dir: Path | None = None,
) -> tuple[int, list[str]]:
    """Every archived turnout revision that has not been parsed yet, as CSV snapshots.

    Snapshots are keyed by the as-of date parsed from the document; when the manifest
    has more than one revision of a snapshot the newest one is parsed. A CSV that
    already exists is skipped unless force. Failures are reported and written nowhere.
    Returns how many snapshots were written and the failures as strings.
    """
    data_dir = data_dir or TURNOUT_DATA_DIR
    snapshots: dict[tuple[str, str, str, str], list[SourceRecord]] = {}
    for record in read_manifest(MANIFEST_PATH):
        if not record.source_id.startswith("sbe-turnout-"):
            continue
        try:
            election_code, family, geography, snapshot = _split_snapshot_name(
                Path(record.local_path)
            )
        except ValueError:
            raise TurnoutParseError(
                f"unexpected turnout archive name {record.local_path!r}"
            ) from None
        snapshots.setdefault((election_code, family, geography, snapshot), []).append(record)

    written, failures = 0, []
    for (election_code, family, geography, snapshot), revisions in sorted(snapshots.items()):
        if as_of and snapshot not in (as_of, "unknown"):
            continue
        # within a snapshot, the workbook revision is the one to parse ahead of its
        # PDF twin (workbook-first is the design's rule); the manifest keeps both
        revisions = sorted(
            revisions,
            key=lambda r: (
                0
                if r.local_path.endswith(".pdf")
                else (1 if r.local_path.endswith(".xlsx") else 2),
                r.fetch_date,
            ),
        )
        record = revisions[-1]  # the workbook revision wins when both exist
        # the file set defines the parse surface: an archived revision outside it (a
        # pdf print of a workbook family, or a file the config dropped) stays archived
        # and is not parsed — logged here, no failure on any run
        if (election_code, family, geography, snapshot) in UNRECONCILED_SNAPSHOTS:
            logger.info("Skipped (does not reconcile): %s", revisions[-1].source_id)
            continue
        election = ELECTIONS.get(election_code)
        configured = (
            {(f.family, f.geography, f.kind) for f in election.files} if election else set()
        )
        if (family, geography, Path(record.local_path).suffix.strip(".")) not in configured:
            logger.info("Skipped (outside the election's file set): %s", record.source_id)
            continue
        path = resolve_archived(record)
        out_dir = data_dir / "turnout" / election_code / family / geography
        if snapshot != "unknown" and not force:
            existing = out_dir / f"{snapshot}.csv"
            if existing.exists() and not _revision_updated(existing, record):
                continue  # this CSV came from this same revision
        if not path.exists():
            failures.append(f"{record.source_id}: the archived file is missing ({path.name})")
            continue
        try:
            snapshot_date, frame = _parse_file(path, record, election_code, family, geography)
            if snapshot_date is None and election and election.undated_as_of:
                # a file that prints no date of its own (see Election.undated_as_of)
                snapshot_date = election.undated_as_of
                frame = frame.with_columns(pl.lit(snapshot_date).alias("as_of"))
            if snapshot_date is None:
                raise TurnoutParseError(f"no As-of date in {path.name}")
            if as_of and snapshot_date != as_of:
                continue  # an "unknown" fetch-time snapshot belongs to a different date
            out_csv = out_dir / f"{snapshot_date}.csv"
            if out_csv.exists() and not force and not _revision_updated(out_csv, record):
                continue  # parsed before, and the newest revision is the same bytes
            out_dir.mkdir(parents=True, exist_ok=True)
            sidecar = ProvenanceSidecar.from_source(
                record,
                parser_version=PARSER_VERSION,
                extraction_method=_extraction_of(path),
                checks={
                    "rows": frame.height,
                    "as_of": snapshot_date,
                    **_family_checks(path, family),
                },
                notes=f"{election_code} {family} ({geography}) snapshot, reconciled against its printed totals."
                + FAMILY_SNAPSHOT_NOTES.get((family, geography), "")
                + ELECTION_SNAPSHOT_NOTES.get((election_code, family, geography), ""),
            )
            sidecar.election, sidecar.family, sidecar.geography = election_code, family, geography
            sidecar.write(out_csv)  # provenance first, so a crash leaves no bare CSV
            frame.write_csv(out_csv)
            written += 1
            logger.info("Parsed %s (%s rows)", out_csv.name, frame.height)
        except TurnoutParseError as err:
            failures.append(f"{record.source_id}: {err}")
    return written, failures


def _revision_updated(csv_path: Path, record: SourceRecord) -> bool:
    """Whether the manifest revision differs from the one the CSV was parsed from.

    A reposted file (SBE updates a snapshot later the same day) compares byte-for-byte
    against the sidecar's sha, so the CSV tracks the newest archived revision.
    """
    sidecar_path = csv_path.with_name(csv_path.stem + "_provenance.json")
    if not sidecar_path.exists():
        return True
    sidecar = ProvenanceSidecar.read(sidecar_path)
    return sidecar.sha256_original != record.sha256


def _split_snapshot_name(path: Path) -> tuple[str, str, str, str]:
    """An archived file's (election, family, geography, as-of): the layout turnout_fetch
    writes, `<election>/<family>__<geography>__<as-of>__<stamp>.<ext>`."""
    parts = path.name.split("__")
    if len(parts) != 4 or not path.parent.parent.parent.name:
        raise ValueError(str(path))
    if not all(parts):
        raise ValueError(str(path))
    election = path.parent.name
    if not election or " " in election:
        raise ValueError(str(path))
    return election, parts[0], parts[1], parts[2]


def _parse_file(
    path: Path, record: SourceRecord, election_code: str, family: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One archived file, by its family (see parse_path); a missing parser names the source."""
    try:
        return parse_path(path, election_code, family, geography)
    except _NoParser as err:
        raise TurnoutParseError(f"{record.source_id}: {err}") from None


class _NoParser(TurnoutParseError):
    """parse_path has no parser for the family."""


def parse_path(
    path: Path, election_code: str, family: str, geography: str
) -> tuple[str | None, pl.DataFrame]:
    """One file, by its family, with no manifest record: (as_of, frame), as_of None when the
    file prints no date. The data CLI's live source calls this on a just-downloaded file.

    The requests report parses from either format: the workbook where it is readable,
    its PDF twin where not (the GG26 export is corrupt on SBE's side)."""
    if family == "requests" and path.suffix == ".pdf":
        try:
            text = read_requests_pdf(path)
        except ImportError:  # no PDF reader installed is not a broken PDF
            raise
        except Exception as err:  # natural-pdf has no error taxonomy; a broken PDF fails here
            raise TurnoutParseError(f"could not read the requests PDF ({err})") from err
        return parse_requests_text(text, election_code)
    if family == "requests":
        return parse_requests_bytes(path.read_bytes(), election_code)
    if family == "sent-returned":
        return parse_sent_returned_bytes(path.read_bytes(), election_code, geography)
    if family == "left-to-count":
        return parse_left_to_count_bytes(path.read_bytes(), election_code, geography)
    if family == "official-turnout" and path.suffix == ".pdf":
        return parse_turnout_official_pdf(path, election_code, geography)
    if family == "official-turnout":
        return parse_turnout_official_bytes(path.read_bytes(), election_code, geography)
    if family in ("eligible-active", "eligible-inactive"):
        return parse_eligible_bytes(path.read_bytes(), election_code, family, geography)
    if family == "county-canvass":
        return parse_county_canvass_pdf(path, election_code, geography)
    if family == "votes-accepted":
        return parse_votes_accepted_pdf(path, election_code, geography)
    if family == "mail-voting":
        return parse_mail_voting_pdf(path, election_code, geography)
    if family == "provisional":
        return parse_provisional_pdf(path, election_code, geography)
    if family == "early-voting":
        return parse_early_voting_pdf(path, election_code, geography)
    if family == "same-day":
        return parse_same_day_pdf(path, election_code, geography)
    if family == "election-night":
        return parse_election_night_pdf(path, election_code)
    raise _NoParser(f"no parser for family {family!r}")


def _family_checks(path: Path, family: str) -> dict:
    """What a family's snapshot records beside its rows: the election-night report's
    canvasses, which its title names and the page repeats."""
    if family == "election-night":
        return {"canvasses": election_night_canvasses(read_pdf_text(path))}
    return {}


def _extraction_of(path: Path) -> str:
    return "pdf text" if path.suffix == ".pdf" else "xlsx (calamine)"
