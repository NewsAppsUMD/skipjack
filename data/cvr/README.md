# Cast vote records: county aggregates

Built by `make cvr` (the scripts in `scripts/cvr/`) from the State Board's cast vote records
(CVRs) for the 2022 general (GG22), the 2024 presidential primary (PP24), the 2024 general
(PG24), the 2026 primary (GP26) and the 2026 general (GG26). The CVR workbooks themselves are
8.5 GB of zips and are not committed; `provenance.json` in each folder lists every workbook
read, with its sha256 and card count.

A CVR is one row per ballot **card**: the precinct, the ballot style and every contest slot's
mark. It has no voter information, no party for any candidate and no vote method (early, mail,
election day), so nothing here can be split by method.

## Files

| File | One row per | What it holds |
|---|---|---|
| `candidates.csv` | county, contest, candidate | the CVR's name, the certified candidate and party it was matched to, CVR votes and certified votes |
| `reconciliation.csv` | county, contest | CVR votes against certified votes, write-ins left out |
| `write_ins.csv` | county, contest | "or write-in:" marks in the CVR against the certified write-ins |
| `contest_marks.csv` | county, contest | undervotes, overvotes and write-in marks; a `Maryland` row sums the counties |
| `straight_ticket.csv` | county, card | general elections only: cards by straight or split ticket |
| `split_pairs.csv` | county, pair of offices, pair of choices | general elections only: one contest's choice crossed with another's |

`analyses/` holds the tables of the two analyses that read these aggregates, written by their
scripts: `analyses/ticket_gap/` (`scripts/ticket_gap/`, write-up `docs/ticket-gap-2026.md`)
and `analyses/hogan_trump/` (`scripts/hogan_trump/`, write-up `docs/hogan-trump-2024.md`),
each with a `tables.md` beside its CSVs.

The site's `/results/ballots/` pages read these files, and every CSV here and each
`provenance.json` is offered for download under `/downloads/cvr/`.

## Definitions

**A card has a contest** when the contest's columns are not blank on it. Rates in
`contest_marks.csv` are per card that has the contest.

- `undervoted_ballots`: no choice in the contest at all.
- `partial_undervote_ballots`: in a vote-for-N contest, at least one choice but fewer than N.
- `undervote_slots`: every slot left unused (N less the choices) on cards not overvoted. Most
  cards print "undervote" in an unused slot; some PG24 cards leave the cell empty instead
  (18,318 times in Frederick, a few thousand times in other large counties), and those
  count as unused too.
- `overvoted_ballots`: more choices than allowed. The CVR prints "overvote" in every slot of
  the contest; it is counted once per card.
- `write_in_marks`: "or write-in:" marks, one per oval. These are not the certified write-ins,
  which count only the write-ins tallied by name or as "Other Write-Ins".

**A contest is partisan** in a county when its certified candidates include both a Democrat
and a Republican. Uncontested races, judges, boards of education and questions are not.
`straight_ticket.csv` puts each card in one class by the parties of its choices in the
partisan contests on it, every choice in a vote-for-N contest counted:

- `no_partisan_votes`: partisan contests on the card, no choice in any of them;
- `one_partisan_contest`: a choice in only one, which can be neither straight nor split;
- `straight_dem`, `straight_rep`: choices in two or more, all for that party;
- `split`: at least one Democrat and at least one Republican;
- `other`: a minor-party candidate or a write-in with one major party only.

`straight_dem_complete` and `straight_rep_complete` are the straight cards that also chose in
every partisan contest on the card. The `_share` columns divide by the cards with choices in two
or more partisan contests (`cards_two_plus_contests`).

`split_pairs.csv` crosses offices on the same card (PG24: President with U.S. Senator and with
Congress; GG22 and GG26: Governor with Attorney General, Comptroller, Congress, State Senator
and County Executive, and in GG22 U.S. Senator). A choice is a party code, `write-in`,
`undervote` or `overvote`; `share` is of the cards in that county that have both contests.

## Caveats

- **GG22 and GG26 ballots are two or three cards, and nothing ties a card to the others of its
  ballot.**
  Card numbers that sit next to each other are not from the same ballot. So everything here is
  per card: a split between governor (card 1) and sheriff (card 2) cannot be seen. Card 1
  carries the statewide, congressional, legislative and most county contests. PP24, PG24 and
  GP26 are one card per ballot.
- **Some contests print as one column per seat.** In GG22 and GP26, House of Delegates
  District 36 has three columns, each with its own header and contest code, and each candidate
  appears in only one of them (the seat for their county). They are kept as the board prints
  them: three vote-for-1 rows in `contest_marks.csv`. Judicial retention contests with the same
  title are separate contests, one per judge.
- **The CVRs do not always equal the certified count.** `reconciliation.csv` says by how much,
  contest by contest. The CVRs are used as they are.
  - Most counties match exactly in most contests. In PG24 many counties' CVRs are a few votes
    short for President and U.S. Senator only; federal-only ballots counted by hand would
    explain that, though the board does not say so.
  - Wicomico's PG24 workbook is named `MIB2_CVR_11-15-24`, an export from before the count
    was finished, and holds about 4% fewer votes than were certified.
  - In PP24 Wicomico's CVRs hold about 105 more ballots on each party's side than were
    certified, Prince George's about 0.35% fewer, and Baltimore City's are a few dozen off.
  - In GP26 Baltimore City, Calvert, Frederick, Montgomery, Prince George's and Talbot are a
    little short.
  - Kent's GG22 workbook is named `MIB2_CVR_11-18-2022`, an export from before the count was
    finished: about 3% short (Moore 4,256 against 4,394 certified). Elsewhere in GG22 the
    gaps are a few votes.
  - In GG26 every county agrees in nearly every contest; Prince George's is short by up to 79
    votes in 34 contests. GG26's first cards number 2,291,476 against 2,295,318 ballots in the
    board's official turnout, between 0.02% (Cecil) and 0.32% (Prince George's) short.
- **Party comes from the certified results**, matched by name within a county and contest
  (tickets print "Moore-Miller" in the CVR and "Wes Moore and Aruna Miller" in the results),
  then by an identical vote total. `candidates.csv` says which (`matched_by`).
