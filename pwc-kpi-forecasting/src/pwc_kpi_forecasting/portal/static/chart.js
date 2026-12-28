import { formatMonth, formatPercent, formatValue, h, LINES, svg } from "./common.js";

const WIDTH = 860;
const HEIGHT = 340;
const LEFT = 78;
const RIGHT = 14;
const TOP = 14;
const BOTTOM = 28;

export function legend() {
  return h("div", { class: "legend" },
    ...LINES.map(([key, title]) =>
      h("span", {},
        svg("svg", { viewBox: "0 0 28 10", "aria-hidden": "true" }, svg("line", { class: `series ${key}`, x1: 0, y1: 5, x2: 28, y2: 5 })),
        title,
      ),
    ),
  );
}

// Round steps, so that the axis shows numbers that people can read.
function ticks(low, high) {
  if (low === high) {
    low -= 1;
    high += 1;
  }
  const rough = (high - low) / 4 || 1;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((factor) => factor * power).find((value) => value >= rough);
  const first = Math.floor(low / step);
  const last = Math.ceil(high / step);
  return Array.from({ length: last - first + 1 }, (_, index) => (first + index) * step);
}

export function drawChart(data, chosen, onAnomaly) {
  const { points, unit } = data;
  if (!points.length) return h("p", {}, "This bucket has no values yet.");
  const values = points.flatMap((point) => LINES.map(([key]) => point[key])).filter((value) => value !== null);
  const scale = ticks(Math.min(0, ...values), Math.max(0, ...values));
  const low = scale[0];
  const high = scale.at(-1);
  const x = (index) => LEFT + (index * (WIDTH - LEFT - RIGHT)) / Math.max(points.length - 1, 1);
  const y = (value) => TOP + ((high - value) * (HEIGHT - TOP - BOTTOM)) / (high - low);

  const line = ([key]) => {
    let path = "";
    let open = false;
    points.forEach((point, index) => {
      if (point[key] === null) {
        open = false;
        return;
      }
      path += `${open ? "L" : "M"}${x(index).toFixed(1)} ${y(point[key]).toFixed(1)}`;
      // A single value between two gaps needs a visible length.
      if (!open) path += "h0.1";
      open = true;
    });
    return svg("path", { class: `series ${key}`, d: path, "stroke-linecap": "round" });
  };

  const readout = h("p", { class: "readout quiet" });
  const cursor = svg("line", { class: "cursor", y1: TOP, y2: HEIGHT - BOTTOM, visibility: "hidden" });
  const read = (index) => {
    const point = points[index];
    cursor.setAttribute("x1", x(index));
    cursor.setAttribute("x2", x(index));
    cursor.setAttribute("visibility", "visible");
    readout.textContent = `${formatMonth(point.month)}: ` + LINES
      .filter(([key]) => point[key] !== null)
      .map(([key, title]) => `${title} ${formatValue(point[key], unit)}`)
      .join(", ");
  };
  const lastActual = points.findLastIndex((point) => point.actual !== null);
  const every = Math.ceil(points.length / 8);
  const anchor = (index) => (index === 0 ? "start" : index === points.length - 1 ? "end" : "middle");
  const months = new Map(points.map((point, index) => [point.month, index]));
  const markers = data.anomalies.filter((item) => months.has(item.month)).map((item) => {
    const label = `Anomaly in ${formatMonth(item.month)}: ${formatPercent(item.percentage_change)}`;
    const open = () => onAnomaly(item.id);
    return svg("circle", {
      class: "marker",
      cx: x(months.get(item.month)),
      cy: y(item.actual),
      r: item.id === chosen ? 9 : 6,
      tabindex: 0,
      role: "button",
      "aria-label": label,
      onclick: open,
      onkeydown: (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        open();
      },
    }, svg("title", {}, label));
  });

  const chart = svg("svg", {
      class: "chart",
      viewBox: `0 0 ${WIDTH} ${HEIGHT}`,
      role: "group",
      "aria-label": `${data.kpi} of ${data.node} by month. The table below holds the same values.`,
      onpointermove: (event) => {
        const place = new DOMPoint(event.clientX, event.clientY).matrixTransform(chart.getScreenCTM().inverse());
        const index = Math.round(((place.x - LEFT) * (points.length - 1)) / (WIDTH - LEFT - RIGHT));
        read(Math.min(Math.max(index, 0), points.length - 1));
      },
    },
    ...scale.map((value) => svg("g", {},
      svg("line", { class: "grid", x1: LEFT, x2: WIDTH - RIGHT, y1: y(value), y2: y(value) }),
      svg("text", { x: LEFT - 8, y: y(value) + 4, "text-anchor": "end" }, formatValue(value, unit, true)))),
    ...points.map((point, index) => index % every === 0 &&
      svg("text", { x: x(index), y: HEIGHT - 8, "text-anchor": anchor(index) }, formatMonth(point.month))),
    lastActual >= 0 && svg("line", { class: "now", x1: x(lastActual), x2: x(lastActual), y1: TOP, y2: HEIGHT - BOTTOM }),
    ...LINES.toReversed().map(line),
    cursor,
    ...markers,
  );
  read(lastActual >= 0 ? lastActual : points.length - 1);
  return h("div", {}, chart, readout);
}
