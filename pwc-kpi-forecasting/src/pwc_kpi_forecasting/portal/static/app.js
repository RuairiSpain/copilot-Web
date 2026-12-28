import { drawChart, legend } from "./chart.js";
import { api, formatDate, formatMonth, formatPercent, formatValue, h, LEVELS, LINES } from "./common.js";

const main = document.getElementById("main");
const message = document.getElementById("message");
const PAGES = [
  ["/", "Forecasts", () => true],
  ["/alerts", "My alerts", () => true],
  ["/dead-letters", "Dead letters", (me) => me.operator],
  ["/access", "Access", (me) => me.access_admin],
];
let me;
// The newest navigation wins when an older answer arrives late.
let navigation = 0;

const say = (text) => (message.textContent = text ?? "");

// Runs an action of the user, and shows its failure instead of losing it.
async function attempt(action, done) {
  try {
    await action();
    if (done) say(done);
    return true;
  } catch (error) {
    say(error.message);
    return false;
  }
}

function go(path) {
  history.pushState(null, "", path);
  return show();
}

const boardPath = (node, kpi, anomaly) =>
  "/?" + new URLSearchParams({ node, kpi, ...(anomaly && { anomaly }) });

async function show() {
  const turn = ++navigation;
  const { pathname, searchParams } = new URL(location.href);
  say("");
  document.getElementById("nav").replaceChildren(
    ...PAGES.filter(([, , allowed]) => allowed(me)).map(([path, title]) =>
      h("a", { href: path, "aria-current": path === pathname ? "page" : null }, title),
    ),
  );
  const slow = setTimeout(() => say("Loading…"), 400);
  let content;
  try {
    if (pathname.startsWith("/anomalies/")) {
      const id = pathname.split("/")[2];
      const target = await api(`/api/anomalies/${encodeURIComponent(id)}`);
      if (turn !== navigation) return;
      history.replaceState(null, "", boardPath(target.node, target.kpi, id));
      await show();
      if (target.superseded) say("The actual value changed after this alert was sent.");
      return;
    }
    const page = {
      "/alerts": alertsPage,
      "/dead-letters": deadLettersPage,
      "/access": accessPage,
    }[pathname];
    content = await (page ? page(searchParams) : boardPage(searchParams));
    if (turn === navigation) say("");
  } catch (error) {
    if (turn !== navigation) return;
    say(error.message);
    content = [];
  } finally {
    clearTimeout(slow);
  }
  if (turn !== navigation) return;
  main.replaceChildren(...[content].flat());
  main.focus({ preventScroll: true });
}

// --- Forecasts ---------------------------------------------------------------------------

async function boardPage(parameters) {
  if (!me.active) {
    return h("p", { class: "card" }, "An access administrator must activate your account first.");
  }
  const node = parameters.get("node") ?? me.start?.node;
  const kpi = parameters.get("kpi") ?? me.start?.kpi;
  if (!node || !kpi) {
    return h("p", { class: "card" }, "No forecasts are shared with you yet.");
  }
  const data = await api("/api/series?" + new URLSearchParams({ node, kpi }));
  const parent = data.path.at(-2);
  const chosen = parameters.get("anomaly");
  const chart = drawChart(data, chosen, (id) => {
    const item = document.getElementById(`anomaly-${id}`);
    document.querySelectorAll(".anomalies li").forEach((row) => row.classList.remove("chosen"));
    item?.classList.add("chosen");
    item?.scrollIntoView({ block: "nearest" });
  });
  return [
    h("ol", { class: "path", "aria-label": "Position" },
      ...data.path.map((step) =>
        h("li", {}, step.node === node ? step.node : h("a", { href: boardPath(step.node, kpi) }, step.node)),
      ),
    ),
    h("h1", {}, `${kpi}: ${node}`),
    h("div", { class: "quiet" }, LEVELS[data.level]),
    h("div", { class: "bar" },
      h("button", { disabled: !parent, onclick: () => go(boardPath(parent.node, kpi)) }, "↑ Up"),
      downButton(data),
      h("label", {}, "KPI",
        h("select", { onchange: (event) => go(boardPath(node, event.target.value)) },
          ...data.kpis.map((name) => h("option", { selected: name === kpi }, name)),
        ),
      ),
      searchBox(kpi),
    ),
    h("div", { class: "board" },
      h("div", {},
        h("section", { class: "card", "aria-label": "Chart" }, chart, legend(), valuesTable(data)),
        ...data.projections.map((row) => projectionCard(row, data.unit)),
      ),
      h("div", {}, anomalyCard(data, chosen), await alertCard(data)),
    ),
  ];
}

function downButton(data) {
  if (!data.children.length) return h("button", { disabled: true }, "↓ Down");
  const list = h("table", {});
  const fill = (text) =>
    list.replaceChildren(
      ...data.children
        .filter((child) => child.node.toLowerCase().includes(text.toLowerCase()))
        .map((child) =>
          h("tr", {},
            h("td", {}, h("a", { href: boardPath(child.node, data.kpi) }, child.node)),
            h("td", { class: "number" }, child.anomalies ? `${child.anomalies} ${child.anomalies === 1 ? "anomaly" : "anomalies"}` : ""),
          ),
        ),
    );
  fill("");
  const dialog = h("dialog", { "aria-label": "Choose a bucket", class: "card" },
    h("h2", {}, `Below ${data.node}`),
    h("label", {}, "Filter", h("input", { oninput: (event) => fill(event.target.value) })),
    h("div", { class: "scroll" }, list),
    h("button", { onclick: () => dialog.close() }, "Close"),
  );
  return h("span", {}, h("button", { onclick: () => dialog.showModal() }, "↓ Down"), dialog);
}

function searchBox(kpi) {
  const results = h("datalist", { id: "found" });
  const known = (text) => [...results.children].some((option) => option.value === text);
  let timer;
  return h("label", {}, "Find a bucket",
    h("input", {
      list: "found",
      maxlength: 100,
      onkeydown: (event) => {
        const text = event.target.value.trim();
        if (event.key === "Enter" && known(text)) go(boardPath(text, kpi));
      },
      oninput: (event) => {
        clearTimeout(timer);
        const text = event.target.value.trim();
        // Typing "INS" must not open INS while the person still wants "INS-PC01".
        const typed = event.inputType && event.inputType !== "insertReplacementText";
        if (!typed && known(text)) {
          go(boardPath(text, kpi));
        } else if (text) {
          timer = setTimeout(() => attempt(async () => {
            const found = await api("/api/search?" + new URLSearchParams({ text, kpi }));
            results.replaceChildren(...found.map((item) => h("option", { value: item.node }, LEVELS[item.level])));
          }), 250);
        }
      },
    }),
    results,
  );
}

function valuesTable(data) {
  return h("details", {},
    h("summary", {}, "Show the values as a table"),
    h("div", { class: "scroll" },
      h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Month"),
          ...LINES.map(([, title]) => h("th", { class: "number" }, title)))),
        h("tbody", {}, ...data.points.toReversed().map((point) =>
          h("tr", {}, h("td", {}, formatMonth(point.month)),
            ...LINES.map(([key]) => h("td", { class: "number" }, formatValue(point[key], data.unit)))),
        )),
      ),
    ),
  );
}

function projectionCard(row, unit) {
  const facts = [
    ["Actual to date", row.ytd_actual],
    ["Remaining forecast", row.remaining_forecast],
    ["Projected year", row.projected_fy_actual],
    ["Annual budget", row.annual_budget],
    ["Variance from budget", row.projected_variance],
  ].filter(([, value]) => value !== null);
  return h("section", { class: "card" },
    h("h2", {}, `Financial year ${row.fiscal_year}`),
    h("dl", { class: "facts" }, ...facts.map(([title, value]) =>
      h("div", {}, h("dt", {}, title), h("dd", {}, formatValue(value, unit))))),
  );
}

function anomalyCard(data, chosen) {
  return h("section", { class: "card" },
    h("h2", {}, "Anomalies"),
    data.anomalies.length
      ? h("ul", { class: "anomalies" }, ...data.anomalies.map((item) =>
          h("li", { id: `anomaly-${item.id}`, class: item.id === chosen ? "chosen" : null },
            h("strong", {}, `${formatMonth(item.month)}: ${formatPercent(item.percentage_change)}`),
            h("p", {}, item.explanation),
            item.context && h("p", {}, item.context, h("span", { class: "quiet" }, " (written by a language model)")),
          )))
      : h("p", { class: "quiet" }, "No anomalies in this bucket."),
  );
}

// --- Alerts ------------------------------------------------------------------------------

async function alertCard(data) {
  const existing = (await api("/api/subscriptions")).find(
    (item) => item.node === data.node && item.kpi === data.kpi,
  );
  const scale = data.unit === "Ratio" ? 0.01 : 1;
  const form = h("form", {
      onsubmit: async (event) => {
        event.preventDefault();
        const values = new FormData(form);
        await attempt(() => api("/api/subscriptions", "PUT", {
          node: data.node,
          kpi: data.kpi,
          description: values.get("description"),
          threshold_percent: Number(values.get("threshold")),
          direction: values.get("direction"),
          minimum_delta: Number(values.get("minimum")) * scale,
          enabled: values.has("enabled"),
        }), "Your alert is saved.");
      },
    },
    h("h2", {}, "Email me about this KPI"),
    field("Difference from the forecast, %", "threshold", existing?.threshold_percent ?? 10,
      { type: "number", min: 0, max: 10000, step: "any", required: true }),
    h("label", {}, "When the actual value is",
      h("select", { name: "direction" }, ...[
        ["either", "above or below the forecast"],
        ["above", "above the forecast"],
        ["below", "below the forecast"],
      ].map(([value, title]) => h("option", { value, selected: value === existing?.direction }, title)))),
    field(`Ignore differences smaller than (${data.unit === "Ratio" ? "percentage points" : data.unit})`,
      "minimum", Number(((existing?.minimum_delta ?? 0) / scale).toFixed(4)),
      { type: "number", min: 0, step: "any", required: true }),
    field("Note for the email", "description", existing?.description ?? `${data.kpi} ${data.node}`.slice(0, 200),
      { maxlength: 200, required: true }),
    h("label", { class: "line" },
      h("input", { type: "checkbox", name: "enabled", checked: existing?.enabled ?? true }), "Send emails"),
    h("p", {}, h("button", { class: "main" }, "Save alert")),
  );
  return h("section", { class: "card" }, form);
}

const field = (title, name, value, attributes) =>
  h("label", {}, title, h("input", { name, value, ...attributes }));

async function alertsPage() {
  const items = await api("/api/subscriptions");
  return [
    h("h1", {}, "My alerts"),
    h("p", { class: "quiet" }, "Open a bucket to add an alert or change its threshold."),
    table(["KPI and bucket", "Note", "Threshold", "State", ""], items.map((item) => [
      item.permitted
        ? h("a", { href: boardPath(item.node, item.kpi) }, `${item.kpi}: ${item.node}`)
        : `${item.kpi}: ${item.node}`,
      item.description,
      `${item.threshold_percent}% ${item.direction}`,
      !item.permitted ? "No longer shared with you" : item.enabled ? "On" : "Off",
      h("button", {
        onclick: () => attempt(async () => {
          await api(`/api/subscriptions/${item.id}`, "DELETE");
          await show();
        }),
      }, "Delete"),
    ]), "You have no alerts yet."),
  ];
}

// --- Dead letters ------------------------------------------------------------------------

async function deadLettersPage(parameters) {
  const cursor = new URLSearchParams();
  for (const key of ["after_since", "after_id"]) {
    if (parameters.has(key)) cursor.set(key, parameters.get(key));
  }
  const data = await api("/api/delivery" + (cursor.size ? `?${cursor}` : ""));
  const boxes = data.dead_letters.map((item) =>
    h("input", { type: "checkbox", value: item.id, "aria-label": `Select the email to ${item.email}` }));
  const reason = h("input", { minlength: 5, maxlength: 500, required: true });
  const resolve = async (action) => {
    const ids = boxes.filter((box) => box.checked).map((box) => box.value);
    if (!ids.length) return say("Select at least one email.");
    if (!reason.reportValidity()) return;
    if (action === "discard" && !confirm(`${ids.length} people will not get their email. Discard?`)) return;
    let changed;
    const good = await attempt(async () => {
      ({ changed } = await api("/api/dead-letters", "POST", { action, ids, reason: reason.value }));
      await show();
    });
    if (good) {
      say(action === "retry"
        ? `${changed} emails are queued. The delivery pipeline sends them within the hour.`
        : `${changed} emails are discarded. The log keeps who missed them.`);
    }
  };
  return [
    h("h1", {}, "Delivery backlog"),
    h("p", { class: "quiet" }, "Last 30 days: " +
      (Object.entries(data.states).map(([state, count]) => `${count} ${state.replaceAll("_", " ")}`).join(", ") || "no emails")),
    h("h2", {}, "Unconfirmed submissions"),
    h("p", {}, "Delivery is unverified. The address shown is the user's current address, not necessarily the submitted recipient. Resolution and retry are not supported; retain provider evidence for investigation."),
    h("p", {}, "Aged accepted or submitted operations contribute to backlog alerts but are not listed individually until escalated."),
    table(["Notification ID", "Provider operation ID", "Current address (not verified recipient)", "Reason", "Since"],
      data.reconciliations.map((item) => [
        item.id, item.operation_id || "Unavailable", item.current_recipient, item.error,
        new Date(item.since).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }),
      ]), "No unconfirmed submissions require reconciliation."),
    h("div", { class: "bar" },
      cursor.size > 0 && h("button", { onclick: () => go("/dead-letters") }, "First page"),
      data.reconciliation_next && h("button", {
        onclick: () => go("/dead-letters?" + new URLSearchParams(data.reconciliation_next)),
      }, "Next page"),
    ),
    h("h2", {}, "Dead letters"),
    boxes.length > 0 && h("div", { class: "bar" },
      h("label", { class: "line" }, h("input", {
        type: "checkbox",
        onchange: (event) => boxes.forEach((box) => (box.checked = event.target.checked)),
      }), "Select all"),
      h("label", {}, "Reason", reason),
      h("button", { class: "main", onclick: () => resolve("retry") }, "Retry"),
      h("button", { onclick: () => resolve("discard") }, "Discard"),
    ),
    table(["", "Recipient", "KPI and bucket", "Month", "Attempts", "Last error", "Since"],
      data.dead_letters.map((item, index) => [
        boxes[index], item.email, `${item.kpi}: ${item.node}`, formatMonth(item.month),
        item.attempts, item.last_error, new Date(item.since).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }),
      ]), "The dead letter queue is empty."),
  ].filter(Boolean);
}

// --- Access ------------------------------------------------------------------------------

async function accessPage() {
  const { users, roles } = await api("/api/access");
  const names = new Map(users.map((user) => [user.id, user.name]));
  const editor = h("section", { class: "card" }, roleForm());
  const change = (action, done) => attempt(async () => { await action(); await show(); }, done);
  return [
    h("h1", {}, "Access"),
    h("p", { class: "quiet" },
      "People see a bucket and everything below it through a role. Another administrator must change your own access."),
    h("section", { class: "card" }, h("h2", {}, "People"),
      table(["Name", "Email", "Last seen", ""], users.map((user) => [
        user.name, user.email, formatDate(user.last_seen_at),
        h("button", {
          onclick: () => change(() => api(`/api/access/users/${user.id}`, "PUT", { active: !user.active })),
        }, user.active ? "Deactivate" : "Activate"),
      ]), "Nobody has signed in yet.")),
    h("section", { class: "card" }, h("h2", {}, "Roles"),
      table(["Role", "Can see", "Members", ""], roles.map((role) => [
        role.name,
        role.scopes.map((scope) => `${scope.kpi === "*" ? "All KPIs" : scope.kpi}: ${scope.node}`).join("; "),
        role.members.map((id) => names.get(id)).join(", "),
        h("span", {},
          h("button", { onclick: () => editor.replaceChildren(roleForm(role)) }, "Edit"), " ",
          h("button", {
            onclick: () => confirm(`Delete the role ${role.name}?`) &&
              change(() => api("/api/access/role?" + new URLSearchParams({ name: role.name }), "DELETE")),
          }, "Delete")),
      ]), "No roles yet."),
    ),
    editor,
  ];

  function roleForm(role) {
    const form = h("form", {
        onsubmit: (event) => {
          event.preventDefault();
          const values = new FormData(form);
          const scopes = values.get("scopes").split("\n").map((line) => line.trim()).filter(Boolean)
            .map((line) => {
              const [kpi, ...node] = line.split(":");
              return { kpi: kpi.trim(), node: node.join(":").trim() };
            });
          change(() => api("/api/access/role", "PUT", {
            name: values.get("name"), scopes, members: values.getAll("member"),
          }), "The role is saved.");
        },
      },
      h("h2", {}, role ? `Edit ${role.name}` : "New role"),
      field("Name", "name", role?.name ?? "", { required: true, maxlength: 100, readonly: !!role }),
      h("label", {}, "Can see, one per line as KPI: bucket. Use * for all KPIs.",
        h("textarea", { name: "scopes", rows: 4, required: true, placeholder: "*: FIRM" },
          role?.scopes.map((scope) => `${scope.kpi}: ${scope.node}`).join("\n") ?? "")),
      h("fieldset", {}, h("legend", {}, "Members"), ...users.map((user) =>
        h("label", { class: "line" },
          h("input", { type: "checkbox", name: "member", value: user.id, checked: role?.members.includes(user.id) }),
          `${user.name} (${user.email})`))),
      h("p", {}, h("button", { class: "main" }, "Save role")),
    );
    return form;
  }
}

function table(titles, rows, empty) {
  if (!rows.length) return h("p", { class: "quiet" }, empty);
  return h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ...titles.map((title) => h("th", {}, title)))),
    h("tbody", {}, ...rows.map((row) => h("tr", {}, ...row.map((cell) => h("td", {}, cell))))),
  ));
}

// --- Start -------------------------------------------------------------------------------

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("a[href^='/']");
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey || link.pathname.startsWith("/.auth")) return;
  event.preventDefault();
  go(link.getAttribute("href"));
});
addEventListener("popstate", show);

try {
  me = await api("/api/me");
  document.getElementById("person").textContent = me.name;
  if (me.environment !== "prod") {
    const tag = document.getElementById("environment");
    tag.textContent = me.environment;
    tag.hidden = false;
  }
  if (me.publication) {
    document.getElementById("published").textContent =
      `Actuals to ${formatMonth(me.publication.closed_month)}, updated ${formatDate(me.publication.published_at)}`;
  }
  await show();
} catch (error) {
  say(error.message);
}
