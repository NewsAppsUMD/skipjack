# Down-ballot drop-off in Maryland's generals, 2022–2026

*From the board's cast vote records for the 2022, 2024 and 2026 generals. Rerun
`uv run python scripts/dropoff/analyze.py` after `make cvr`; every table below is in
`scripts/dropoff/out/tables.md`, with county and contest CSVs beside it.*

## The question

Maryland's general-election ballot runs from President or Governor down through the
legislature, county offices, judges, the school board and the ballot questions, two or three
cards long in a governor's year. How many voters stop marking choices along the way, and is
it the length of the ballot that wears them down or the kind of contest?

## Short answer

**Voters skip contests by kind, not by place on the ballot.** Almost everyone marks the top of
the ticket (98–99%) and a contested race for the legislature or a county office (93–97%).
About one in five leaves blank an uncontested race, a judge's retention or a board of
education race. The state questions, printed last, are left blank *less* often than the
school board and judges printed just above them.

- **Contested partisan races barely drop off.** In 2026, 2.1% left Governor, Comptroller or
  Attorney General blank, 2.8% a contested legislative race and 4.1% a contested county
  office.
- **Uncontested races lose a fifth of voters.** 14–21% left an uncontested race for the
  legislature or a county office blank in each election.
- **Judges and school boards are the real drop-off.** 17–22% skipped the retention vote for
  appellate judges, and 21–24% skipped a contested board of education race.
- **Questions recover.** 5.6–11.3% left a state question blank, below the board of education
  and retention votes that come before them on the ballot.
- **Few voters quit early.** On the first card of a 2026 ballot, 69% of voters marked every
  contest that offered a choice, and 1.9% marked Governor and then left half or more of the
  rest blank. Fewer than one in a thousand marked Governor alone.

## By kind of contest

Share of ballots that left the contest blank, Maryland. A blank contest has no choice and is
not overvoted; in a vote-for-several contest, one choice is enough not to count as blank.
Figures in brackets count county contests.

| Kind of contest | Race | 2022 | 2024 | 2026 |
|---|---|---|---|---|
| Top of the ticket | contested | 1.9% (96) | 1.4% (48) | 2.1% (72) |
| U.S. House | contested | 1.9% (33) | 4.3% (33) | 2.1% (33) |
| Legislature | contested | 3.4% (98) | | 2.8% (114) |
| Legislature | uncontested | 20.5% (70) | | 14.4% (46) |
| County and city offices | contested | 4.2% (109) | 7.3% (13) | 4.1% (110) |
| County and city offices | uncontested | 20.3% (108) | 16.9% (11) | 19.5% (110) |
| Appellate retention | yes or no | 22.4% (54) | 19.7% (93) | 17.4% (25) |
| Circuit and orphans' court judges | contested | 7.7% (8) | 17.5% (2) | 9.0% (12) |
| Circuit and orphans' court judges | uncontested | 24.8% (30) | 26.3% (10) | 22.2% (21) |
| Board of education | contested | 24.4% (53) | 20.9% (40) | 21.1% (44) |
| Board of education | uncontested | 32.2% (11) | 27.3% (11) | 30.6% (18) |
| State questions | for or against | 11.3% (120) | 5.6% (24) | 6.8% (72) |
| Local questions | for or against | 9.8% (65) | 10.1% (51) | 7.9% (48) |

- Top-ticket voting is nearly complete: 1.2% left President blank in 2024, 1.3% Governor in
  2022 and 1.4% in 2026.
- **The U.S. House race drops off more in a presidential year**: 4.3% left it blank in 2024,
  against about 2% in both governor's years, when it sits just under three statewide races.
- In 2026 two board of education contests had no candidate on the ballot (Garrett's district
  3 and Wicomico's district 1); 96% of voters left them blank. They are in `contests.csv` but
  left out of the table.

## Statewide contests in ballot order

The contests every county's ballot carried, in the order they are printed. Blank here includes
uncontested races.

| Order | 2026 | Blank | 2022 | Blank |
|---|---|---|---|---|
| 1 | Governor | 1.4% | Governor | 1.3% |
| 2 | Comptroller | 2.8% | Comptroller | 2.3% |
| 3 | Attorney General | 2.1% | Attorney General | 2.5% |
| 4 | U.S. Congress | 2.1% | U.S. Senator | 1.6% |
| 5 | State Senator | 7.4% | U.S. Congress | 1.9% |
| 6 | House of Delegates | 6.5% | State Senator | 9.6% |
| 7 | Appellate retention | 17.9% | House of Delegates | 10.1% |
| 8 | State's Attorney | 21.6% | Appellate retention | 22.4% |
| 9 | Clerk of the Circuit Court | 13.7% | State's Attorney | 18.9% |
| 10 | Register of Wills | 10.5% | Clerk of the Circuit Court | 14.8% |
| 11 | Sheriff | 11.9% | Register of Wills | 14.0% |
| 12 | Question 1 | 7.9% | Sheriff | 13.6% |
| 13 | Question 2 | 7.6% | Questions 1–5 | 4.4%–21.6% |
| 14 | Question 3 | 4.9% | | |

- The blank rate rises from the top of the ticket to the judges and falls again for the
  county offices and the questions. In 2026 the last contest on most ballots, Question 3,
  was left blank by 4.9%, fewer than any contest below U.S. Congress.
- **State's Attorney** (uncontested in most counties) is the most-skipped office on both
  ballots, after retention.
- In 2022, Question 4 (adult-use cannabis) was left blank by 4.4%, the fifth question by
  21.6%.
- In 2024 the statewide contests were President (1.2%), U.S. Senator (1.5%), U.S. Congress
  (4.3%), appellate retention (19.4%) and Question 1 (5.6%).

## By county

Blank rates in contested races and in questions and retention, 2026:

| County | Top of the ticket | Legislature | County and city offices | Appellate retention | Board of education | State questions |
|---|---|---|---|---|---|---|
| Allegany | 2.8% | 3.2% | 6.2% | 16.8% | 15.8% | 8.4% |
| Anne Arundel | 1.8% | 2.3% | 3.5% | 17.2% | | 6.5% |
| Baltimore City | 2.2% | 5.2% | 7.4% | 17.6% | 21.6% | 6.4% |
| Baltimore County | 2.4% | 3.3% | 4.7% | 19.6% | 27.6% | 7.7% |
| Calvert | 2.5% | 2.5% | 2.4% | 19.4% | 18.3% | 7.0% |
| Caroline | 2.2% | 2.1% | 1.7% | 15.3% | 15.6% | 7.1% |
| Carroll | 1.7% | 2.3% | 3.3% | 19.5% | 17.4% | 6.5% |
| Cecil | 2.1% | 3.0% | 3.5% | 22.9% | 24.8% | 7.5% |
| Charles | 1.4% | 2.0% | 2.8% | 11.0% | 18.7% | 3.9% |
| Dorchester | 2.4% | 1.6% | 2.9% | 15.1% | | 8.1% |
| Frederick | 2.0% | 2.3% | 3.3% | 22.3% | 16.3% | 7.3% |
| Garrett | 2.1% | 1.8% | 3.3% | 18.1% | | 7.8% |
| Harford | 1.8% | 2.2% | 2.6% | 14.0% | 19.8% | 5.4% |
| Howard | 2.1% | 2.7% | 10.9% | 18.3% | 20.3% | 6.0% |
| Kent | 2.7% | 3.1% | 2.0% | 18.8% | | 7.9% |
| Montgomery | 2.3% | 3.6% | 4.6% | 19.3% | 21.9% | 7.9% |
| Prince George's | 1.8% | 3.7% | 4.2% | 14.2% | 14.4% | 6.1% |
| Queen Anne's | 2.2% | 2.5% | 6.7% | 22.1% | 30.2% | 6.4% |
| Somerset | 2.0% | 4.1% | 1.7% | 15.8% | 14.1% | 8.7% |
| St. Mary's | 2.2% | 1.7% | 2.4% | 18.6% | 22.6% | 5.7% |
| Talbot | 2.4% | 1.6% | 1.3% | 19.8% | 17.1% | 7.2% |
| Washington | 2.2% | 2.2% | 3.8% | 18.7% | 16.4% | 8.2% |
| Wicomico | 1.9% | 2.9% | 3.2% | 15.2% | 22.4% | 6.9% |
| Worcester | 2.1% | 1.6% | 1.8% | 18.8% | 13.4% | 8.1% |
| **Maryland** | **2.1%** | **2.8%** | **4.1%** | **17.4%** | **21.1%** | **6.8%** |

A blank cell means the county had no contested race of that kind.

- **Charles and Prince George's voters skip judges least**: 11.0% and 14.2% left retention
  blank in 2026, against 22.9% in Cecil and 22.3% in Frederick. Both counties were lowest in
  2022 and 2024 too.
- **Board of education drop-off is highest in Queen Anne's** (30.2%) and Baltimore County
  (27.6%) and lowest in Worcester (13.4%). Montgomery's 28.4% led the state in 2022.
- **Howard's contested county executive race** was left blank by 12.9% of its voters, which
  is why its county-offices column stands out.
- Baltimore City drops off more than any other county in contested legislative races (5.2%),
  and more than any but Howard in contested county races (7.4%), though less than average on
  the questions.

## Ballots that stop early

Card 1 carries the top of the ticket. Counting only contests that offer a choice (contested
races, retention and questions), how many of them did each card leave blank?

| | 2022 | 2024 | 2026 |
|---|---|---|---|
| Cards | 2,031,618 | 3,060,984 | 2,291,476 |
| Contests with a choice per card | 13.1 | 11.2 | 11.3 |
| At least one left blank | 33.2% | 31.3% | 30.7% |
| Three or more left blank | 16.4% | 21.9% | 7.1% |
| Top of the ticket marked, then half or more blank | 2.7% | 12.6% | 1.9% |
| Top of the ticket only | 0.1% | 0.3% | 0.1% |

- **About two voters in three mark every real choice on the first card.**
- **2024 is the outlier**: one in eight voters marked President and then left half or more of
  the rest blank. Its card had few partisan races below Congress and three to five retention votes for
  appellate judges, which voters skip in blocks.
- Voters who mark the top of the ticket alone are rare: 1,915 cards in 2026 and 9,927 in
  2024.
- Per-county figures are in `scripts/dropoff/out/cards.csv`.

## Method notes

- **Ballot order** is the order of the CVR's columns, which follows the printed ballot (checked
  against Montgomery's 2026 ballot), card 1 first. Large counties split their CVRs into
  several files. A file holds only the contests that some card in it has, so the order comes
  from the county's file with the most contests.
- **Blank cells.** Most cards print "undervote" in a contest left blank, but some leave every
  cell of the contest empty, as if the contest were not on the card. That happens in every
  election and every county: 153,619 county contests on 2022 cards, 62,652 in 2024 and
  204,728 in 2026. So a contest's ballots are every card of the ballot styles that carry it,
  and a card that names no choice in it counts as blank. `data/cvr/<E>/contest_marks.csv`
  counts only the cards that name the contest, so its undervote rates run a little low (1–4%
  of the blanks are missing there).
- **Contested** means more candidates than seats, from `data/cvr/<E>/candidates.csv`.
  Retention and questions always offer a choice.
- **Cards.** A 2022 or 2026 ballot is two or three cards with nothing tying them together, so
  the per-ballot figures cover card 1 only. The 2024 ballot was one card.
- **Checks.** On the CVRs, 2026's Governor contest has 2,256,076 marked ballots and 35,400
  blank or overvoted; the certified count has 2,260,605 votes for Governor from 2,295,318
  voters (34,713 not counted for Governor). The CVR card 1 count is 3,842 short of turnout
  (`data/cvr/README.md`). Wicomico's 2024 and Kent's 2022 CVRs are pre-certification exports
  about 3–4% short.
- Primaries are left out: each party's ballot is different, and the 2026 primary's CVRs are in
  `data/cvr/GP26/contest_marks.csv`.
