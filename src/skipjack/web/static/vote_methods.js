// The vote-method figures (templates/_vote_methods.html): each [data-methods] root has a
// hidden filter slot and figures laid out once per filter, the first shown. This reveals the
// buttons and shows every figure's matching variant together. Without it the full timeline
// stays and no buttons appear.

for (const root of document.querySelectorAll("[data-methods]")) {
  const slot = root.querySelector("[data-method-filter]");
  if (!slot) continue;
  const buttons = [...slot.querySelectorAll("button[data-filter]")];
  const select = (key) => {
    for (const b of buttons) b.setAttribute("aria-pressed", String(b.dataset.filter === key));
    for (const v of root.querySelectorAll("[data-variant]")) v.hidden = v.dataset.variant !== key;
  };
  for (const b of buttons) b.addEventListener("click", () => select(b.dataset.filter));
  slot.hidden = false;
}

// The "where counties differ" section: one election shown at a time, picked from a select the
// page hides until this runs (without it the newest election stays).
for (const box of document.querySelectorAll("[data-elections]")) {
  const picker = box.querySelector("[data-election-picker]");
  const select = picker?.querySelector("select");
  if (!select) continue;
  const show = () => {
    for (const v of box.querySelectorAll("[data-election]")) v.hidden = v.dataset.election !== select.value;
  };
  select.addEventListener("change", show);
  show(); // a reload can bring back an earlier choice in the select
  picker.hidden = false;
}
