// The office pairs on a Ballots election page (templates/results_ballots_election.html): each
// pair's table is the state's crosstab, with a county select the page hides until this runs.
// Picking a county reads that election's split_pairs.csv (the same file the page links, fetched
// once) and draws the county's rows in the table. Without the script the state's table stays.

const fmtInt = new Intl.NumberFormat("en-US");

// split_pairs.csv has no quoted commas in practice, but a quoted field is read whole anyway.
// Its limits: one row per line, so a quoted field may not hold a newline, and a line ending
// in a comma drops its empty last field (the object then lacks that key). Neither occurs in
// split_pairs.csv, whose last column (share) is always filled.
function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/);
  const split = (line) =>
    [...line.matchAll(/("(?:[^"]|"")*"|[^,]*)(,|$)/g)]
      .slice(0, -1)
      .map((m) => m[1].replace(/^"|"$/g, "").replace(/""/g, '"'));
  const head = split(lines[0]);
  return lines.slice(1).map((line) => Object.fromEntries(split(line).map((v, i) => [head[i], v])));
}

function cell(tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}

for (const root of document.querySelectorAll("[data-pairs]")) {
  const labels = JSON.parse(root.dataset.labels);
  const label = (code) => labels[code] ?? code;
  let rows = null; // the fetch, once, on the first county picked

  for (const pair of root.querySelectorAll("[data-pair]")) {
    const picker = pair.querySelector("[data-pair-picker]");
    const select = picker?.querySelector("select");
    const body = pair.querySelector("[data-pair-rows]");
    const note = pair.querySelector("[data-pair-note]");
    if (!select || !body) continue;
    const stateRows = body.innerHTML;
    const stateNote = note.textContent;

    // sortable.js marks the sorted heading with aria-sort; new rows are in no sorted order
    const unsorted = () =>
      pair.querySelectorAll("th[aria-sort]").forEach((th) => th.removeAttribute("aria-sort"));

    const show = async () => {
      const county = select.value;
      if (!county) {
        unsorted();
        body.innerHTML = stateRows;
        note.textContent = stateNote;
        return;
      }
      try {
        rows ??= fetch(root.dataset.src).then((r) => {
          if (!r.ok) throw new Error(r.status);
          return r.text().then(parseCsv);
        });
        const mine = (await rows)
          .filter(
            (r) =>
              r.county === county &&
              r.first_office === pair.dataset.first &&
              r.second_office === pair.dataset.second,
          )
          .sort((a, b) => b.cards - a.cards);
        if (select.value !== county) return; // another pick came in while this one loaded
        const total = mine.reduce((sum, r) => sum + Number(r.cards), 0);
        unsorted();
        body.replaceChildren(
          ...mine.map((r) => {
            const tr = document.createElement("tr");
            tr.append(
              cell("td", label(r.first_choice)),
              cell("td", label(r.second_choice)),
              cell("td", fmtInt.format(Number(r.cards)), "num"),
              cell("td", `${(100 * Number(r.share)).toFixed(2)}%`, "num"),
            );
            return tr;
          }),
        );
        note.textContent = `${county}: ${fmtInt.format(total)} cards with both contests.`;
      } catch {
        rows = null;
        note.textContent = `${county}'s figures could not be loaded; they are in split_pairs.csv.`;
      }
    };

    select.addEventListener("change", show);
    if (select.value) show(); // a reload can bring back an earlier choice in the select
    picker.hidden = false;
  }
}
