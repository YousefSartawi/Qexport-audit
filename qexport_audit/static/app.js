"use strict";

const MAX_FILE_BYTES = 64 * 1024 * 1024;
const MAX_AXES = 8;
const q = (selector) => document.querySelector(selector);
let requestKey = "";
let rawReport = "";
let busy = false;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function stateLabel(status) {
  switch (status) {
    case "pass": return ["Passed", "tone-pass"];
    case "discrepancy": return ["Discrepancy", "tone-fail"];
    default: return ["Inconclusive", "tone-uncertain"];
  }
}

const evidence = new Map([
  ["matched", ["Matched observations", "tone-pass", "Source and export agreed at the mapped coordinates."]],
  ["missing_observation", ["Missing observations", "tone-fail", "Measurements present in the source are absent from the export."]],
  ["changed_value", ["Changed values", "tone-fail", "Exported values differ at the same physical coordinate."]],
  ["unexpected_coordinate", ["Unexpected coordinates", "tone-fail", "The export contains an observation outside the declared source selection."]],
  ["unit_label_changed", ["Changed unit labels", "tone-fail", "Declared unit text differs; no unit conversion was applied."]],
  ["run_identifier_changed", ["Run identifier mismatch", "tone-fail", "The source and export declare different run identifiers."]],
  ["ambiguous_repeated_coordinate", ["Ambiguous repeats", "tone-uncertain", "Measurements repeat at the same coordinates without a separate key to pair them."]],
  ["source_value_unverified", ["Unverified source values", "tone-uncertain", "A source measurement value was absent or could not be verified."]],
  ["unit_unverified", ["Unverified unit labels", "tone-uncertain", "A unit label exists on only one side, so the unit check was inconclusive."]],
  ["empty_source_selection", ["Empty source selection", "tone-uncertain", "No source readings match the declared subset."]],
  ["selection_includes_unobserved_coordinates", ["Unobserved selection coordinates", "tone-uncertain", "The contract lists coordinate values not present in the source."]],
]);

function statusBadge(status) {
  const [label, tone] = stateLabel(status);
  return node("span", label, "badge " + tone);
}

function metric(n, label, tone) {
  const metric = node("div", undefined, "metric " + tone);
  metric.append(node("b", n), node("span", label));
  return metric;
}

function svgPart(tag, attrs = {}) {
  const part = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attrs)) part.setAttribute(name, value);
  return part;
}

function resultTrace(series, counts) {
  const figure = node("figure", undefined, "trace-result");
  const label = node("figcaption");
  label.append(node("b", "SERIES TRACE"), "One segment per declared series, in mapping order.");
  const chart = svgPart("svg", {
    viewBox: "0 0 600 20",
    preserveAspectRatio: "none",
    role: "img",
    "aria-label": counts.pass + " passed, " + counts.discrepancy + " discrepant, " + counts.inconclusive + " inconclusive. Solid segments passed, diagonal stripes indicate discrepancies, dotted segments are inconclusive.",
  });
  const defs = svgPart("defs");
  const striped = svgPart("pattern", {id: "bin-fail-pattern", width: 7, height: 7, patternUnits: "userSpaceOnUse"});
  striped.append(svgPart("path", {d: "M-1 1 1-1m-1 8L7 0m-1 8 2-2", class: "trace-pattern-fail"}));
  const dotted = svgPart("pattern", {id: "bin-uncertain-pattern", width: 6, height: 6, patternUnits: "userSpaceOnUse"});
  dotted.append(svgPart("circle", {cx: 3, cy: 3, r: 0.8, class: "trace-pattern-uncertain"}));
  defs.append(striped, dotted);
  chart.append(defs, svgPart("path", {d: "M0 10h600", class: "output-baseline"}));
  const step = 600 / Math.max(1, series.length);
  series.forEach((item, index) => {
    const className = item.status === "pass" ? "bin-pass" : item.status === "discrepancy" ? "bin-fail" : "bin-uncertain";
    const bar = svgPart("rect", {x: index * step + 2, width: step - 4, y: 4, height: 12, class: className});
    const description = svgPart("title");
    description.textContent = "Series " + (index + 1) + ": " + stateLabel(item.status)[0];
    bar.append(description);
    chart.append(bar);
  });
  const legend = node("ul", undefined, "trace-legend");
  legend.setAttribute("aria-label", "Series trace legend");
  for (const [text, type] of [["Passed", "pass"], ["Discrepancy", "fail"], ["Inconclusive", "uncertain"]]) {
    const entry = node("li");
    const swatch = node("span", undefined, "trace-swatch swatch-" + type);
    swatch.setAttribute("aria-hidden", "true");
    entry.append(swatch, text);
    legend.append(entry);
  }
  figure.append(label, chart, legend);
  return figure;
}

function findingBadge(label, tone, title, subtitle) {
  const finding = node("div", undefined, "finding");
  const content = node("div");
  content.append(node("strong", title));
  if (subtitle) content.append(node("p", subtitle));
  finding.append(node("span", label, "badge " + tone), content);
  return finding;
}

function safeEvidenceText(items) {
  let unsafeNumbers = false;
  const result = JSON.stringify(items, (_key, value) => {
    if (typeof value === "number" && Number.isInteger(value) && !Number.isSafeInteger(value)) {
      unsafeNumbers = true;
      return "(see JSON)";
    }
    return value;
  }, 2);
  return unsafeNumbers ? result + "\n\nUse Download JSON for full precision." : result;
}

function seriesCard(series) {
  const card = node("article", undefined, "series");
  const head = node("div", undefined, "series-head");
  head.append(statusBadge(series.status), node("h3", series.source + " → " + series.export));
  const axes = Object.entries(series.coordinates || {}).map(([a, b]) => a + " → " + b);
  head.append(node("p", axes.length ? "Axes: " + axes.join(", ") : "No mapped axes", "muted"));

  const scope = [];
  if (Number.isInteger(series.source_points)) scope.push(series.source_points + " source observations");
  if (Number.isInteger(series.export_nonempty_points)) scope.push(series.export_nonempty_points + " nonempty export observations");
  if (Number.isInteger(series.excluded_source_points) && series.excluded_source_points > 0) scope.push(series.excluded_source_points + " excluded source observations");
  if (Number.isInteger(series.unit_labels_checked)) {
    scope.push(series.unit_labels_checked === 0 ? "Unit labels not checked" : series.unit_labels_checked + " unit labels checked");
  }
  if (series.run_identifier === "matched") scope.push("Run identifier matched");
  else if (series.run_identifier === "mismatch") scope.push("Run identifier differs");
  else scope.push("Run identifier not checked");
  head.append(node("p", scope.join(" · "), "muted"));
  card.append(head);

  if (series.reason) {
    const [name, tone] = stateLabel(series.status);
    card.append(findingBadge(name, tone, "Why this series could not be matched", series.reason));
  }
  for (const [key, count] of Object.entries(series.counts || {})) {
    const [title, tone, description] = evidence.get(key) || [key.replaceAll("_", " "), "tone-uncertain", ""];
    card.append(findingBadge(String(count), tone, title, description));
  }
  if (Array.isArray(series.examples) && series.examples.length) {
    const box = node("div", undefined, "finding");
    box.append(node("span", "Optional", "badge"));
    const expander = node("details", undefined, "evidence");
    expander.append(node("summary", "Show example coordinate keys"), node("pre", safeEvidenceText(series.examples)));
    box.append(expander);
    card.append(box);
  }
  return card;
}

function showReport(report, raw, demoLabel) {
  if (!report || report.schema !== 1 || !Array.isArray(report.series)) throw new Error("The checker did not return a valid audit report.");
  const [label, tone] = stateLabel(report.status);
  const title = q("#results-title");
  title.textContent = label;
  title.className = tone;
  const counts = { pass: 0, discrepancy: 0, inconclusive: 0 };
  for (const series of report.series) {
    if (series.status === "pass" || series.status === "discrepancy") counts[series.status] += 1;
    else counts.inconclusive += 1;
  }
  q("#result-context").textContent =
    (demoLabel ? "Simulated example: " + demoLabel + " · " : "Local files · ") +
    "Run " + (Number.isSafeInteger(report.run_id) ? report.run_id : "ID in JSON") +
    " · " + report.series.length + " declared series";
  q("#summary").replaceChildren(
    metric(counts.pass, "Passed series", "tone-pass"),
    metric(counts.discrepancy, "Discrepant series", "tone-fail"),
    metric(counts.inconclusive, "Inconclusive series", "tone-uncertain"),
  );
  q("#series-trace").replaceChildren(resultTrace(report.series, counts));
  const content = q("#report-content");
  content.replaceChildren(node("p", report.scope || "Results apply only to the declared mapping.", "muted"));
  for (const series of report.series) content.append(seriesCard(series));
  if (Array.isArray(report.limits)) {
    const details = node("details", undefined, "evidence");
    details.append(node("summary", "What this report does not establish"));
    const items = node("ul");
    for (const limit of report.limits) items.append(node("li", limit));
    details.append(items);
    content.append(details);
  }
  // Keep the original UTF-8 JSON bytes (via text) for any numbers too large for JS.
  rawReport = raw;
  q("#results").hidden = false;
  title.focus({preventScroll: true});
  q("#results").scrollIntoView({block: "start"});
}

async function post(path, body, contentType = "application/json") {
  const headers = {"Content-Type": contentType};
  if (requestKey) headers["X-QExport-Key"] = requestKey;
  const response = await fetch(path, {
    method: "POST", mode: "same-origin", credentials: "omit", redirect: "error",
    headers, body: contentType === "application/json" ? JSON.stringify(body) : body,
    cache: "no-store",
  });
  const raw = await response.text();
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    throw new Error("The local checker did not return a readable response. Check the terminal where you started it.");
  }
  if (!response.ok) throw new Error(typeof data.error === "string" ? data.error : "The local checker could not finish.");
  return {data, raw};
}

function makeAxisInput(labelText, name, placeholder) {
  const label = node("label", labelText);
  const input = document.createElement("input");
  input.type = "text";
  input.name = name;
  input.required = true;
  input.maxLength = 128;
  input.placeholder = placeholder;
  input.spellcheck = false;
  label.append(input);
  return label;
}

function labelAxes() {
  const rows = [...q("#axes").children];
  rows.forEach((row, index) => {
    row.querySelector("b").textContent = "Axis pair " + (index + 1);
    const remove = row.querySelector("button");
    remove.disabled = rows.length === 1;
    remove.setAttribute("aria-label", "Remove axis pair " + (index + 1));
  });
  q("#add-axis").disabled = rows.length >= MAX_AXES;
}

function addAxis(focus = false) {
  if (q("#axes").children.length >= MAX_AXES) return;
  const row = node("div", undefined, "axes-row");
  const title = node("div", undefined, "axis-head");
  const remove = node("button", "Remove", "button quiet");
  remove.type = "button";
  remove.addEventListener("click", () => {
    if (q("#axes").children.length < 2) return;
    clearReport();
    row.remove();
    labelAxes();
    q("#add-axis").focus();
  });
  title.append(node("b"), remove);
  const fields = node("div", undefined, "field-grid");
  fields.append(makeAxisInput("Source axis", "source-axis", "e.g. bias_voltage"),
                makeAxisInput("Export axis", "export-axis", "e.g. voltage"));
  row.append(title, fields);
  q("#axes").append(row);
  labelAxes();
  if (focus) row.querySelector("input").focus();
}

function mappingMode() {
  const isJson = q("#contract-mode").value === "json";
  q("#manual-mapping").hidden = isJson;
  q("#contract-mapping").hidden = !isJson;
  q("#contract-file").required = isJson;
  for (const input of q("#manual-mapping").querySelectorAll("input")) input.disabled = isJson;
}

function manualContract() {
  const valid = /^[A-Za-z_][A-Za-z0-9_.-]{0,127}$/;
  const source = q("#source-measurement").value.trim();
  const exported = q("#export-measurement").value.trim();
  if (!valid.test(source) || !valid.test(exported)) {
    throw new Error("Use a valid source and export parameter name. Start with a letter or underscore.");
  }
  const coordinates = Object.create(null);
  const targets = new Set();
  for (const row of q("#axes").children) {
    const a = row.querySelector("[name=source-axis]").value.trim();
    const b = row.querySelector("[name=export-axis]").value.trim();
    if (!valid.test(a) || !valid.test(b)) throw new Error("Enter a valid name for both sides of every axis pair.");
    if (a === source || b === exported) throw new Error("Do not reuse a measurement name as its own axis.");
    if (Object.hasOwn(coordinates, a) || targets.has(b)) throw new Error("Each source axis and each export axis must be unique.");
    coordinates[a] = b;
    targets.add(b);
  }
  return {schema: 1, series: [{source, export: exported, coordinates, atol: 0, rtol: 0}]};
}

// JSON.parse validates grammar. This second pass rejects ambiguity before
// re-encoding: duplicated keys (including escape-equivalent keys), out-of-range
// numbers that would round during upload, and structures deeper than a contract.
function parseContract(source) {
  let value;
  try { value = JSON.parse(source); }
  catch { throw new Error("The mapping contract is not valid UTF-8 JSON."); }
  const token = /"(?:[^"\\]|\\.)*"|[{}\[\],:]|true|false|null|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  let current = token.exec(source)?.[0];
  function advance() { current = token.exec(source)?.[0]; }
  function scan(depth) {
    if (depth > 20 || current === undefined) throw new Error("The contract is too deeply nested or incomplete.");
    if (current === "{") {
      advance();
      const keys = new Set();
      while (current !== "}") {
        const key = JSON.parse(current);
        if (keys.has(key)) throw new Error("The mapping contract contains a repeated key.");
        keys.add(key);
        advance(); // colon
        advance(); // value
        scan(depth + 1);
        if (current !== ",") break;
        advance();
      }
      advance();
    } else if (current === "[") {
      advance();
      while (current !== "]") {
        scan(depth + 1);
        if (current !== ",") break;
        advance();
      }
      advance();
    } else {
      if (/^-?\d/.test(current)) {
        const n = Number(current);
        if (!Number.isFinite(n) || (Number.isInteger(n) && !Number.isSafeInteger(n))) {
          throw new Error("A number is outside the browser's safe range. Use the CLI for this contract.");
        }
      }
      advance();
    }
  }
  scan(0);
  if (!value || value.schema !== 1 || !Array.isArray(value.series) || value.series.length < 1 || value.series.length > 32) {
    throw new Error("Choose a schema 1 mapping contract with 1–32 series.");
  }
  return value;
}

async function getContract() {
  if (q("#contract-mode").value !== "json") return manualContract();
  const file = q("#contract-file").files[0];
  if (!file || file.size > 32 * 1024) throw new Error("Choose a JSON contract file smaller than 32 KiB.");
  const utf8 = new TextDecoder("utf-8", {fatal: true});
  let source;
  try { source = utf8.decode(await file.arrayBuffer()); }
  catch { throw new Error("The mapping contract is not valid UTF-8 JSON."); }
  return parseContract(source);
}

function clearReport() {
  rawReport = "";
  q("#results").hidden = true;
  q("#report-content").replaceChildren();
  q("#series-trace").replaceChildren();
}

function runWhile(button, progress, error, operation) {
  if (busy) return;
  busy = true;
  clearReport();
  for (const elements of document.querySelectorAll("#audit-form fieldset")) elements.disabled = true;
  q("#run-audit").disabled = true;
  q("#run-demo").disabled = true;
  q("#demo-case").disabled = true;
  button.setAttribute("aria-busy", "true");
  progress.textContent = "Running the local comparison…";
  error.hidden = true;
  error.textContent = "";
  operation().catch((err) => {
    error.textContent = err.message || "The local checker could not finish.";
    error.hidden = false;
  }).finally(() => {
    progress.textContent = "";
    button.removeAttribute("aria-busy");
    for (const elements of document.querySelectorAll("#audit-form fieldset")) elements.disabled = false;
    q("#run-audit").disabled = false;
    q("#run-demo").disabled = false;
    q("#demo-case").disabled = false;
    busy = false;
  });
}

async function auditFiles() {
  const db = q("#db-file").files[0];
  const exp = q("#export-file").files[0];
  if (!db || !exp || db.size === 0 || exp.size === 0) throw new Error("Choose two nonempty input files.");
  if (db.size > MAX_FILE_BYTES || exp.size > MAX_FILE_BYTES) throw new Error("Each input file must be 64 MiB or smaller.");
  const rawId = q("#run-id").value;
  const runId = Number(rawId);
  if (!/^\d+$/.test(rawId) || !Number.isSafeInteger(runId) || runId < 1) {
    throw new Error("Enter a positive run ID within the browser's exact integer range.");
  }
  if (!q("#snapshot").checked) throw new Error("Confirm the database is a standalone snapshot before continuing.");
  const details = q("#details").checked;
  const contract = await getContract();
  const meta = new TextEncoder().encode(JSON.stringify({run_id: runId, db_size: db.size, export_size: exp.size, snapshot: true, details, contract}));
  if (meta.length > 32 * 1024) throw new Error("The contract metadata is too large. Shorten the mapping or use the CLI.");
  const header = new Uint8Array(4);
  new DataView(header.buffer).setUint32(0, meta.length, false);
  const payload = new Blob([header, meta, db, exp], {type: "application/x-qexport-audit"});
  const {data, raw} = await post("/api/audit", payload, payload.type);
  showReport(data, raw, "");
}

async function runDemo() {
  const selected = q("#demo-case");
  const caseId = selected.value;
  const label = selected.selectedOptions[0].textContent;
  const {data, raw} = await post("/api/demo", {case: caseId});
  showReport(data, raw, label);
}

async function boot() {
  const launch = new URLSearchParams(location.hash.slice(1)).get("launch");
  if (location.hash.startsWith("#launch=")) history.replaceState(null, "", location.pathname);
  if (!launch) throw new Error("Open the full private launch link printed in your terminal. Restart the dashboard for a new link after reloading.");
  const {data} = await post("/api/session", {launch});
  if (typeof data.key !== "string" || !data.key) throw new Error("The checker did not open a local session.");
  requestKey = data.key;
  addAxis();
  mappingMode();
  q("#add-axis").addEventListener("click", () => { clearReport(); addAxis(true); });
  q("#contract-mode").addEventListener("change", mappingMode);
  q("#audit-form").addEventListener("input", clearReport);
  q("#audit-form").addEventListener("invalid", clearReport, true);
  q("#demo-case").addEventListener("change", clearReport);
  q("#audit-form").addEventListener("submit", (event) => {
    event.preventDefault();
    runWhile(q("#run-audit"), q("#audit-progress"), q("#audit-error"), auditFiles);
  });
  q("#run-demo").addEventListener("click", () => runWhile(q("#run-demo"), q("#demo-progress"), q("#demo-error"), runDemo));
  q("#download").addEventListener("click", () => {
    if (!rawReport) return;
    const url = URL.createObjectURL(new Blob([rawReport], {type: "application/json"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "qexport-audit-report.json";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  });
  q("#boot").hidden = true;
  q("#workspace").hidden = false;
}

boot().catch((err) => {
  q("#boot").textContent = err.message || "Could not open the local workspace.";
}).finally(() => q("#main").setAttribute("aria-busy", "false"));
