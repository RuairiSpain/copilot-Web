export const LEVELS = { L1: "Firm", L2: "Line of Service", L3: "Profit Centre", L4: "Customer" };
export const LINES = [
  ["actual", "Actual"],
  ["forecast", "Forecast"],
  ["expected", "Forecast before the actual"],
  ["budget", "Budget"],
];

// Builds an element. Text always goes in as text, so data can never become markup.
export function h(tag, attributes = {}, ...children) {
  return build(document.createElement(tag), attributes, children);
}

export function svg(tag, attributes = {}, ...children) {
  return build(document.createElementNS("http://www.w3.org/2000/svg", tag), attributes, children);
}

function build(element, attributes, children) {
  for (const [name, value] of Object.entries(attributes)) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

export async function api(path, method = "GET", body) {
  const headers = method === "GET" ? {} : { "X-KPI-Request": "1", "Content-Type": "application/json" };
  let answer;
  try {
    answer = await fetch(path, { method, headers, body: body && JSON.stringify(body), redirect: "manual" });
  } catch {
    throw new Error("The portal did not answer. Check your connection and try again.");
  }
  // An expired sign-in answers with a redirect or with 401.
  if (answer.type === "opaqueredirect" || answer.status === 401) {
    throw new Error("Your sign-in expired. Reload the page.");
  }
  if (answer.status === 204) return null;
  const content = await answer.json().catch(() => ({}));
  if (!answer.ok) {
    const detail = content.detail;
    throw new Error(typeof detail === "string" ? detail : "Check the values and try again.");
  }
  return content;
}

export function formatMonth(month) {
  return new Date(`${month}T00:00:00Z`).toLocaleDateString(undefined, {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

// The month is a word, because 12/7 is another day in another country.
export function formatDate(moment) {
  return new Date(moment).toLocaleDateString(undefined, { dateStyle: "medium" });
}

export function formatPercent(value) {
  if (value === null) return "no percentage";
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 1, signDisplay: "exceptZero" }).format(value) + "%";
}

export function formatValue(value, unit, compact = false) {
  if (value === null || value === undefined) return "–";
  if (unit === "Ratio") {
    return new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 }).format(value);
  }
  const options = compact
    ? { notation: "compact", maximumSignificantDigits: 3 }
    : { maximumFractionDigits: unit === "Days" ? 1 : 0 };
  if (unit === "EUR") Object.assign(options, { style: "currency", currency: "EUR", currencyDisplay: "narrowSymbol" });
  return new Intl.NumberFormat(undefined, options).format(value) + ({ Hours: " h", Days: " days" }[unit] ?? "");
}
