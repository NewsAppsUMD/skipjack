# Did the Green and Working Class tickets explain Moore's gap? (GG26)

*Certified results and the board's cast vote records. Rerun
`uv run python scripts/ticket_gap/analyze.py` (county totals) and
`uv run python scripts/ticket_gap/cvr_flows.py` (cast vote records, after `make cvr`); every
table below is in `data/cvr/analyses/ticket_gap/tables.md` or
`data/cvr/analyses/ticket_gap/cvr_tables.md`.*

## The theory

Anthony Brown (Attorney General) and Brooke Lierman (Comptroller) got more votes than Wes
Moore in all 24 jurisdictions. The governor's contest had Green (Ellis) and Working Class
Party (White) tickets; the other two contests had only a Democrat and a Republican. The
theory: voters who left Moore for those tickets voted Democratic one line down.

## Short answer

**Mostly, yes. The cast vote records show 72,366 Green and Working Class voters choosing
Brown: 82% of his lead over Moore. The rest came from Cox voters who chose Brown.**

- Of the 92,092 Green and Working Class voters on the cast vote records, 79% chose Brown,
  17% chose Rutledge and 4% skipped the contest.
- 45,746 Cox voters chose Brown, and 24,542 Moore voters chose Rutledge: a net 21,204 toward
  Brown. Voters who left governor blank but chose Brown, less Moore voters who skipped Attorney
  General, take 5,063 back.
- For Lierman the tickets matter more: 71,022 of their voters chose her, 95% of her lead.
- Against 2022, Brown's standing against Moore swung 95,477 votes. About half is minor-ticket
  voters choosing Brown (+41,246) and half is the crossover vote turning from Moore's side
  to Brown's (+44,379). County totals had put it at a third and two-thirds.
- In 22 of 24 jurisdictions the tickets supply part of Brown's lead, from 49% (Caroline) to
  88% (Frederick). In Montgomery and Prince George's they supply more than all of it, because
  Moore voters there skipped Attorney General or chose Rutledge.

## The cast vote records

The board's cast vote records (CVRs) show each ballot card's marks in every contest. Governor,
Attorney General and Comptroller are all on the first card, so for 2,285,631 cards the
governor choice and the Attorney General choice can be read together. On those cards the
Democrat's lead over Moore splits exactly into three parts:

| | Brown, 2026 | Lierman, 2026 | Brown, 2022 | Lierman, 2022 |
|---|---|---|---|---|
| Lead over Moore | +88,507 | +74,830 | −6,970 | −70,908 |
| Minor-ticket voters who chose the Democrat | +72,366 | +71,022 | +31,120 | +27,214 |
| Cox voters who chose the Democrat | +45,746 | +49,591 | +24,564 | +21,186 |
| Moore voters who chose the Republican | −24,542 | −33,201 | −47,739 | −103,946 |
| Governor blank or written in, then the Democrat | +15,294 | +12,089 | +10,018 | +8,574 |
| Moore, then the contest blank or written in | −20,357 | −24,671 | −24,933 | −23,936 |

- **Where the minor-ticket voters went.** In 2026, 79% of them chose Brown and 17% Rutledge;
  for Comptroller 77% chose Lierman and 18% Dunn. In 2022 they split almost evenly: Green and
  Working Class voters leaned to Brown (20,258 to 9,472), Libertarians to Peroutka (16,358 to
  10,862).
- **The crossover turned around.** In 2022, 47,739 Moore voters chose Peroutka and 103,946
  chose Glassman for Comptroller. In 2026 those fell to 24,542 and 33,201, by half and by two
  thirds, while Cox voters choosing the Democrat about doubled (to 45,746 and 49,591).
- **Why the county-total range missed.** County totals put the tickets' share of Brown's lead
  at 86% to 100%. The CVRs say 82%. Totals see only net movement. In Cox's lead over
  Rutledge, the 15,608 minor-ticket voters who chose Rutledge count against Cox just as Moore
  voters who chose Rutledge do, offsetting Cox voters who chose Brown; with voters who left
  one contest or the other blank, and the gap between the CVRs and the certified count, that
  is why the crossover looked like 8,904 in the totals when on the CVRs it was 21,204.
- **Coverage.** The CVRs hold 99.8% of the certified ballots (2,291,476 first cards against
  2,295,318). Brown's lead on them is 88,507, against 90,125 certified. Kent's 2022 workbook
  was exported before its count finished and is about 3% short; elsewhere in 2022 the CVRs
  are within a few votes of the count. `data/cvr/<E>/reconciliation.csv` has every contest.

## Statewide, from certified totals

| | Votes | |
|---|---|---|
| Moore | 1,477,881 | |
| Brown | 1,568,006 | +90,125 over Moore |
| Lierman | 1,554,325 | +76,444 over Moore |
| Green + Working Class (governor) | 92,689 | 4.1% of the governor vote |
| Cox | 684,056 | 8,904 more than Rutledge, 11,316 more than Dunn |

Each Democrat's lead over Moore splits exactly into four parts:

| | Brown | Lierman |
|---|---|---|
| Lead over Moore | +90,125 | +76,444 |
| Minor-ticket votes for governor | +92,689 | +92,689 |
| Cox ahead of the down-ballot Republican | +8,904 | +11,316 |
| More write-ins for governor | +3,621 | +3,781 |
| Fewer votes cast than for governor | −15,089 | −31,342 |

- **Range.** If every other source is counted in full, minor-ticket voters have to supply at
  least 86% of Brown's lead and 80% of Lierman's. These are net figures, and the CVRs show
  the floor for Brown is too high: the true share is 82%.
- **Two-party share.** Moore got 68.4% of the Moore + Cox vote; Brown 69.9%, Lierman 69.8%.
  Add every Green and WCP vote to Moore and he reaches 69.7%. That closes most of the
  difference, as the theory predicts.
- **Skipping the contest is not the cause.** Of the 2,295,318 ballots in the certified
  turnout report, 1.51% had no vote for governor, against 2.17% for Attorney General and 2.88%
  for Comptroller. More people voted for governor, not fewer.
- **Who voted for the tickets.** Green got 48,826 votes with 6,438 registered Greens; WCP got
  43,863 with 5,632 registrants. Seven or eight votes per member means nearly all of the
  vote came from Democrats, unaffiliated voters or Republicans.

## The 2022 control

Same four candidates. In 2022 the governor's contest had three minor tickets (61,835 votes)
and Moore ran 6,526 *ahead* of Brown and 70,900 ahead of Lierman.

| Brown's lead over Moore, county totals | 2022 | 2026 | Change |
|---|---|---|---|
| Total | −6,526 | +90,125 | +96,651 |
| Minor-ticket votes | +61,835 | +92,689 | +30,854 |
| Cox ahead of the Republican for AG | −47,910 | +8,904 | +56,814 |
| Write-ins | +2,482 | +3,621 | +1,139 |
| Fewer votes cast than for governor | −22,933 | −15,089 | +7,844 |

| Brown's lead over Moore, cast vote records | 2022 | 2026 | Change |
|---|---|---|---|
| Total | −6,970 | +88,507 | +95,477 |
| Minor-ticket voters who chose Brown | +31,120 | +72,366 | +41,246 |
| Crossover, net (Cox-then-Brown less Moore-then-Republican) | −23,175 | +21,204 | +44,379 |
| Blank or written in, net | −14,915 | −5,063 | +9,852 |

- The county totals made the crossover shift look twice the size of the minor-ticket growth.
  Counted ballot by ballot, the two are about the same size.
- The totals understate the minor-ticket part because they count every minor-ticket vote,
  not only those that went to Brown. In 2022 four in ten of those voters chose Peroutka, most
  of them Libertarians.
- In 2018 and 2014 the Democrats for AG and Comptroller ran hundreds of thousands ahead of
  the Democrat for governor because of Hogan. Minor tickets explain almost none of that.

## By county

Full tables: `data/cvr/analyses/ticket_gap/county_gg26.csv` (county totals) and
`data/cvr/analyses/ticket_gap/cvr_flows.csv` (cast vote records).

From the cast vote records:

- **Minor tickets supply most of Brown's lead almost everywhere.** Their share runs from 49%
  in Caroline to 88% in Frederick in 22 of 24 jurisdictions; it is lowest on the Eastern
  Shore.
- **Net crossover helped Brown in 23 of 24.** Only in Montgomery did more Moore voters choose
  Rutledge than Cox voters chose Brown (net −1,721).
- **Montgomery and Prince George's.** Minor-ticket voters gave Brown 9,649 votes in Montgomery
  and 9,892 in Prince George's, more than his lead in either (+2,399 and +8,127). Moore voters
  who skipped Attorney General (Montgomery, net −5,529; Prince George's, −2,881) took the rest
  back.
- **Baltimore County** has the largest crossover: 10,970 minor-ticket voters and a net 6,063
  Cox-then-Brown voters, 60% and 33% of Brown's lead of 18,381.
- **Comptroller:** the tickets supply more than all of Lierman's lead in Baltimore City,
  Frederick, Howard, Montgomery and Prince George's, and 52% (Caroline) to 89% (Washington)
  elsewhere.

From county totals, which the CVRs now replace for this question:

- Brown's lead over Moore runs from 0.66% of the governor vote in Montgomery to 7.24% in
  Baltimore City. The Green + WCP share varies much less: 2.71% (Talbot) to 6.36%
  (Baltimore City).
- The gap is larger than the minor-ticket vote in 17 of 24 jurisdictions for Brown and 12 of
  24 for Lierman.

Regressions across the 24 jurisdictions, weighted by votes:

| Test | Theory predicts | Brown | Lierman |
|---|---|---|---|
| Gap share on Green + WCP share | slope 1, intercept 0 | slope 2.10, intercept −4.6 pts | slope 1.52, intercept −2.9 pts |
| Split by party | both near 1 | Green 0.97, WCP 3.17 | Green 0.16, WCP 2.81 |
| Change since 2022 on change in Green + WCP share | slope 1 | 2.41 | 1.89 |

- The gap rises with the minor-ticket share, and the slope is about 2, not 1: where the
  tickets did well, the net crossover to Brown was larger too. The CVRs bear that out: across
  the 24, the minor-ticket vote and the net crossover, each as a share of Moore's vote, move
  together (weighted correlation 0.91). The tickets and the crossover are two signs of the
  same thing, a set of voters cooler on Moore than on the rest of the Democratic ticket.
- With 24 points, and Montgomery and Prince George's carrying 30% of the weight, treat these
  as suggestive. The CVR counts above do not need them.

## What is left

- **Precincts.** The CVRs carry each card's precinct, so every flow above can be counted for
  about 2,000 precincts. Small precincts would need suppression rules like the voter file's.
- **Who the crossover voters are.** The CVRs carry no voter information. Precinct flows set
  against the voter file's party registration are the nearest that can be done.

## Method notes

- The county-total split is exact because each contest's total is the sum of its candidates;
  `analyze.py` asserts it for the state and every county.
- The CVR split is exact on the cards that have both contests; `cvr_flows.py` asserts it for
  every county and both elections. It reads `data/cvr/<E>/split_pairs.csv` (see
  `data/cvr/README.md`). A choice there is a party, a blank, an overvote or a write-in.
- "Minor tickets can explain X% to Y%" (county totals) counts net movement only.
- Regressions are weighted least squares on shares of the governor vote; standard errors are
  in `tables.md`.
