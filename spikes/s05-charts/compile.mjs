// Server side: subset spec plus data -> full renderer spec, written for the browser test.
import { mkdirSync, writeFileSync, readFileSync } from "node:fs";
import * as vl from "vega-lite";
import { attachData } from "./subset.mjs";

const positive = JSON.parse(readFileSync("out-positive.json", "utf8"));
const rows = [];
const groups = ["Werkzeug", "Garten", "Farben", "Elektro"];
for (let i = 0; i < 120; i++) {
  rows.push({ group: groups[i % 4], month: `2025-${String(1 + (i % 12)).padStart(2, "0")}-01`, revenue: (i * 37) % 1000, qty: (i * 7) % 50, n: 5 + (i % 9) });
}
mkdirSync("web/specs", { recursive: true });
writeFileSync("web/specs/index.json", JSON.stringify(Object.keys(positive)));
for (const [name, spec] of Object.entries(positive)) {
  writeFileSync(`web/specs/${name}.json`, JSON.stringify(vl.compile(attachData(spec, rows)).spec));
}
console.log(`compiled ${Object.keys(positive).length} specs`);
