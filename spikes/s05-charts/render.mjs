// S5 part 1: positive specs pass the subset and render to SVG with code
// generation from strings disabled (the Node equivalent of a CSP without
// 'unsafe-eval'). A control render without the interpreter must fail.
import * as vega from "vega";
import * as vl from "vega-lite";
import { expressionInterpreter } from "vega-interpreter";
import { writeFileSync } from "node:fs";
import { SCHEMA, attachData } from "./subset.mjs";

// The schema check runs on the server (Python, check_specs.py); here only rendering.
writeFileSync("out-subset.schema.json", JSON.stringify(SCHEMA, null, 2));

function rows(n) {
  const out = [];
  let s = 20261117;
  const r = () => ((s = (s * 1103515245 + 12345) % 2147483648) / 2147483648);
  const groups = ["Werkzeug", "Garten", "Farben", "Elektro"];
  for (let i = 0; i < n; i++) {
    const m = String(1 + (i % 12)).padStart(2, "0");
    out.push({ group: groups[i % 4], month: `2025-${m}-01`, revenue: Math.round(r() * 1000), qty: Math.round(r() * 50), n: 5 + (i % 9) });
  }
  return out;
}

export const POSITIVE = {
  bar: { title: "Umsatz je Warengruppe", mark: "bar", encoding: { x: { field: "group", type: "nominal" }, y: { field: "revenue", type: "quantitative", aggregate: "sum", scale: { zero: true } } } },
  grouped_bar: { mark: "bar", encoding: { x: { field: "month", type: "temporal", timeUnit: "month" }, y: { field: "revenue", type: "quantitative", aggregate: "sum" }, color: { field: "group", type: "nominal" } } },
  line: { mark: { type: "line", point: true }, encoding: { x: { field: "month", type: "temporal", timeUnit: "yearmonth" }, y: { field: "qty", type: "quantitative", aggregate: "sum" } } },
  area: { mark: "area", encoding: { x: { field: "month", type: "temporal", timeUnit: "yearmonth" }, y: { field: "revenue", type: "quantitative", aggregate: "sum", stack: "zero" }, color: { field: "group", type: "nominal" } } },
  point: { mark: { type: "point", tooltip: true }, encoding: { x: { field: "qty", type: "quantitative" }, y: { field: "revenue", type: "quantitative" }, tooltip: [{ field: "group", type: "nominal" }] } },
  histogram: { mark: "bar", encoding: { x: { field: "revenue", type: "quantitative", bin: { maxbins: 20 } }, y: { type: "quantitative", aggregate: "count" } } },
  boxplot: { mark: "boxplot", encoding: { x: { field: "group", type: "nominal" }, y: { field: "revenue", type: "quantitative" } } },
  heatmap: { mark: "rect", encoding: { x: { field: "month", type: "ordinal", timeUnit: "month" }, y: { field: "group", type: "nominal" }, color: { field: "revenue", type: "quantitative", aggregate: "sum", scale: { scheme: "blues" } } } },
  filtered: { mark: "bar", transform: [{ filter: { field: "group", oneOf: ["Garten", "Holz"] } }], encoding: { x: { field: "group", type: "nominal" }, y: { field: "n", type: "quantitative", aggregate: "sum" } } },
};

async function render(spec, useInterpreter) {
  const compiled = vl.compile(attachData(spec, rows(120))).spec;
  const runtime = vega.parse(compiled, null, useInterpreter ? { ast: true } : {});
  const view = new vega.View(runtime, { renderer: "none", ...(useInterpreter ? { expr: expressionInterpreter } : {}) });
  const svg = await view.toSVG();
  view.finalize();
  return svg;
}

writeFileSync("out-positive.json", JSON.stringify(POSITIVE, null, 2));
const results = {};
let ok = 0;
for (const [name, spec] of Object.entries(POSITIVE)) {
  let svgBytes = 0, error = null;
  try {
    svgBytes = (await render(spec, true)).length;
  } catch (e) {
    error = String(e).slice(0, 200);
  }
  // Namespace declarations are identifiers, not addresses; everything else counts.
  const external = svgBytes
    ? /(https?:|href=|url\((?!#)|<script|<foreignObject)/i.test((await render(spec, true)).replace(/\sxmlns(:\w+)?="[^"]*"/g, ""))
    : null;
  results[name] = { svgBytes, external, error };
  if (svgBytes > 0 && !external) ok++;
}
let control;
try {
  await render(POSITIVE.bar, false);
  control = "rendered without interpreter (flag not effective)";
} catch (e) {
  control = `failed as expected: ${String(e).split("\n")[0].slice(0, 160)}`;
}
const evalBlocked = (() => { try { new Function("return 1")(); return false; } catch { return true; } })();
console.log(JSON.stringify({ node: process.version, codeGenerationBlocked: evalBlocked, vega: vega.version, vegaLite: vl.version, positive: Object.keys(POSITIVE).length, renderedOk: ok, controlWithoutInterpreter: control, results }, null, 2));
process.exit(ok === Object.keys(POSITIVE).length && evalBlocked ? 0 : 1);
