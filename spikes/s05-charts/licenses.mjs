// License check of every installed package against the repository allowlist (OS-03).
import { readFileSync, readdirSync, existsSync } from "node:fs";
import { join } from "node:path";

const allow = new Set(["MIT", "BSD-3-Clause", "BSD-2-Clause", "ISC", "Apache-2.0", "0BSD", "CC0-1.0", "Unlicense", "Zlib", "BlueOak-1.0.0", "Python-2.0"]);
const lock = JSON.parse(readFileSync("package-lock.json", "utf8"));
let bad = 0;
const rows = [];
for (const [path, meta] of Object.entries(lock.packages)) {
  if (!path) continue;
  const pj = join(path, "package.json");
  const lic = existsSync(pj) ? JSON.parse(readFileSync(pj, "utf8")).license : meta.license;
  const parts = String(lic ?? "").replace(/[()]/g, "").split(/ OR /);
  const ok = parts.some((p) => p.split(/ AND /).every((q) => allow.has(q.trim())));
  rows.push(`${path.replace(/^node_modules\//, "")} ${meta.version} ${lic}${ok ? "" : "  <-- NOT ALLOWED"}`);
  if (!ok) bad++;
}
console.log(rows.join("\n"));
console.log(`${rows.length} packages, ${bad} not allowed`);
process.exit(bad ? 1 : 0);
