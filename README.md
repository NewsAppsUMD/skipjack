<p align="center">
  <img src="src/skipjack/web/static/img/skipjack.webp" alt="Line drawing of a Chesapeake Bay skipjack sailing on blue waves, inside a circle" width="220">
</p>

<h1 align="center">Skipjack</h1>

<p align="center"><em>Maryland elections data, traced to the source.</em></p>

Skipjack turns Maryland election data that sits in scattered PDFs and spreadsheets into clean
datasets and a small website. Every number can be followed back to the document it came from.
It is named for the Chesapeake Bay skipjack, Maryland's state boat.

## What's inside

| Dataset | Coverage | Source |
|---|---|---|
| **Voter registration by county and party** | Jan 2010 to Nov 2026, 203 monthly reports | State Board of Elections (SBE) *Voter Registration Activity Reports*, PDF |
| **Registration activity** (address, name and party changes, inactive voters) | Same reports | Same |
| **New registrations and removals**, by method and by reason | Same reports, statewide | Same |
| **Turnout tracking** (mail-in ballot requests, ballots sent, returned and accepted) | The certified reports of the 2018, 2022 and 2026 generals, the 2022 and 2026 primaries and the 2024 primary and general, and the 2026 general's campaign snapshots, daily as they changed; the daily mail-in sent-and-returned reports of the 2022 and 2024 generals | SBE press-room statistical reports (2018: the SBE's election archive), PDF and XLSX; the earlier daily reports as [maryland_git_scraping](https://github.com/dwillis/maryland_git_scraping) saved them |
| **Election results by county** (every contest, candidate and vote type) | Every primary and general from 2010 through 2026 | SBE election data pages, county CSV files |
| **Election results by precinct** | The same elections, except the 2020 primary, for which the board posted none; through 2018, election-day votes only | SBE election data pages, precinct CSV files by county |
| **Ballot questions** (For, Against and any third choice, by county and by precinct) | Every general from 2010 through 2026 | SBE election data pages, question CSV files |
| **Precincts and polling places** (every precinct's polling place, building type, districts and voters by party) | The 2026 primary | SBE State Precinct Reference, XLSX, checked against its Pre-003 precinct counts, PDF |
| **Wait times by county** (estimated share waiting over 30 minutes; observed time to vote in four jurisdictions) | The 2012 and 2014 generals; the 2016 primary | Schaefer Center studies for the SBE, PDF |
| **Voter file aggregates** (participation by party, age and district; voting habits; first-time registrants by age at registration) | Snapshots of 2024-09-11, 2025-02-13 and 2026-08-12 | SBE statewide voter list, aggregates only |

### The site

- **Home**: a few plain sentences about the latest report, written from the data, and a statewide chart.
- **Voter Registration**: a table for every month with the change from the month and year before, and
  the original PDF, parse details and any known errors in the State Board's report at the top. County
  trend pages have party lines and 12-month rolling totals of new registrations and removals.
- **How people register**, **Removals** and **Party switching**: statewide trends in new registrations
  by method, removals by reason and party changes around each primary.
- **Errata**: every place the State Board's own report does not add up.
- **Voter File**: participation among current voters, by party, age, county and district. Each county has
  a link between its registration trends and its voter file page.
- **Turnout**: each election's official tally from the SBE's press-room reports. For a finished
  election: the certified ballots cast and counted, the four voting modes, the board's own
  certified turnout percentage (its official turnout sheet's figure, whose printed register moved
  between eras — the 2018, 2022 and 2024 sheets divide by active registration, the 2026 guide by all
  eligible voters), mail-in ballots with their rejection reasons, and provisional outcomes — its certified
  figures of record only, never the board's unofficial early-voting tallies. Its county,
  congressional and legislative pages give each area's eligible voters and turnout from the
  official turnout sheet, where the board published one at that grain.
  For a running election: the mail-in tracking (requests, sent, received back, accepted in the
  canvass), snapshotted under each report's own as-of date so the trend is visible day by day,
  and, once early voting opens, the board's unofficial early-voting counts by day, party and
  county against the eligible active voters. After election day the page leads with the
  board's election-night unofficial turnout report (GG26 only): ballots cast so far by county
  against the eligible voters it prints, the election-day precincts reported, and the canvasses
  its title says the count holds. It is dated by its run date and drops out, like the
  early-voting counts, once the election is certified. GG26 was certified with reports
  dated 2026-12-03. The board linked its by-party turnout workbooks but had not posted them by
  2026-12-07; their pdf prints are up and are read instead, so the page shows the board's
  printed percentage (53.46%) and the county, congressional and legislative pages each area's
  eligible voters and turnout.
  The daily snapshot is off, so `make turnout` picks the workbooks up once they are posted
  (a workbook wins its snapshot over the print). Its nightly eight-day snapshots
  keep the dates they were tracked under, so a re-parse names them as they were archived.
- **Same-day registration**: every election from 2022 on has a `/turnout/<code>/same-day/` page
  from the board's unofficial same-day reports: new registrants (during early voting and on
  election day) and registered voters who changed their address and voted, by day, party,
  county and congressional district, with the six elections side by side (a running election
  also lined up over the same number of early-voting days). No certified report counts
  same-day registration, so these unofficial counts publish for finished elections too. The
  live files print no as-of date at all, so a running election's snapshot is dated by the
  last early-voting day it counts. The eight-day files print only the election date,
  so a running election's snapshot is dated by the files' eligible-actives date, the last
  early-voting day they count.
  The mail-in returns are also lined up against the 2022 and 2024 generals by days before
  election day, from those campaigns' backfilled daily reports.
- **Results**: a hub per election, contest pages with a county table and map, and county pages with
  every contest on that county's ballot. Winner marks are the State Board's flag; statewide totals are
  summed from the county files and checked against the board's statewide breakdown files (for
  2010 through 2018 those files carry election-day votes only, so the check compares that column).
  A page per county, "results over time", lines up every office on its ballot across every election
  since 2010: its lean against the state, a grid of margins by office and year, share lines per
  office, how county offices ran against the ticket, ballots cast, primaries, the times it
  disagreed with the statewide result, and a wall of winners. County pages also list the
  certified ballot questions, For and Against by way of voting (and the third choice where the
  board printed one, 2016-2020), the statewide ones checked against the board's statewide
  question breakdown (2012 on; 2010 posts none). From the 2026 general on, each question has its
  kind, chapter and short title and a link to its ballot text, taken from the board's unofficial
  results pages because the certified files print none.
  Each county has one precinct page per election, at `/results/<code>/county/<county>/precincts/`
  (for example `/results/pg24/county/montgomery/precincts/`), linked from the county page and
  from each contest and question there that has precinct rows. Pick a contest or a ballot
  question and the page draws a sortable table, one row per precinct, from the county's
  published `.csv.gz` file, which the page also offers as a download; the contest you came from
  is chosen already. There is no page per contest. The precinct files are checked to sum to the
  county files before they are written. The board's precinct files for 2010 through 2018 count
  election-day votes only (early, absentee and provisional ballots were counted by county), so
  those tables say so; from 2020 every way of voting is split by precinct. The 2020 primary has
  no precinct files. No precinct maps.
  While the 2026 general was being counted, its pages showed the board's unofficial results pages
  instead, as of each refresh: marked unofficial and incomplete, with "not yet counted" for
  canvasses a county had not reported, no winner marks, and the statewide ballot questions, with
  the newest snapshot on the Data page. The board posted the certified files on its election data
  page by 2026-12-05 (`published` in the registry), and those pages and files gave way to the
  certified ones; the snapshots stay in `data/results_unofficial/` and the database, where the
  turnout comparison reads them.
- **Ballots** (under the Results menu, at `/results/ballots/`): how voters marked their ballots,
  from the board's cast vote records. A hub lists each election with cards read; each election's
  page has, for a general, the split tickets on the first card by county with a map and each
  office pair crossed statewide and by county, and for every election the contests most often
  left blank or overvoted. A comparison page (`/results/ballots/compare/`) sets any two generals
  side by side: each county's split share in both and the change in points, and its straight
  Democratic and straight Republican shares with an arrow for the way each moved; a picker
  chooses the pair, which rides in the address (`?from=gg22&to=gg26`). Two more pages carry the
  analyses: the ticket gap in the
  2026 general (`/results/ballots/ticket-gap-2026/`) and the Hogan-Trump voters of 2024
  (`/results/ballots/hogan-trump-2024/`), each linking its write-up in `docs/`. The pages read
  only the committed CSVs in `data/cvr/` (see "Cast vote records" below), never the database.
- **Young voters**: how many 18-to-22-year-olds registered for the first time from January 1 to the
  snapshot date, against the same stretch of earlier election years, which party they choose, and how it
  differs by county. Earlier years are undercounted because voters leave the list, so the page measures
  that between the earliest and newest snapshots and shows the comparison both ways.
- **Voter file comparison**: how the totals moved between the two newest snapshots (February 2025 and
  August 2026; each earlier pair has its own page),
  by party, county and age, set beside the State Board's monthly reports, plus how many voters from each
  registration year are still on the list. It compares counts only and says so.
- **Reports**: the SBE's Recent Reports page as a directory, each document summarized with its date,
  author and who required it, and pages for the two whose numbers are read: precincts and polling
  places in the 2026 primary by county, and the Schaefer Center's wait times by county (the 2012 and
  2014 figures are the study's model estimates, and the page says so).
- **Data**: every CSV and JSON file as a download, each with its provenance file, plus all months of each
  table combined into one file with a `source_id` on every row.
- **About**: every source document, with a link to the original (the results files are summarized
  per election, with a link to the board's election data page).

> **Participation is not turnout.** The voter file lists the people registered today. Voters who
> have since moved, died or been removed are missing, so past elections are undercounted: the
> file holds about 87% of the 2022 electorate and 99% of the 2026 one. The site labels these
> figures "participation among current voters" and shows the gap next to them. For official
> turnout, use the SBE's published results.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and Python 3.13 (uv installs it if needed). The
repository holds everything the site is built from, so there is nothing to download.

```bash
git clone git@github.com:NewsAppsUMD/skipjack.git
cd skipjack
uv sync
make build-db    # builds skipjack.db from the CSV and JSON files in data/
make serve       # http://127.0.0.1:8000
```

In a checkout, `uv sync` installs everything, the PDF parsers and the web stack included. The
data commands (`skipjack get`, `skipjack list`) need neither: installed on its own, skipjack
brings only httpx, polars and python-calamine, and the `pdf` and `web` extras add the rest.

## Commands

| Command | What it does |
|---|---|
| `make fetch` | Download any new monthly report PDFs from the SBE into `archives/` |
| `make parse` | Parse the PDFs into CSVs under `data/voter_registration/`, checking each one |
| `make turnout` | Snapshot the press-room turnout files (`turnout-fetch`, `turnout-parse`) into `data/turnout/` |
| `uv run skipjack turnout-backfill PATH` | Archive the daily mail-in sent-and-returned workbooks in a local clone of maryland_git_scraping (its `absentee/` folder), under each report's printed date; `turnout-parse` then writes them |
| `make results` | Download and parse the SBE's county results files (`results-fetch`, `results-parse`) into `data/results/`; `uv run skipjack results-fetch --election GP26` does one election |
| `make results-unofficial` | Snapshot and parse the board's running count of the 2026 general (`unofficial-fetch`, `unofficial-parse`) into `data/results_unofficial/`; does nothing once the certified results are published |
| `make reports` | Archive the files on the SBE's Recent Reports page (`reports-fetch`) and parse the 2026 precinct reference and the wait-time tables into `data/reports/` (`reports-parse`) |
| `uv run skipjack reports-check` | Compare the SBE's Recent Reports page with the registry in `pipeline/reports.py` and list links that are new or gone |
| `make voterfile VOTERFILE_DIR="/path/to/voter files"` | Aggregate a statewide voter file into `data/voter_file/` |
| `make build-db` | Build `skipjack.db` from everything in `data/` |
| `make serve` | Run the site with auto-reload |
| `make site SITE_BASE=/skipjack` | Render the whole site as static files into `site/` |
| `make test` | Run the tests |
| `make turnout-model` | Run the R turnout forecast for the 2026 general and knit its report into `docs/` (see "Turnout model") |
| `make turnout-compare` | Compare the forecast with the certified count and knit the report again; leaves the forecast files alone |

`make all` runs fetch, parse and build-db. Results are not part of the daily workflow: run
`make results` once, and again when the board corrects a file. An election registered before
the SBE posts its files is marked unpublished in the registry (`pipeline/results.py`), and
`make results` skips it until `published` is flipped, as GG26 was until 2026-12-05. `results-fetch` and `results-parse` take
`--level county|precinct|questions|all` (default all). The board's precinct and question files
(about 270 MB) are archived under `archives/sbe/results-precinct/` and `results-questions/`,
recorded in `archives/manifest.csv`, and gitignored: `skipjack results-fetch` gets them again,
and a parse skips files already written from the same revision, so a clone without them still
builds. Parsed and gzipped they come to about 27 MB under `data/results/`; loaded, the
precinct tables take about 680 MB of `skipjack.db` (about 1 GB in all), and the site, with a
precinct page per county per election, is about 320 MB. Each make target wraps `uv run skipjack <command>`;
run `uv run skipjack --help` for the options.

## Pulling the data from the command line

`skipjack get` prints any of the published datasets as JSON (the default) or CSV. It needs
nothing but the package, not a checkout:

```bash
uvx --from git+https://github.com/NewsAppsUMD/skipjack skipjack get registration --county Howard --from 2024-01
```

| Command | What it prints |
|---|---|
| `skipjack list elections` / `counties` / `turnout GG26` | What there is to ask for |
| `skipjack get registration [--table monthly\|activity\|summary] [--county] [--party] [--from YYYY-MM] [--to YYYY-MM]` | Registration by month; `monthly` (the default) is active voters by county and party, `summary` is statewide |
| `skipjack get results --election GG22 [--county] [--office] [--party-file dem\|rep\|non\|all]` | An election's results by county; `--office` keeps offices containing the text |
| `skipjack get results --election PG24 --geography precinct --county Kent [--precinct 001-001]` | Results by precinct; without `--county`, every county's needs `-o FILE`, and a line per file read goes to stderr |
| `skipjack get questions --election PG24 [--geography county\|precinct] [--county] [--precinct]` | Certified ballot questions, For and Against by way of voting; `--precinct` needs `--county` |
| `skipjack get turnout --election GG26 [--family] [--geography] [--as-of latest\|all\|DATE] [--county]` | Turnout reports, by county unless `--geography` says otherwise; `--as-of all` is the day-by-day trend |
| `skipjack get county "Prince George's" [--section registration\|turnout\|results]` | A county's whole record in one document |

Every command takes `--format csv`, `-o FILE` and `--base-url` (a URL or a local `downloads/`
folder such as `site/downloads`; also the `SKIPJACK_URL` environment variable). Counties match
loosely: `"St. Mary's"`, `st-marys` and `"st marys"` are the same county.

JSON output is `{"meta": {...}, "rows": [...]}`. `meta` records where the rows came from
(`source_urls`), whether the figures are certified (`official`), the filters applied and, for
results and turnout, the snapshot (`as_of`). For turnout `as_of` is a date per report family,
or a list of dates with `--as-of all`; for results it is the running count's snapshot, and null
once the results are certified. CSV output is the rows alone.

`get county` without `--section` prints the county's document itself, with `meta` first and the
sections after it rather than a `rows` list; its `official` says which sections are certified.
CSV needs `--section`, which prints that one section as rows.

The columns differ by election. Certified results use party codes (`DEM`) and a `*_votes`
column for each way of voting; a general election also has an `*_against` column beside each,
filled for contests decided for and against, such as judicial retention, and a primary does not. The running count of the
2026 general uses party names (`Democratic`) and `early`, `election_day`, `mail_in`,
`provisional` and `total`. Precinct rows add `precinct` (`DDD-PPP`, as the board numbers them within
a county, which is why `--precinct` needs `--county`), `congressional` and `legislative` (blank in
2010). Ballot-question rows have `question` (an all-digit number without leading zeros, `1`; others
as printed, `A`), `how_it_runs` (the board's `State`, `County`, or `Ed` for one election district's question), and per way of voting
`*_votes` (For) and `*_against` (Against), plus `*_third` and `total_third` where the board printed
a third choice (2016-2020). From the 2026 general on, `question_type` (`Constitutional Amendment`,
`Bond Issue`, `Charter Amendment`, `County Ordinance`), `title` (the chapter and short title) and
`text_url` (the ballot text) follow `question`. They come from the last snapshot of the board's
unofficial results pages, since the certified files print none; each county's titled questions
must be exactly its certified ones. Earlier elections' files do not have these columns. Through 2018 a precinct pull's totals are election-day votes, and
`meta` has a note saying so. The precinct files are published gzipped (`.csv.gz`); `skipjack get`
decompresses them. Turnout rows are long: one `measure` and its `value` per row.

By default the data comes from this site's published files, which have been through the checks
described under "Accuracy". `--source sbe` instead downloads the State Board's own file and
parses it on the spot, for results and turnout only. It reflects the board's file as of that
moment and fails rather than fall back if the board's file is missing or does not parse. `meta`
then has `notes` when it skipped a file and why. Results are checked row by row but not against
the statewide totals, and their `meta` has `checks` saying so; they come from the board only
once they are certified. Turnout needs `--family` and gets only the board's current file, so `--as-of`
does not apply. Turnout reports the board publishes as PDF need the PDF reader:
`skipjack[pdf]`.

A failed command prints a one-line `error:` and exits 2. When a file is not shaped as expected,
`SKIPJACK_DEBUG=1` shows the traceback instead.

`uv sync --no-dev` in a checkout, or `pip install git+https://github.com/NewsAppsUMD/skipjack`,
gives the light install: the data commands work, and the pipeline commands say which extra
they need (`skipjack[pdf]` or `skipjack[web]`).

## How it works

```
SBE website ──fetch──▶ archives/          original PDFs; SHA-256 of each in manifest.csv
                           │
                         parse             tables read with natural-pdf (OCR where a PDF's
                           │               fonts are scrambled), then checked against the
                           ▼               report's own totals
                         data/             a CSV plus a *_provenance.json for every file
                           │
                       build-db
                           ▼
                      skipjack.db ──▶ FastAPI site
                           └───────▶ build-site ──▶ site/ ──▶ GitHub Pages

SBE election data pages ──results-fetch──▶ archives/sbe/results/ ──results-parse──▶ data/results/
                                                          (county CSVs; statewide totals checked
                                                          against the board's breakdown files)

voter file (kept outside the repo) ──voterfile──▶ data/voter_file/<snapshot>/*.json
```

### Accuracy

Nothing is written until it adds up. Each report is reconciled against its own printed totals:
party columns must sum to each county's total, and counties must sum to the statewide row. A
month that does not reconcile fails instead of publishing a wrong number.

Sixteen reports contain arithmetic errors in the State Board's own tables, mostly a row total of
0 beside non-zero party counts. Each was checked against the PDF and is recorded with a note in
[`data/voter_registration/source_discrepancies.csv`](data/voter_registration/source_discrepancies.csv).
Any new mismatch fails the parse until someone checks the PDF and adds a row. The site lists them on its errata page.

### Provenance

Every data file has a sidecar, for example `2026-08_provenance.json`, recording the source URL,
when it was fetched, the SHA-256 of the original, when it was parsed, the parser version, whether
the text was read directly or by OCR, and the checks that passed.

## Data files

```
data/voter_registration/monthly/YYYY-MM.csv    report_date, county, party, active_voters, party_name
data/voter_registration/activity/YYYY-MM.csv   report_date, county, measure, party, value
data/voter_registration/summary/YYYY-MM.csv    report_date, section, category, party, value
data/turnout/<election>/<family>/<geography>/<as-of>.csv   one press-room snapshot
data/results/<CODE>/county/<NN>-<county>-<party>.csv   one county's results file
data/results/<CODE>/precinct/<NN>-<county>-<party>.csv.gz   that county's results by precinct
data/results/<CODE>/questions/county/<NN>-<county>.csv   one county's ballot questions
data/results/<CODE>/questions/precinct/<NN>-<county>.csv.gz   that county's questions by precinct
data/results_unofficial/<CODE>/<snapshot>/county/<NN>-<county>.csv   one county's running count
data/voter_file/<snapshot>/*.json              suppressed aggregates, plus snapshot.json
data/cvr/<CODE>/*.csv                          county aggregates of the cast vote records
data/cvr/analyses/<analysis>/*.csv             the ticket gap and Hogan-Trump analyses' tables
data/reports/precincts_gp26.csv                one row per 2026 primary precinct: polling place, districts, voters by party
data/reports/polling_places_gp26.csv           one row per polling place (a building: name and address)
data/reports/wait_times.csv                    the Schaefer Center's wait times by county (estimated and observed)
```

Combined files for the whole history (`registration_monthly_all.csv`, `registration_activity_all.csv`
and `registration_summary_all.csv`) are built from the database when the site is built and are not
stored in `data/`.

Some reports leave a category's row out in months when it has nothing to report (same-day
registration, for instance). The trend pages count a missing row as zero from the month the category
first appears, and a value printed as NA as unknown.

Party codes change over time (Americans Elect and Bread and Roses appear for a few years), so
columns are read from each report's header rather than from a fixed list.

## The voter file

The statewide voter list is sold by the SBE to applicants who agree to use it only for purposes
related to the electoral process. It is row-level personal data, so it is **never stored in this
repository**. `skipjack voterfile` reads it from a folder outside the project and writes only
aggregates:

```bash
make voterfile VOTERFILE_DIR="/path/to/voter files"
```

An older export may be a single file with no readme. Point the command at the file and give its date:

```bash
uv run skipjack voterfile --path /path/to/export.txt --snapshot-date 2024-09-11
```

With no readme there is no record count to check, so only the malformed-row limit applies, and the
snapshot's notes say so. Election columns dated after the snapshot are ignored, because an export made
before an election has an empty column for it.

- Counts of 1 to 9 voters are hidden, and no output contains a name, ID or birth date.
- The command refuses to write unless the row count matches the file's readme, allowing for a few
  malformed lines.
- A test runs before every deploy to confirm the committed aggregates follow these rules.

### Estimated race

Maryland's voter file has no race field. `/voters/race/` shows **estimated** race, made from each
voter's surname, first and middle names and ZIP code with Bayesian Improved Surname Geocoding
([wru](https://github.com/kosukeimai/wru), run from R). The estimate for a voter is a set of
probabilities that never leaves your machine; only expected counts by county, district, party and age
are published, rounded and suppressed like every other cell. Three steps, all outside the repository:

```bash
# once: a free Census API key (api.census.gov/data/key_signup.html) and the R packages
export CENSUS_API_KEY=...
Rscript -e 'install.packages(c("wru", "tidycensus", "jsonlite"))'   # wru fetches its name lists on first use

make race VOTERFILE_DIR="/path/to/voter files" RACE_DIR="/path/outside/the/repo/race"
```

`make race` writes the slim name-and-ZIP input (`skipjack race-input`), runs
`scripts/race/predict_race.R`, then rebuilds the snapshot with `--race-predictions`. The R step also
saves the 2020 Census voting-age population by county to `archives/census/`, which the page uses to
show how far the estimates sit from the Census.

## Cast vote records

The board's cast vote records (CVRs) show how each ballot card was marked in every contest. For
GG22, PP24, PG24, GP26 and GG26 they are zips of `.xlsx` workbooks, 8.5 GB in all; put them in
`cvr-data/` (gitignored) and run `make cvr`, after `make results`:

```bash
uv run python scripts/cvr/read.py          # the zips -> cvr-data/derived/<CODE>/*.parquet
uv run python scripts/cvr/candidates.py    # each candidate's party; CVR against certified votes
uv run python scripts/cvr/undervotes.py    # undervotes, overvotes, write-ins in every contest
uv run python scripts/cvr/tickets.py       # straight and split tickets in GG22, PG24 and GG26
```

Each takes election codes to run fewer. The county CSVs go to `data/cvr/<CODE>/`;
`data/cvr/README.md` defines every column and lists where the CVRs differ from the certified
count. GG22 and GG26 ballots are two or three cards with nothing tying them together, so
ticket-splitting is measured within a card.

Two analyses read them: `scripts/ticket_gap/` (did the minor-party tickets explain Moore's gap in
GG26?) and `scripts/hogan_trump/` (who split their 2024 ballots between Trump and Hogan?). Each
writes its CSVs and a `tables.md` to `data/cvr/analyses/<analysis>/`; the write-ups are
`docs/ticket-gap-2026.md` and `docs/hogan-trump-2024.md`.

The site's Ballots pages (`/results/ballots/`) read these files, and every CSV under `data/cvr/`
(the analyses' included) and each election's `provenance.json` is published under
`/downloads/cvr/`. An analysis's page is built only when the files it reads are committed.

## Turnout model

`scripts/turnout_model/` is an R model of turnout in the November 3, 2026 general election: ballots
cast and turnout rates by county and party group (Democrats, Republicans, everyone else), summed to
the state. It brackets 2026 between the 2022 and 2018 midterms and picks a central blend with a
written rule fed by registration, mail-in requests, the primary and the ballots banked before
election day (early votes and mail returns against 2022 at the same point). Its mode split starts
from the early votes and mail ballots already cast, and it adds same-day registrants beyond 2022's
level. Polls are only a cross-check. `docs/simple-turnout-model.md` walks through a much simpler
version, with and without the ballots already cast.

```bash
make build-db
make turnout-model
```

`make turnout-model` runs the four scripts (about three minutes, most of it the model fit) and knits
`scripts/turnout_model/report.Rmd`. It needs R 4.4 with the renv project in `scripts/turnout_model/`
(`renv::restore()` there on a new machine) and pandoc; it uses RStudio's pandoc unless you pass
`PANDOC_DIR=/dir/with/pandoc`. Inputs land in `data/turnout_model/inputs/` and the forecast in
`data/turnout_model/gg26/`, each file with a provenance JSON. The report is
`docs/turnout-model-2026.html`, with a short summary in `docs/turnout-model-2026.md`.
`scripts/turnout_model/README.md` explains every file and the level rule.

The site publishes the forecast at `/turnout/forecast/` (under the Turnout menu), read straight
from the committed CSVs in `data/turnout_model/gg26/`, with the knitted report at
`/turnout/forecast/report/` and every model input and output CSV offered for download. The
page changes only when the model is rerun and its outputs committed; the daily snapshots do not
move it.

Do not run `make turnout-model` after election day: it would rebuild the forecast from
post-election snapshots. The target refuses to run once
`data/turnout_model/gg26/comparison_statewide.csv` exists, unless `FORCE=1` is passed.
`make turnout-compare` (after `make build-db`) runs
`scripts/turnout_model/05_compare.R`, which sets the committed forecast against the board's
certified 2026 general turnout reports (ballots cast in the county canvass, by mode; the
certified eligible active voters; and the official turnout by party and county, for the party
mix) and writes `comparison_statewide.csv`, `comparison_county.csv`, `comparison_party.csv` and
`comparison_inputs.csv` to `data/turnout_model/gg26/`, then knits the report.

## Publishing

`.github/workflows/pages.yml` publishes the site on every push to `main`. It installs from the
lock file, builds the database, runs the tests, builds the site, and deploys only if all of that
passes. A run takes about 6½ minutes, most of it the tests (about 4 minutes); the job's limit
is 20. One-time setup: in the repository's **Settings > Pages**, set the source to
**GitHub Actions**.

During a campaign, `.github/workflows/turnout-daily.yml` snapshots the press-room turnout
files once a day (fetch, parse, build, test), commits what changed, and pushes — then
starts the Pages workflow itself, because GitHub ignores pushes made by a workflow's own
token. It has been off since 2026-12-06, after GG26 was certified (`gh workflow disable`; the
file is unchanged, and `gh workflow enable turnout-daily.yml` turns it back on for the next
campaign). Still unposted when it was turned off: GG26's by-party turnout workbooks (their pdf prints
are read in their place) and GP26's official-turnout and eligible files. `make turnout` runs the fetching and parsing by hand: commit and push what it
produces, and — because your push is a person's push — `pages.yml` runs on its own.

Pages sites are public, even for a private repository.

## Project layout

```
src/skipjack/
  cli.py              the `skipjack` command
  models.py           SQLite schema
  pipeline/           fetch, vrar (PDF parsing), turnout (press-room stats), results (county
                      and precinct results, ballot questions), voterfile,
                      provenance, build_db
  web/                FastAPI app, routes, templates, static files, static_site.py
data/                 the committed CSV and JSON, with provenance files
archives/             original PDFs and the download manifest
scripts/cvr/           cast vote records: reader, candidate matching, county aggregates
scripts/ticket_gap/, scripts/hogan_trump/
                      the two CVR analyses; they write to data/cvr/analyses/
scripts/turnout_model/
                      R turnout forecast for the 2026 general (renv project) and its report
tests/                pytest suite; the voter file tests use made-up data
.github/workflows/    GitHub Pages deploy; the daily turnout snapshot (off)
```

## License

Code is released under the [MIT License](LICENSE). The data files are licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): please credit the Maryland State
Board of Elections as the source.
