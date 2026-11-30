#!/usr/bin/env node

import { readFileSync } from "node:fs";

const [reportPath, minimumText] = process.argv.slice(2);
const minimum = Number(minimumText);

if (!reportPath || !Number.isFinite(minimum) || minimum < 0 || minimum >= 100) {
  console.error("Usage: check_frontend_coverage.mjs COVERAGE_JSON MINIMUM (0 <= MINIMUM < 100)");
  process.exit(2);
}

let report;
try {
  report = JSON.parse(readFileSync(reportPath, "utf8"));
} catch (error) {
  console.error(`Cannot read frontend coverage report ${reportPath}: ${error.message}`);
  process.exit(1);
}

const metrics = [
  ["lines", "l"],
  ["branches", "b"],
  ["functions", "f"],
  ["statements", "s"],
];
const totals = Object.fromEntries(metrics.map(([name]) => [name, [0, 0]]));
const failures = [];

function counts(values) {
  const hits = Object.values(values).flat();
  return [hits.filter((hit) => hit > 0).length, hits.length];
}

function lineCounts(coverage) {
  if (coverage.l) return counts(coverage.l);
  const lines = new Map();
  for (const [id, hits] of Object.entries(coverage.s ?? {})) {
    const line = coverage.statementMap?.[id]?.start?.line;
    if (line === undefined) continue;
    lines.set(line, Math.max(lines.get(line) ?? 0, hits));
  }
  return counts(Object.fromEntries(lines));
}

function aboveMinimum([covered, valid]) {
  return valid === 0 || covered * 100 > valid * minimum;
}

function rate([covered, valid]) {
  return valid === 0 ? "n/a" : `${((covered * 100) / valid).toFixed(2)}%`;
}

for (const [filename, coverage] of Object.entries(report)) {
  const failuresForFile = [];
  for (const [name, key] of metrics) {
    const result = name === "lines" ? lineCounts(coverage) : counts(coverage[key] ?? {});
    totals[name][0] += result[0];
    totals[name][1] += result[1];
    if (!aboveMinimum(result)) failuresForFile.push(`${name} ${rate(result)}`);
  }
  if (failuresForFile.length) failures.push(`${filename}: ${failuresForFile.join(", ")}`);
}

if (Object.keys(report).length === 0 || totals.lines[1] === 0) {
  failures.push("Global frontend coverage report contains no executable source lines");
}
const globalFailures = metrics
  .filter(([name]) => !aboveMinimum(totals[name]))
  .map(([name]) => `${name} ${rate(totals[name])}`);
if (globalFailures.length) failures.push(`global: ${globalFailures.join(", ")}`);

if (failures.length) {
  console.error(`Frontend coverage failed (must be > ${minimum}%):\n${failures.join("\n")}`);
  process.exit(1);
}

console.log(`Every frontend module and the global total are above ${minimum}% for all metrics.`);
