# Hogan and Trump: who split their ballots in 2024? (PG24)

*From the board's cast vote records, checked against the certified results. Rerun
`uv run python scripts/hogan_trump/analyze.py` after `make cvr`; every table below is in
`data/cvr/analyses/hogan_trump/tables.md`, with county and precinct CSVs beside it.*

## The question

Larry Hogan, the Republican for U.S. Senator, got 1,294,344 votes in the 2024 general;
Donald Trump got 1,035,655. Hogan ran 258,689 votes ahead of the top of his ticket and still
lost to Angela Alsobrooks by 356,568. County totals show the gap but not who made it. The cast
vote records show both choices on every ballot.

## Short answer

**One Harris voter in seven chose Hogan: 270,964 ballots, more than his whole lead over
Trump. One Trump voter in twelve did not choose Hogan.**

- 14.2% of Harris voters chose Hogan. They cast 20.9% of Hogan's votes.
- 91.7% of Trump voters chose Hogan. Of the 85,711 who did not, 44,003 chose the Libertarian,
  Mike Scott; 19,222 chose Alsobrooks; 22,486 left the contest blank or wrote someone in.
- Hogan also picked up 40,865 voters for other presidential tickets, half of them Kennedy
  voters, and 32,618 who left President blank, overvoted it or wrote someone in.
- The Harris-Hogan vote was largest *as a share* in Republican places (28% of Harris voters
  in precincts Trump carried with 70% or more) and largest *in number* in Montgomery,
  Baltimore County and Anne Arundel, which together cast 46% of it.

## Statewide

On the 3,060,087 ballots in the cast vote records, Hogan's lead over Trump splits exactly:

| | Ballots |
|---|---|
| Hogan − Trump | +258,736 |
| Harris voters who chose Hogan | +270,964 |
| Voters for other tickets who chose Hogan | +40,865 |
| President blank, overvoted or written in, then Hogan | +32,618 |
| Trump voters who did not choose Hogan | −85,711 |

- **Other tickets.** 20,061 of Kennedy's 28,786 voters chose Hogan (70%), as did 11,354
  Libertarian and 9,450 Green voters.
- **Trump voters who left Hogan** went mostly to Scott, not Alsobrooks. In Allegany and
  Garrett Trump got more votes than Hogan (by 327 and 16), with 1,787 and 956 Trump voters
  choosing Scott.
- **Harris voters who did not choose Alsobrooks** mostly chose Hogan: 270,964, against
  17,880 who skipped the contest and 15,502 who chose Scott.
- **Coverage.** The CVR totals for Harris, Trump, Alsobrooks and Hogan are each within 1,100
  votes of the certified count, and Hogan − Trump is 258,736 against 258,689. Every precinct
  that cast ballots is in them; 1,682 of 1,956 match the certified precinct results exactly,
  and outside Wicomico none is off by more than 5 votes. Wicomico's workbook was exported
  before its count finished and is about 4% short (`data/cvr/README.md`).

## By county

| County | Harris voters for Hogan | Share of Harris voters | Trump voters for Hogan | Hogan − Trump |
|---|---|---|---|---|
| Garrett | 1,055 | 30.5% | 87.6% | −16 |
| Carroll | 10,580 | 28.7% | 93.1% | +9,785 |
| Worcester | 3,572 | 28.7% | 91.9% | +2,726 |
| Queen Anne's | 3,048 | 27.0% | 93.3% | +2,642 |
| Cecil | 4,152 | 23.6% | 89.3% | +1,686 |
| Harford | 14,535 | 23.3% | 92.4% | +12,407 |
| Caroline | 1,122 | 23.1% | 91.1% | +481 |
| St. Mary's | 5,174 | 22.0% | 91.5% | +3,889 |
| Washington | 5,805 | 21.3% | 89.6% | +2,824 |
| Calvert | 4,974 | 21.2% | 93.0% | +4,219 |
| Talbot | 2,340 | 21.1% | 93.5% | +2,268 |
| Wicomico | 4,335 | 21.1% | 90.6% | +3,071 |
| Allegany | 1,920 | 20.8% | 86.9% | −327 |
| Anne Arundel | 34,782 | 20.2% | 93.3% | +35,821 |
| Frederick | 16,125 | 19.6% | 92.3% | +15,025 |
| Howard | 22,913 | 18.4% | 93.6% | +25,822 |
| Kent | 955 | 18.2% | 92.6% | +815 |
| Somerset | 738 | 18.2% | 86.6% | +148 |
| Dorchester | 1,192 | 17.1% | 91.4% | +724 |
| Baltimore County | 39,205 | 15.7% | 92.3% | +38,615 |
| Montgomery | 50,988 | 13.2% | 92.7% | +56,666 |
| Charles | 6,355 | 10.0% | 92.0% | +5,796 |
| Baltimore City | 14,269 | 7.3% | 87.5% | +14,105 |
| Prince George's | 20,830 | 6.0% | 86.0% | +19,544 |
| **Maryland** | **270,964** | **14.2%** | **91.7%** | **+258,736** |

- Harris voters in the suburban and rural counties were the likeliest to split: one in five
  or more in 14 of the 24.
- Trump voters were least loyal to Hogan in Prince George's (86.0%), Somerset (86.6%),
  Allegany (86.9%), Baltimore City (87.5%) and Garrett (87.6%). In Prince George's and
  Baltimore City those who left Hogan leaned to Alsobrooks (3,978 and 1,649); in nearly every
  other county they leaned to Scott.

## By precinct

Precincts grouped by Harris's share of the Harris + Trump vote:

| Harris two-party share | Precincts | Harris voters for Hogan | Share of Harris voters | Trump voters for Hogan | Hogan voters who chose Harris |
|---|---|---|---|---|---|
| under 30% | 178 | 13,405 | 28.2% | 90.8% | 8.9% |
| 30–40% | 183 | 29,267 | 25.9% | 92.2% | 12.8% |
| 40–50% | 189 | 36,548 | 23.6% | 92.7% | 16.4% |
| 50–60% | 209 | 37,790 | 21.0% | 92.7% | 20.5% |
| 60–70% | 192 | 39,053 | 18.5% | 93.1% | 25.2% |
| 70–80% | 294 | 56,395 | 14.4% | 91.8% | 29.5% |
| 80–90% | 323 | 39,492 | 9.3% | 89.5% | 33.5% |
| 90% and up | 388 | 19,014 | 5.0% | 80.9% | 42.2% |

- **The redder the precinct, the likelier a Harris voter was to choose Hogan**, falling
  steadily from 28.2% to 5.0%. Harris voters living among Republicans split their tickets;
  Harris voters living among Democrats mostly did not.
- **But Hogan's Harris voters came mostly from Democratic precincts**, because that is where
  most Harris voters live: 191,744 of the 270,964 lived in precincts Harris carried, and half
  (134,940) in precincts where she had 60% to 90% of the two-party vote. In the most
  Democratic precincts 42.2% of Hogan's voters had chosen Harris.
- **Trump voters held for Hogan everywhere but the bluest precincts**: 89% to 93% up to a
  90% Harris share, then 80.9%.
- Among the 1,672 precincts with at least 200 Harris voters, the share who chose Hogan runs
  from 2.3% to 36.4%, with a median of 14.6% and half between 7.2% and 21.8%. The highest is
  Worcester 003-001: 360 of 988 Harris voters.

`data/cvr/analyses/hogan_trump/precinct.csv` has every precinct. Counts of 1 to 9 are blank, as in
the voter-file aggregates, and so are the shares built on them; 108 precincts have their
Harris-Hogan count blanked that way.

## Method notes

- President and U.S. Senator are on the one card of a PG24 ballot, so each ballot's two
  choices are read together. A choice is the candidate's party from the certified results,
  or blank, overvote or write-in.
- Some PG24 cards print an empty cell rather than "undervote" for a contest left blank; those
  ballots count as blank in that contest, not as missing.
- The split of Hogan − Trump is exact; `analyze.py` asserts it for the state, every county and
  every precinct.
- The CVRs carry a precinct for every card, including early, mail and provisional ballots,
  and those precincts agree with the board's certified precinct results (above).
- The CVRs carry no voter information: who these voters are, by party or age, cannot be read
  from them.
