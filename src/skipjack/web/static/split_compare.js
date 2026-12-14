// The split ticket comparison: every pair of generals is drawn as its own section, and this
// shows the one the two pickers name. The pair rides in the address (?from=gg22&to=gg26) so a
// comparison can be linked. Without the script every pair stays on the page.

(function () {
  const form = document.querySelector(".split-compare-picker");
  if (!form) return;
  const sections = Array.from(document.querySelectorAll(".split-pair"));
  const same = document.querySelector(".split-compare-same");
  const from = form.elements.from;
  const to = form.elements.to;
  const slugs = Array.from(from.options).map((o) => o.value);

  function show(push) {
    const key = `${from.value}-${to.value}`;
    sections.forEach((s) => (s.hidden = s.id !== key));
    same.hidden = from.value !== to.value;
    if (push) {
      const url = new URL(window.location.href);
      url.searchParams.set("from", from.value);
      url.searchParams.set("to", to.value);
      url.hash = "";
      history.replaceState(null, "", url);
    }
  }

  const params = new URLSearchParams(window.location.search);
  const [fallbackFrom, fallbackTo] = form.dataset.default.split("-");
  const pick = (name, fallback) => (slugs.includes(params.get(name)) ? params.get(name) : fallback);
  from.value = pick("from", fallbackFrom);
  to.value = pick("to", fallbackTo);
  // an election page links with only ?from=: compare it with the newest other general
  if (from.value === to.value && !params.has("to")) {
    to.value = slugs.filter((s) => s !== from.value).at(-1);
  }
  // an old link to a pair's section (#gg22-pg24) picks that pair
  const hashed = sections.find((s) => `#${s.id}` === window.location.hash);
  if (hashed) {
    from.value = hashed.dataset.from;
    to.value = hashed.dataset.to;
  }
  form.hidden = false;
  show(false);
  form.addEventListener("change", () => show(true));
})();
