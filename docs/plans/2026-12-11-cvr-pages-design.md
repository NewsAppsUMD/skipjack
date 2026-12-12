# Cast vote records on the site: design

Date: 2026-12-11

## Goal

The cast vote record (CVR) work is merged but not on the site: `make cvr` writes county
aggregates to `data/cvr/<CODE>/`, and two analyses (`docs/ticket-gap-2026.md`,
`docs/hogan-trump-2024.md`) write CSVs to `scripts/*/out/`. Add a Ballots section under
Results with a page per election for the aggregates and a page per analysis.

## Constraints

- The CVR zips (8.5 GB) are gitignored and not in CI. The site reads only the committed CSVs,
  as `forecast.py` reads `data/turnout_model/`: nothing here recomputes a CVR figure, and each
  page is dated by the `provenance.json` of the run that wrote it.
- A CVR has no voter data, no party for a candidate and no vote method. GG22 and GG26 ballots
  run to two or three cards with nothing tying them together, so ticket-splitting is measured
  within card 1. The pages say so wherever they show splits.
- Kent's GG22 and Wicomico's PG24 workbooks are exports from before the count finished and
  run 3-4% short; every page that shows those counties flags them.
- Python computes every chart coordinate; templates emit inline SVG with `<title>` tooltips
  and a table twin, as `ticket.py` and `results_trends_plot.py` do.

## Data move

The two analyses write to `data/cvr/analyses/ticket_gap/` and `data/cvr/analyses/hogan_trump/`
instead of `scripts/*/out/` (git mv the committed files; update the scripts' output paths and
the docs' references). Every file the site reads is then under `data/`.

## URLs

Registered in `routes/results.py` before `/{slug}/`, as `/methods/` is.

- `/results/ballots/`: the hub. What a CVR is and is not; a card per election with its
  statewide split share (generals) and cards read; a card per analysis with its headline.
- `/results/ballots/<code>/` for gg22, pp24, pg24, gp26, gg26.
- `/results/ballots/ticket-gap-2026/` and `/results/ballots/hogan-trump-2024/`.

The nav's Results entry gains "Ballots: how voters marked their ballots, from the cast vote
records". `page_urls()` lists each page whose data directory exists.

## `web/cvr.py`

Loaders over the CSVs, returning plain dicts for the templates:

- `elections()`: the codes with a `data/cvr/<CODE>/` directory, labelled from `elections.py`.
- `straight_ticket(code)`: county rows (card 1) and a statewide row summed from the counts,
  shares recomputed over `cards_two_plus_contests`. Generals only.
- `split_pairs(code)`: for each office pair, the statewide crosstab summed from county rows
  and each county's crosstab.
- `contest_marks(code)`: the `Maryland` rows, sorted by undervote rate, split into statewide
  and federal offices and the rest.
- `reconciliation(code)`: county × contest pairs that match exactly, and those that do not
  with the gap.
- `provenance(code)`: the run date and workbooks read.
- `ticket_gap()` and `hogan_trump()`: the analyses' county, statewide and band rows.

A missing election directory drops that election; a CSV missing an expected column raises,
failing the build.

## Election page

1. Split tickets (generals): a stat band of straight Democratic, straight Republican, split
   and other shares statewide; a county map of the split share (`maps.py`); a sortable county
   table. The card-1 caveat under the heading.
2. Office pairs (generals): for each pair, the statewide crosstab of party choices; a county
   select that swaps the table with the script, the statewide table without it.
3. Undervotes and overvotes: statewide rows of each contest's undervote rate, overvote rate
   and write-in marks, statewide and federal offices first, the rest in a disclosure.
4. Against the certified count: how many county × contest pairs match exactly; the ones that
   do not, with the gap; early exports flagged.
5. Sources and methods: CSV links, the provenance date, definitions condensed from
   `data/cvr/README.md`.

Primaries (PP24, GP26) show sections 3-5 only.

## Analysis pages

Prose is written in the templates; every figure in it is a Jinja expression over the CSVs,
never typed in. Each page links to its full write-up in `docs/` and its CSVs.

Ticket gap 2026: a lede and short answer; a bar splitting Brown's lead over Moore into
minor-ticket voters who chose Brown, net Cox crossover and blanks; the 2022 against 2026
swing table; a county table for each down-ballot office.

Hogan-Trump 2024: a lede and short answer; a waterfall from Trump's total to Hogan's (plus
Harris, other-ticket and blank voters who chose Hogan, less Trump voters who did not); a chart
of the share of Harris voters choosing Hogan by precinct band; a county map and table of that
share; the precinct-match note.

## Testing

- `cvr.py` loaders against small fixture CSVs: statewide sums, recomputed shares, sort order,
  a missing column raising, a missing election dropped.
- Route tests: each page renders, the hub lists what exists, a primary has no split section.
- `page_urls()` includes the new pages; `check_links` passes on a built site.
- Existing tests keep passing.

## Out of scope

Per-county CVR pages; precinct maps for Hogan-Trump (the precinct CSV is linked); CVR panels
on the existing contest and county results pages.
