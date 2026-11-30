// Renders every compiled spec with the expression interpreter (no code from strings).
import * as vega from "vega";
import { expressionInterpreter } from "vega-interpreter";

const out = { violations: [], results: {} };
document.addEventListener("securitypolicyviolation", (e) => out.violations.push(`${e.violatedDirective} ${e.blockedURI}`));
const useInterpreter = new URLSearchParams(location.search).get("interpreter") !== "0";
const names = await (await fetch("specs/index.json")).json();
for (const name of names) {
  const spec = await (await fetch(`specs/${name}.json`)).json();
  const el = document.createElement("div");
  document.body.appendChild(el);
  try {
    const runtime = vega.parse(spec, null, useInterpreter ? { ast: true } : {});
    const view = new vega.View(runtime, { renderer: "canvas", container: el, ...(useInterpreter ? { expr: expressionInterpreter } : {}) });
    await view.runAsync();
    const canvas = el.querySelector("canvas");
    out.results[name] = { ok: !!canvas && canvas.width > 0, width: canvas?.width ?? 0 };
  } catch (e) {
    out.results[name] = { ok: false, error: String(e).slice(0, 160) };
  }
}
out.rendered = Object.values(out.results).filter((r) => r.ok).length;
out.total = names.length;
const pre = document.createElement("pre");
pre.id = "result";
pre.textContent = JSON.stringify(out);
document.body.appendChild(pre);
