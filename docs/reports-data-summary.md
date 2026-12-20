# The board's Recent Reports: what was read and what was left out

The State Board of Elections' [Recent Reports page](https://elections.maryland.gov/press_room/reports.html)
lists eleven links under seven headings. One study, the Schaefer Center's *Voting and the
Administration of Elections in Maryland* (January 15, 2014), is linked twice, as Part One and as
Parts Two to Four, so there are ten distinct files. `skipjack reports-fetch` archives each under
`archives/sbe/reports/` and records it in `archives/manifest.csv`. The registry in
`src/skipjack/pipeline/reports.py` holds each link's heading, title, date, author, page count, who
required it and a summary written from the document. Every number in the summaries was checked
against the document's text; the scanned 2016 audit letter was read from its page images.

## Read into data

**2026 primary precinct reference** (`GP26_State_Precinct_Reference.xlsx`, written May 6, 2026).
7,421 rows, one per precinct piece and party, become `data/reports/precincts_gp26.csv` (1,978
precincts) and `polling_places_gp26.csv` (1,462 buildings). `ED_PRECINCT` maps to the results files'
precinct code: 4000.2 and `04000.2.1` are pieces of precinct 004-000. The parser checks the workbook
against the board's three Pre-003 PDFs (May 1, 2026), by county, congressional district and
legislative district, and raises on any difference not registered in
`pipeline/reports_data.py`. The registered differences:

- Prince George's 009-015 is in the PDFs and has certified 2026 results but no row in the workbook.
- Polling places, counted as distinct name and address, differ from the PDF in three counties:
  Baltimore County 212 against 191, Frederick 56 against 57, Prince George's 236 against 231. No
  other reading (place id, name, address) matched either. The workbook's count is published.
- The workbook puts nine precincts in a different legislative district from both the PDF and the
  certified precinct results (one in Anne Arundel, one in Dorchester, three in Washington, four in
  Worcester). The CSV carries the PDF's district.

The voters are those the workbook assigns to each precinct: 4,287,334, against 4,323,311 active
voters in the board's May 2026 registration report. Every row has `IS_EARLY_VOTING` 0, so early
voting centers are not in it.

**Wait times** (`data/reports/wait_times.csv`). Table 7 of *Wait Time Observations from the Maryland
2014 General Election* (January 15, 2015) gives, for all 24 jurisdictions, early and Election Day
voters in the 2012 and 2014 generals and the number estimated to wait more than 30 minutes. These are
the study's model estimates, not measurements; blank cells are zero. The parser checks that the
counties sum to the printed Maryland row and that each printed share matches its counts. Tables 12
and 13 of *Wait Time Observations from the 2016 Maryland Primary Election* (August 31, 2016) give the
median, most common and range of observed minutes from joining the line to casting a ballot, in four
jurisdictions only.

## Left out

- The 2014 study's other tables (ballot words by county, early voting centers with closing-time
  lines) and the 2016 study's tables of observations and line lengths.
- The 2014 report's survey tables, which are mostly statewide.
- The audit reports' per-contest discrepancies.
- The press room's per-election statistical reports, which the turnout pages already use.

## Known problems in the documents

- The 2016 study says three voters took more than 30 minutes, but its counts by jurisdiction add to
  four, and it calls 2,216 observations "a 171% increase" over 1,293, which is a 71% increase.
- The 2014 study gives the ballot-length effect as 16 to 26 seconds per 100 words in one place and
  16 to 24 in another.
- The 2016 audit letter says the voting system reported 1,972 more ballot pages than the audit saw,
  but the parts it lists add to 1,973.
- The usability report's estimate of "about 30,000" voters does not follow from its own inputs,
  which give about 300. The summary leaves it out.
