# How unusual was a county's election, by its own history?

*From `skipjack.db`: certified results, monthly registration and the board's mail-in and
provisional reports, 2008–2026. Rerun `uv run python scripts/unusual/analyze.py` after
`make build-db`; it writes `scripts/unusual/out/measures.csv` (every county, election and
measure), `scores.csv` (every county-election) and `checks.md` (the tables below). For one
county-election in words: `uv run python scripts/unusual/analyze.py Charles GG26`.*

## The question

Was Charles County's 2026 general election out of the ordinary for Charles, and if so, how?
"Ordinary" here means against Charles's own earlier elections of the same kind, with
whatever moved the whole state taken out first.

## Short answer

**No. Charles's 2026 general was an ordinary one for Charles.** It scores 0.87, 12th of 24
counties in 2026 and more unusual than 40% of the county-generals scored since 2016. None
of its eight measures moved further than 95% of comparable moves. Its two largest moves:

- **A few more voters skipped the U.S. House race.** 0.7% of those who voted for governor
  left the House race blank, against 0.6% statewide. In its earlier governor-year generals
  Charles ran about a point *below* the state. That is a bigger move than 86% of
  comparable ones.
- **More ticket-splitting than usual.** Charles's county offices ran an average of 10.0
  points from Wes Moore's Democratic share (the orphans' court race 16.6 points), against
  5.7 for the median county. Earlier, Charles sat 1.5 points below the median. That is a
  bigger move than 74% of comparable ones.

Charles did turn out a little more (53.2% of active voters, 1.1 points above the state, where
it had averaged 1.4 below), vote early more, and lean further Democratic (a 49-point
margin, 14 points more Democratic than the state against 9 on average). Each of those is a
middling move by county standards: governor's races move a county's lean a lot, as Larry
Hogan's 2014 and 2018 wins showed. Measured against 2022 alone rather than the average of
2010–2022, Charles ranks 8th of 24, still in the middle.

Across 2026 the generals were quiet everywhere: no county moved beyond 95% of comparable
moves on more than one measure. The most unusual were Worcester (more ticket-splitting, a
less Democratic lean), Garrett (fewer provisional ballots rejected, a less Democratic lean)
and Allegany (more mail-in ballots rejected).

## The method

**1. Take out the state.** Each measure is the county's value against Maryland's, so a
year that moved all 24 counties flags none.

- Turnout, partisan lean, skipping the House race: the county minus the state, in points.
- Shares voting by mail and early, and rejection rates: the county's value as a multiple of
  the state's (its log, for the arithmetic). Mail voting went from a few percent to half
  the vote in 2020, and rejection rates from 2% to under 0.5%; a gap in points would widen
  with the level and flag every recent election.
- Ticket-splitting has no statewide value (county offices are on county ballots), so it is
  taken against the median county's.

**2. Compare with the county's own past.** The surprise is the relative value minus its
average over the county's earlier elections of the same cycle: governor-year generals
(2010, 2014, 2018, 2022 for 2026), presidential generals, governor-year primaries,
presidential primaries. At least two earlier elections are needed, so scoring starts with
the 2016 presidential and 2018 governor's elections.

**3. Rank the surprise.** A county has at most four earlier elections of a cycle, too few
to say how much it usually moves. So each move is ranked against every other county's
move on the same measure in the same kind of election, among counties of its size (three
bands of eight by active voters: small counties' rates swing more on a few votes). The
rank becomes a z on the normal scale: a move bigger than 95% of its pool is a z of about
2. That makes every measure count the same and keeps any one measure's wild years from
running the score.

**4. Score.** The root mean square of a county-election's z's. About 1 is ordinary; 1.34 or
more is the top tenth of the 241 county-elections scored, 1.5 or more the top twentieth. A measure the county-election lacks is left out, not
counted as zero; at least four measures are needed for a score.

## What it measures

| Group | Measure | Elections |
|---|---|---|
| Turnout | top-of-ticket votes ÷ active registered voters (the month before the election); in a primary, each major party's ballots ÷ its active voters | 2010 on |
| Lean | Democratic minus Republican share for governor or president | generals, 2008 on |
| How people voted | share of top-of-ticket votes cast by mail; share cast early | 2008 on (early voting from 2010) |
| Ticket and blanks | mean distance of county offices' Democratic share from the top of the ticket's; share of top-of-ticket voters who skipped the U.S. House race | generals; ticket-splitting in governor's years only |
| Rejections | share of mail-in ballots received, and provisional ballots cast, that were rejected | 2010 on, as on the rejected-ballot pages |

A county with fewer than 50 mail-in or provisional ballots in an election has no rejection
measure for it.

## Checks

- **Each measure flags about 5%.** Between 4.2% and 5.1% of each measure's moves reach
  |z| ≥ 2, as the ranking intends.
- **Size doesn't drive it.** The rank correlation between a county's active voters and its
  scores is −0.10. Before the size bands, with one spread for all counties, it was −0.51:
  small counties dominated.
- **No one group runs it.** Dropping any group of measures leaves the scores ranked much
  the same (rank correlations 0.82 without how people voted, 0.84 without rejections, 0.89
  without turnout, 0.96 without the ticket measures, 0.98 without lean).
- **The baseline matters some.** Scores against the average of earlier elections and
  against the previous election alone correlate 0.70. A county whose pattern is shifting
  looks less surprising against the average than against last time, and a county coming
  off an odd year looks more surprising against last time: Charles leaned 7.1 points more
  Democratic than the state in 2022 and 14.1 in 2026, against 8.7 to 12.3 in 2010–2018. The average is the default
  because one odd year moves it less.
- **The tops look like real stories.** The most unusual county-elections are dominated by
  2020 and 2022: Garrett, Allegany and Somerset voting early and in person while the state
  voted by mail in 2020; Frederick's low turnout in both parties' 2020 primaries; Allegany,
  Prince George's and Somerset leaning less Democratic, against the state, than their own
  pattern in 2022.

## Limits

- **Short history.** Four earlier elections at most. The ranking borrows strength from the
  other counties; it cannot say how variable Charles itself is.
- **Same cycle only.** A governor-year general is never compared with a presidential one,
  by design, which halves the history.
- **Candidates move lean.** Hogan's two wins sit in every 2026 county's average, so lean
  moves in governor's years run large and a 2026 county needs a very big one to stand out.
- **Skipping the House race** depends on whether the race was contested and where the
  district lines fell, which changed in 2012 and 2022.
- **Ticket-splitting** compares a county's own offices, which change; in presidential years
  too few counties elect county offices to score it.
- **What isn't here.** Registration changes, same-day registration, provisional ballots
  cast and the board's late counts are not measured. The 2008 elections have no
  registration figures and the 2010 and 2014 generals no mail-in rejection figures.

## 2026 general, every county

| Rank | County | Score | Largest moves (z) |
|---:|---|---:|---|
| 1 | Worcester | 1.22 | ticket-splitting +1.8; lean −1.5 |
| 2 | Garrett | 1.15 | provisional rejected −2.1; lean −1.9 |
| 3 | Allegany | 1.14 | mail-in rejected +1.9; lean −1.7 |
| 4 | Washington | 1.13 | early voting +2.1; ticket-splitting −1.5 |
| 5 | Prince George's | 1.08 | lean −1.6; skipped House race +1.4 |
| 6 | Somerset | 1.06 | skipped House race +1.8; lean −1.6 |
| 7 | Howard | 0.95 | mail voting +1.5; lean +1.3 |
| 8 | Kent | 0.95 | mail-in rejected +1.6; provisional rejected +1.2 |
| 9 | St. Mary's | 0.94 | skipped House race +1.9; early voting +1.0 |
| 10 | Baltimore City | 0.89 | early voting −1.4; ticket-splitting +1.2 |
| 11 | Anne Arundel | 0.89 | mail-in rejected −1.3; provisional rejected −1.3 |
| 12 | Charles | 0.87 | skipped House race +1.5; ticket-splitting +1.1 |
| 13 | Dorchester | 0.84 | mail voting −1.3; lean −1.3 |
| 14 | Caroline | 0.83 | lean −1.8; ticket-splitting +1.0 |
| 15 | Frederick | 0.82 | provisional rejected −1.5; early voting +1.2 |
| 16 | Carroll | 0.77 | skipped House race −1.4; ticket-splitting −0.9 |
| 17 | Wicomico | 0.75 | mail voting −1.6; mail-in rejected −1.0 |
| 18 | Cecil | 0.73 | lean −1.3; provisional rejected −1.0 |
| 19 | Montgomery | 0.70 | mail voting −1.2; turnout +1.0 |
| 20 | Queen Anne's | 0.70 | turnout −1.1; skipped House race +0.8 |
| 21 | Harford | 0.70 | turnout −1.2; skipped House race −0.9 |
| 22 | Baltimore County | 0.65 | turnout −1.0; mail voting +0.9 |
| 23 | Talbot | 0.63 | provisional rejected +1.2; early voting −1.0 |
| 24 | Calvert | 0.54 | early voting +1.0; lean −0.8 |

A positive lean z is a move toward the Democrats against the county's own pattern; a
positive rejection or skipping z means more than usual.
