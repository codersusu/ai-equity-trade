// Optional, read-only cross-check of the published CSV files using Node.js.
// No strategy code, Python, npm packages, caches, network, or current working
// directory assumptions. Does not verify original prices or rerun signals.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { createHash } from "node:crypto";

const read = path => readFileSync(new URL(path, import.meta.url));
const pins = new Map(read("results.sha256").toString().trim().split("\n").map(line => {
  const [hex, name] = line.split("  ");
  return [name, hex];
}));

function rows(file) {
  const bytes = read("results/" + file);
  assert.equal(createHash("sha256").update(bytes).digest("hex"), pins.get(file), file);
  const csv = (file.endsWith(".gz") ? gunzipSync(bytes) : bytes).toString("utf8").trimEnd();
  // These particular exports contain no quoted fields. Fail on schema changes.
  assert(!csv.includes('"'), "Quoted field in " + file);
  const [header, ...records] = csv.split(/\r?\n/);
  const fields = header.split(",");
  assert.equal(new Set(fields).size, fields.length);
  return records.map(line => {
    const values = line.split(",");
    assert.equal(fields.length, values.length, file);
    const out = {};
    fields.forEach((field, j) => { out[field] = values[j]; });
    return out;
  });
}

const sum = (items, value) => items.reduce((total, x) => total + value(x), 0);
const growth = changes => Math.expm1(sum(changes, Math.log1p)) * 100;
const fees = ["commission", "regulatory", "spread", "slip", "outage_cost"];
const joint = ["commission", "regulatory", "friction", "surcharge", "failure"];

function close(name, actual, expected, tolerance = 1e-7) {
  if (Number.isNaN(actual) && expected === "") return;
  assert(expected !== "" && Number.isFinite(actual) &&
         Math.abs(actual - expected) <= tolerance + Math.abs(expected) * 1e-9,
         name + " mismatch, got " + actual + ", expected " + expected);
}

function checkSummary(file, count) {
  const table = rows(file + ".csv");
  assert.equal(table.length, count);
  for (const r of table) {
    const capital = r.capital ? +r.capital : (r.scenario === "10k" ? 10000 : 30000);
    const label = [r.window, r.rule, r.scenario, r.pool, r.capital, r.side_bp].join("/");
    const charges = sum(r.capital ? joint : fees, col => +r[col + "_usd"]);
    if (r.costs_usd !== undefined) close(label + " gross-net", r.gross_usd - r.costs_usd, r.net_usd, 2e-6);
    if (r.commission_usd !== undefined) close(label + " costs", r.gross_usd - charges, r.net_usd, 2e-6);
    close(label + " return", r.net_usd * 100 / capital, r.total_pct);
    assert.equal(+r.trades + +r.missed, +(r.signals ?? r.plans));
    assert(+r.unresolved <= +r.trades);
    if (r.cagr_pct !== undefined) {
      close(label + " CAGR", Math.expm1(Math.log1p(r.total_pct / 100) * 252 / r.days) * 100, r.cagr_pct);
    }
  }
  console.log(file, table.length, "summaries checked");
  return table;
}

function checkWindow(window, summary) {
  const prefix = (window === "test" ? "test" : "validate") + "/" + window + "/";
  const daily = rows(prefix + "daily.csv.gz");
  const trades = rows(prefix + "trades.csv.gz");
  const missed = rows(prefix + "missed.csv.gz");
  const targets = summary.filter(r => r.window === window);
  const keys = targets.map(r => r.rule + "/" + r.scenario);
  assert.equal(new Set(keys).size, 504);
  assert.deepEqual(new Set(Object.keys(daily[0])), new Set(["date", ...keys]));
  assert(daily.every((row, i) => !i || row.date > daily[i - 1].date));

  const totals = new Map();
  for (const t of trades) {
    assert(t.window === window && +t.qty > 0 && +t.qty <= +t.requested);
    assert(+t.entry_min >= +t.entry_plan && +t.decide < +t.entry_min);
    assert(+t.entry_min < +t.exit_min && +t.exit_min >= +t.exit_plan && +t.exit_min <= 390);
    close(t.date + " round trip", t.gross - sum(fees, k => +t[k]), t.pnl, 1e-5);
    const id = t.rule + "/" + t.date;
    const day = totals.get(id) ?? { profit: 0, rate: 0 };
    day.profit += +t.pnl;
    day.rate += +t.contribution;
    totals.set(id, day);
  }

  for (const r of targets) {
    const key = r.rule + "/" + r.scenario;
    const changes = daily.map(row => {
      assert(row[key] !== "" && +row[key] > -1);
      return +row[key];
    });
    const capital = r.scenario === "10k" ? 10000 : 30000;
    let equity = capital, peak = capital, dd = 0;
    const years = {};
    for (const [i, row] of daily.entries()) {
      if (r.scenario === "base") {
        const id = r.rule + "/" + row.date;
        const day = totals.get(id);
        close(id + " rate", day?.rate ?? 0, changes[i], 1e-10);
        close(id + " dollars", day?.profit ?? 0, equity * changes[i], 2e-6);
        totals.delete(id);
      }
      (years[row.date.slice(0, 4)] ??= []).push(changes[i]);
      equity *= 1 + changes[i];
      peak = Math.max(peak, equity);
      dd = Math.min(dd, equity / peak - 1);
    }
    const n = changes.length;
    const mean = sum(changes, v => v) / n;
    const sd = Math.sqrt(sum(changes, v => (v - mean) ** 2) / (n - 1));
    const ordered = [...changes].sort((a, b) => b - a);
    const best = Math.max(...Object.values(years).map(growth));
    assert.equal(+r.days, n);
    close(key + " net", equity - capital, r.net_usd, 2e-6);
    close(key + " total", growth(changes), r.total_pct);
    close(key + " mean", mean * 10000, r.mean_day_bp);
    close(key + " Sharpe", mean * Math.sqrt(252) / sd, r.sharpe);
    close(key + " drawdown", dd * 100, r.max_dd_pct);
    close(key + " ex top", growth(ordered.slice(1)), r.ex_top_pct);
    close(key + " ex five", growth(ordered.slice(5)), r.ex_five_pct);
    close(key + " best year", best, r.best_year_pct);
    close(key + " ex year", (equity / capital / (1 + best / 100) - 1) * 100, r.ex_year_pct);
    if (r.scenario !== "base") continue;
    const orders = trades.filter(x => x.rule === r.rule);
    assert.equal(orders.length, +r.trades);
    assert.equal(missed.filter(x => x.rule === r.rule).length, +r.missed);
    assert.equal(new Set(orders.map(x => x.date)).size, +r.active);
    assert.equal(sum(orders, x => +x.outage), +r.unresolved);
    for (const f of ["gross", ...fees]) close(key + " " + f, sum(orders, t => +t[f]), r[f + "_usd"], 1e-5);
  }
  assert.equal(totals.size, 0);
  console.log(window, daily.length, "sessions,", trades.length, "round trips,", missed.length, "misses");
}

const prior = checkSummary("validate/summary", 1008);
const later = checkSummary("test/summary", 504);
checkWindow("develop", prior);
checkWindow("validate", prior);
checkWindow("test", later);
checkSummary("test/rolling_summary", 864);
checkSummary("test/resolution_summary", 480);
checkSummary("test/joint_summary", 720);
console.log("Reconciled 1,512 daily paths and 3,576 summary records including those paths.");
