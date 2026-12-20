"""SQLite schema definitions for skipjack.db."""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    source_url TEXT NOT NULL,
    source_name TEXT NOT NULL,
    document_title TEXT,
    fetch_date TEXT NOT NULL,
    sha256 TEXT,
    extraction_method TEXT,
    checks_json TEXT,
    notes TEXT
);

-- TOTAL ACTIVE REGISTRATION, one row per county x party.
CREATE TABLE IF NOT EXISTS voter_registration (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    report_date TEXT NOT NULL,
    county TEXT NOT NULL,
    party TEXT NOT NULL,
    party_name TEXT NOT NULL,
    active_voters INTEGER NOT NULL
);

-- County-level monthly activity: address_changes, name_changes, confirmation_mailings,
-- inactive (party is NULL), and party_affiliation_changes_from (party = the old party).
CREATE TABLE IF NOT EXISTS registration_activity (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    report_date TEXT NOT NULL,
    county TEXT NOT NULL,
    measure TEXT NOT NULL,
    party TEXT,
    value INTEGER NOT NULL
);

-- Statewide summary: section is new_registration (category = method, party may be
-- DUPS for duplicate applications) or removal (category = reason).
-- value is NULL where the report prints NA.
CREATE TABLE IF NOT EXISTS registration_summary (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    report_date TEXT NOT NULL,
    section TEXT NOT NULL,
    category TEXT NOT NULL,
    party TEXT NOT NULL,
    value INTEGER
);

-- Aggregates from a statewide voter file snapshot (see pipeline/voterfile.py).
CREATE TABLE IF NOT EXISTS voter_file_snapshots (
    snapshot_date TEXT PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    meta_json TEXT NOT NULL
);

-- One row per cell of every metric. Columns a metric does not use are NULL.
-- count is NULL where the cell was suppressed (1 to suppress_below - 1 voters).
-- eligible is the number of registrants eligible for the election (turnout metrics).
-- race is an estimate (BISG); count is then an expected number and voters the registrants in
-- the cell (race metrics).
CREATE TABLE IF NOT EXISTS voter_file_counts (
    id INTEGER PRIMARY KEY,
    snapshot_date TEXT NOT NULL REFERENCES voter_file_snapshots(snapshot_date),
    metric TEXT NOT NULL,
    county TEXT,
    party_group TEXT,
    party TEXT,
    status TEXT,
    election TEXT,
    age_band TEXT,
    generation TEXT,
    reg_year INTEGER,
    district_type TEXT,
    district TEXT,
    gender TEXT,
    voter_type TEXT,
    eligible_elections INTEGER,
    reg_window TEXT,
    reg_week INTEGER,
    race TEXT,
    count INTEGER,
    eligible INTEGER,
    voters INTEGER
);

CREATE INDEX IF NOT EXISTS idx_vfc_metric ON voter_file_counts(snapshot_date, metric, county);

CREATE INDEX IF NOT EXISTS idx_vreg_date ON voter_registration(report_date);
CREATE INDEX IF NOT EXISTS idx_vreg_county ON voter_registration(county);
CREATE INDEX IF NOT EXISTS idx_vreg_party ON voter_registration(party);
CREATE INDEX IF NOT EXISTS idx_vreg_county_date ON voter_registration(county, report_date);
CREATE INDEX IF NOT EXISTS idx_activity_date ON registration_activity(report_date, measure);
CREATE INDEX IF NOT EXISTS idx_summary_date ON registration_summary(report_date, section);

-- A press-room turnout stat file snapshot (one row per archived revision).
CREATE TABLE IF NOT EXISTS turnout_sources (
    source_id TEXT PRIMARY KEY,
    election TEXT NOT NULL,
    family TEXT NOT NULL,
    geography TEXT NOT NULL,
    as_of TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_name TEXT NOT NULL,
    document_title TEXT,
    fetch_date TEXT NOT NULL,
    sha256 TEXT,
    extraction_method TEXT,
    checks_json TEXT,
    notes TEXT
);

-- One cell of one turnout snapshot: mail-in requests by delivery method, or
-- ballots sent / received / accepted by party, per county or district.
CREATE TABLE IF NOT EXISTS turnout_counts (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES turnout_sources(source_id),
    as_of TEXT NOT NULL,
    election TEXT NOT NULL,
    family TEXT NOT NULL,
    geography TEXT NOT NULL,
    county TEXT,
    district TEXT,
    category TEXT NOT NULL,
    party TEXT NOT NULL,
    measure TEXT NOT NULL,
    value INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turnout_counts_asof
    ON turnout_counts (election, family, geography, as_of);

-- One candidate's county-level result in one contest (a row of the SBE's county results CSV).
-- party_file is dem / rep / non for a primary and all for a general. district is text ('' when
-- the contest has none), with leading zeros dropped from numeric districts. winner and write_in
-- are 0/1, winner always the SBE's own Y flag. total_against is set only for judges'
-- retention questions.
CREATE TABLE IF NOT EXISTS results_county (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    election TEXT NOT NULL,
    county TEXT NOT NULL,
    party_file TEXT NOT NULL,
    office TEXT NOT NULL,
    district TEXT NOT NULL,
    candidate TEXT NOT NULL,
    party TEXT,
    winner INTEGER NOT NULL,
    write_in INTEGER NOT NULL,
    total_votes INTEGER NOT NULL,
    total_against INTEGER
);

-- A results_county row's votes by vote type (stem as the registry names it, e.g. early,
-- election_night, mail_in_1). votes_against is NULL where the SBE left it blank (all primaries).
CREATE TABLE IF NOT EXISTS results_votes (
    result_id INTEGER NOT NULL REFERENCES results_county(id),
    vote_type TEXT NOT NULL,
    votes INTEGER NOT NULL,
    votes_against INTEGER
);
CREATE INDEX IF NOT EXISTS idx_results_county_contest
    ON results_county (election, office, district, party_file);
CREATE INDEX IF NOT EXISTS idx_results_county_county ON results_county (election, county);
CREATE INDEX IF NOT EXISTS idx_results_votes_result ON results_votes (result_id);

-- One candidate's certified result in one precinct (a row of the board's precinct results
-- files), checked by the parser against the county file it sums to. precinct is 'DDD-PPP';
-- congressional and legislative are the board's district codes for the precinct ('' in 2010).
-- The 2010-2018 files carry election-night votes only, so total_votes there is the precinct's
-- election-night votes, not its whole vote. district is normalized as in results_county.
CREATE TABLE IF NOT EXISTS results_precinct (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    election TEXT NOT NULL,
    county TEXT NOT NULL,
    party_file TEXT NOT NULL,
    precinct TEXT NOT NULL,
    congressional TEXT NOT NULL,
    legislative TEXT NOT NULL,
    office TEXT NOT NULL,
    district TEXT NOT NULL,
    candidate TEXT NOT NULL,
    party TEXT,
    winner INTEGER NOT NULL,
    write_in INTEGER NOT NULL,
    total_votes INTEGER NOT NULL,
    total_against INTEGER
);

-- A results_precinct row's votes by vote type, as results_votes is for results_county.
CREATE TABLE IF NOT EXISTS results_precinct_votes (
    result_id INTEGER NOT NULL REFERENCES results_precinct(id),
    vote_type TEXT NOT NULL,
    votes INTEGER NOT NULL,
    votes_against INTEGER
);
-- One index: the county pages and the precinct picker ask by election and county (and contest).
-- Indexes by precinct and by office cost ~190 MB over every election and nothing queries them.
CREATE INDEX IF NOT EXISTS idx_results_precinct_contest
    ON results_precinct (election, county, party_file, office, district);
CREATE INDEX IF NOT EXISTS idx_results_precinct_votes_result
    ON results_precinct_votes (result_id);

-- A ballot question's certified result in one county (geography 'county', precinct and the
-- district columns NULL) or one precinct (geography 'precinct'; congressional and legislative ''
-- in 2010). question is the board's number with a numeric one's leading zeros dropped ('01' and
-- '1' are both '1'; a county's own questions are lettered, 'A', and Garrett's 'A 002 000' stays
-- as printed); how_it_runs is as printed ('State', 'County', 'Ed'). total_votes is For,
-- total_against Against, total_third the third choice where the files print one (2016-2020,
-- NULL elsewhere and where blank). Through 2018 the precinct rows are election-night votes only,
-- so there total_third is the election-night third choice. winner is the board's flag as
-- printed (whether it marks the statewide or the county outcome is not documented).
-- question_type ("Constitutional Amendment", "Bond Issue"), title (chapter and short title) and
-- text_url (the ballot text) are from the board's unofficial results pages, which print them
-- and the certified files do not: only for an election whose unofficial count was tracked
-- (2026 general on), NULL otherwise.
CREATE TABLE IF NOT EXISTS results_questions (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    election TEXT NOT NULL,
    geography TEXT NOT NULL,
    county TEXT NOT NULL,
    precinct TEXT,
    congressional TEXT,
    legislative TEXT,
    question TEXT NOT NULL,
    question_type TEXT,
    title TEXT,
    text_url TEXT,
    how_it_runs TEXT NOT NULL,
    winner INTEGER NOT NULL,
    total_votes INTEGER NOT NULL,
    total_against INTEGER NOT NULL,
    total_third INTEGER
);

-- A results_questions row's votes by vote type: For, Against and the third choice (NULL where
-- not printed).
CREATE TABLE IF NOT EXISTS results_question_votes (
    question_id INTEGER NOT NULL REFERENCES results_questions(id),
    vote_type TEXT NOT NULL,
    votes INTEGER NOT NULL,
    votes_against INTEGER NOT NULL,
    votes_third INTEGER
);
CREATE INDEX IF NOT EXISTS idx_results_questions_county
    ON results_questions (election, county, geography);
CREATE INDEX IF NOT EXISTS idx_results_question_votes_question
    ON results_question_votes (question_id);

-- The board's unofficial running count while an election is canvassed (GG26): one row per
-- candidate, judge's Yes/No or question choice per table on a county page, per snapshot (the
-- board's Last refreshed time, e.g. 2026-11-04T160222). Kept apart from results_county, which
-- holds certified results only. kind is contest / retention / question; candidate_heading is
-- the judge for a retention; choice is Yes/No or For/Against; area is a sub-heading that is not
-- a vote-for line. total_votes is the board's printed total.
CREATE TABLE IF NOT EXISTS results_unofficial (
    id INTEGER PRIMARY KEY,
    source_id TEXT REFERENCES sources(source_id),
    election TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    last_refreshed TEXT NOT NULL,
    county TEXT NOT NULL,
    kind TEXT NOT NULL,
    office TEXT NOT NULL,
    district TEXT NOT NULL,
    area TEXT NOT NULL,
    vote_for INTEGER,
    seat_rule TEXT NOT NULL,
    candidate_heading TEXT NOT NULL,
    detail TEXT NOT NULL,
    text_url TEXT NOT NULL,
    precincts_reported INTEGER,
    precincts_total INTEGER,
    candidate TEXT NOT NULL,
    choice TEXT NOT NULL,
    party TEXT NOT NULL,
    write_in INTEGER NOT NULL,
    total_votes INTEGER NOT NULL
);

-- A results_unofficial row's votes by vote type (early, election_day, mail_in, provisional).
-- votes is NULL where the board printed NR, or a 0 in a canvass the county had not reported:
-- not yet counted, never zero.
CREATE TABLE IF NOT EXISTS results_unofficial_votes (
    result_id INTEGER NOT NULL REFERENCES results_unofficial(id),
    vote_type TEXT NOT NULL,
    votes INTEGER
);

-- Each county's canvasses in one snapshot, from the board's home page: complete / partial /
-- not_reported for early voting, election night, the two mail-in canvasses and provisional.
CREATE TABLE IF NOT EXISTS results_unofficial_status (
    source_id TEXT REFERENCES sources(source_id),
    election TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    county TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    precincts_reported INTEGER NOT NULL,
    precincts_total INTEGER NOT NULL,
    ev TEXT NOT NULL,
    en TEXT NOT NULL,
    mib1 TEXT NOT NULL,
    prov TEXT NOT NULL,
    mib2 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_results_unofficial_contest
    ON results_unofficial (election, snapshot, office, district);
CREATE INDEX IF NOT EXISTS idx_results_unofficial_county
    ON results_unofficial (election, snapshot, county);
CREATE INDEX IF NOT EXISTS idx_results_unofficial_votes_result
    ON results_unofficial_votes (result_id);

-- The Maryland Manual's officeholders (NewsAppsUMD/maryland-manual, data/officials.csv),
-- verbatim: every column TEXT, as published. skipjack.web.incumbents reads it for the 2026
-- elections' incumbents.
CREATE TABLE IF NOT EXISTS officials (
    source_id TEXT REFERENCES sources(source_id),
    id TEXT,
    person_id TEXT,
    person_id_method TEXT,
    name_full TEXT,
    name_first TEXT,
    name_middle TEXT,
    name_last TEXT,
    name_suffix TEXT,
    nickname TEXT,
    office_title TEXT,
    role TEXT,
    role_note TEXT,
    body_name TEXT,
    parent_body TEXT,
    jurisdiction_level TEXT,
    jurisdiction TEXT,
    jurisdiction_id TEXT,
    branch TEXT,
    record_type TEXT,
    selection_method TEXT,
    appointing_authority TEXT,
    selection_text TEXT,
    party TEXT,
    party_source TEXT,
    district TEXT,
    counties TEXT,
    term_length_years TEXT,
    term_start TEXT,
    term_start_title TEXT,
    term_end_year TEXT,
    is_vacancy TEXT,
    is_ex_officio TEXT,
    note TEXT,
    bio_url TEXT,
    source_url TEXT,
    evidence TEXT,
    page_date TEXT
);

-- Hand-checked corrections to the incumbents' name matching (data/officials/
-- incumbent_overrides.csv): a roster person and a ballot candidate the matcher pairs that are
-- not the same person, or that could not be confirmed to be.
CREATE TABLE IF NOT EXISTS official_overrides (
    person_id TEXT NOT NULL,
    election TEXT NOT NULL,
    candidate TEXT NOT NULL,
    decision TEXT NOT NULL,
    note TEXT NOT NULL
);

-- Current members of Congress (unitedstates/congress-legislators, legislators-current.csv),
-- verbatim: every column TEXT. skipjack.web.incumbents reads Maryland's House members for the
-- 2026 elections' incumbents.
CREATE TABLE IF NOT EXISTS congress_members (
    source_id TEXT REFERENCES sources(source_id),
    last_name TEXT,
    first_name TEXT,
    middle_name TEXT,
    suffix TEXT,
    nickname TEXT,
    full_name TEXT,
    birthday TEXT,
    gender TEXT,
    type TEXT,
    state TEXT,
    district TEXT,
    senate_class TEXT,
    party TEXT,
    url TEXT,
    address TEXT,
    phone TEXT,
    contact_form TEXT,
    rss_url TEXT,
    twitter TEXT,
    twitter_id TEXT,
    facebook TEXT,
    youtube TEXT,
    youtube_id TEXT,
    mastodon TEXT,
    bioguide_id TEXT,
    thomas_id TEXT,
    opensecrets_id TEXT,
    lis_id TEXT,
    fec_ids TEXT,
    cspan_id TEXT,
    govtrack_id TEXT,
    votesmart_id TEXT,
    ballotpedia_id TEXT,
    washington_post_id TEXT,
    icpsr_id TEXT,
    wikipedia_id TEXT
);

-- The board's Recent Reports page (press_room/reports.html), one row per link, from the
-- registry in skipjack.pipeline.reports. date is ISO, as precise as the document gives it.
CREATE TABLE IF NOT EXISTS reports (
    slug TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    report_group TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    source_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    date TEXT,
    author TEXT,
    pages INTEGER,
    summary TEXT NOT NULL,
    required_by TEXT,
    data TEXT
);

-- The 2026 primary's State Precinct Reference: one row per precinct (DDD-PPP, as the results
-- files write it), its polling place and districts, and its voters by party as the workbook
-- counts them. A precinct with pieces in two districts lists both, space-separated.
CREATE TABLE IF NOT EXISTS report_precincts (
    source_id TEXT REFERENCES sources(source_id),
    county TEXT NOT NULL,
    precinct TEXT NOT NULL,
    pieces INTEGER NOT NULL,
    place_id TEXT NOT NULL,
    legislative TEXT,
    congressional TEXT,
    councilmanic TEXT,
    dem INTEGER NOT NULL,
    rep INTEGER NOT NULL,
    non INTEGER NOT NULL,
    voters INTEGER NOT NULL,
    PRIMARY KEY (county, precinct)
);

-- One row per polling place in that workbook (a building: its name and address).
CREATE TABLE IF NOT EXISTS report_polling_places (
    source_id TEXT REFERENCES sources(source_id),
    county TEXT NOT NULL,
    place_id TEXT NOT NULL,
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    city TEXT,
    zip TEXT,
    building_type TEXT,
    college_nearby INTEGER NOT NULL,
    college_name TEXT,
    precincts INTEGER NOT NULL,
    voters INTEGER NOT NULL
);

-- The Schaefer Center's wait times by county: basis 'estimated' rows are Table 7 of the 2014
-- study (its model's count of voters waiting over 30 minutes, 2012 and 2014 generals); basis
-- 'observed' rows are Tables 12 and 13 of the 2016 study (minutes from joining the line to
-- casting a ballot, four jurisdictions). period is 'early' or 'election_day'.
CREATE TABLE IF NOT EXISTS report_wait_times (
    source_id TEXT REFERENCES sources(source_id),
    study TEXT NOT NULL,
    election TEXT NOT NULL,
    county TEXT NOT NULL,
    period TEXT NOT NULL,
    basis TEXT NOT NULL,
    voted INTEGER,
    waited_over_30 INTEGER,
    share_over_30 REAL,
    median_minutes REAL,
    mode_minutes REAL,
    range_minutes REAL
);
"""
