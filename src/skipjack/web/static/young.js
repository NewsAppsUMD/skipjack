// Charts for the young voters page: a running total of new registrations by week for each
// election year, and the share of new registrants who are unaffiliated, year by year.
import {
  addCard, full, redrawOnResize, renderLineChart, token,
} from "./charthelpers.js";

const data = JSON.parse(document.getElementById("young-data").textContent);
const percent = (v) => `${Math.round(v)}%`;
const percentOne = (v) => `${v.toFixed(1)}%`;

// Newest year in green, the one before in orange, older ones muted.
const palette = [token("--series-new"), token("--series-removed"), token("--text-muted")];
const colorFor = (index, total) => palette[Math.min(total - 1 - index, palette.length - 1)];
const series = data.series.map((s, i) => ({
  name: String(s.year),
  color: colorFor(i, data.series.length),
  values: s.values,
  year: s.year,
}));

const runningBox = document.getElementById("running-chart");
const running = addCard(runningBox, {
  title: "New registrations by 18-to-22-year-olds, running total",
  wide: true,
  legend: series.map((s) => ({ name: s.name, color: s.color })),
});
running.sub.textContent =
  `Each line adds up one year's first-time registrants through the year. Dashed lines mark each year's primary; ` +
  `the dotted line marks ${data.cutoff_label}, where this year's data ends.`;

const monthLabels = data.weeks.map(() => "");
for (const [name, week] of Object.entries(data.month_weeks)) monthLabels[week - 1] = name;
const markers = [
  ...series
    .filter((s) => data.primary_weeks[s.year])
    .map((s) => ({ index: data.primary_weeks[s.year] - 1, kind: "primary", color: s.color })),
  { index: data.cutoff_week - 1, kind: "general" },
];

// The lead's chart is in the page already (its title, caption and source are text); this
// fills its legend and draws into it. Green and grey: violet stays the unaffiliated party's
// colour on charts that compare parties.
const trendBox = document.getElementById("trend-chart");
const AGES = [
  { name: "Ages 18\u201322", short: "18 to 22", color: token("--age-young") },
  { name: "Ages 23+", short: "23 and older", color: token("--age-older") },
];
const trendLegend = document.getElementById("trend-legend");
for (const item of AGES) {
  const li = document.createElement("li");
  const key = document.createElement("span");
  key.className = "key";
  key.style.background = item.color;
  li.append(key, document.createTextNode(item.name));
  trendLegend.appendChild(li);
}

let drawn = [];
function draw() {
  drawn.forEach((c) => c.destroy());
  drawn = [
    renderLineChart(running.chart, {
      dates: data.weeks.map(String),
      xLabels: monthLabels,
      tipLabel: (i) => `Week of ${data.week_labels[i]}`,
      xInset: 8,
      series,
      markers,
      format: (v) => (v >= 1e4 ? `${Math.round(v / 1e3)}k` : full(v)),
      labelFormat: full,
      height: 320,
      endLabels: true,
      ariaLabel: "Running total of first-time registrations by 18-to-22-year-olds, week by week, for each election year.",
    }),
    renderLineChart(trendBox, {
      dates: data.years.map(String),
      xLabels: data.years.map((y) => (y % 2 === 0 ? String(y) : "")),
      tipLabel: (i) => `Registered ${data.years[i]}, January 1 to ${data.cutoff_label}`,
      xInset: 12,
      series: [
        { name: AGES[0].short, color: AGES[0].color, values: data.young },
        { name: AGES[1].short, color: AGES[1].color, values: data.older },
      ],
      zero: false,
      endValues: true,
      endValueColor: true,
      endFormat: percent,
      format: percent,
      labelFormat: percentOne,
      detail: (k, i) => {
        const n = (k === 0 ? data.young_n : data.older_n)[i];
        return n == null ? null : `${full(n)} registrants`;
      },
      height: 270,
      ariaLabel: "Share of new registrants who are unaffiliated, by age at registration, by year.",
    }),
  ];
}

draw();
redrawOnResize(runningBox, draw);
redrawOnResize(trendBox.parentElement, draw);
