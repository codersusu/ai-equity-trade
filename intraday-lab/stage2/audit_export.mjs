// Optional, read-only cross-check of the published CSV files using Node.js.
// No strategy code, Python, npm packages, caches, network, or current working
// directory assumptions. Does not verify original prices or rerun signals.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { createHash } from "node:crypto";

const read = path => readFileSync(new URL(path, import.meta.url));
const evidence = new Set();
for (const line of read("evidence.sha256").toString().trimEnd().split("\n")) {
  const [hex, name] = line.split("  ");
  assert(/^[a-zA-Z0-9_.-]+\.(csv|csv\.gz|json|sha256)$/.test(name) && !evidence.has(name));
  assert.equal(createHash("sha256").update(read(name)).digest("hex"), hex, name);
  evidence.add(name);
}
assert.equal(evidence.size, 81);
for (const name of ["mark_checks.csv.gz", "ticket_checks.csv", "start_checks.csv.gz", "results.sha256", "local_run.sha256"]) {
  assert(evidence.has(name));
}
console.log("Evidence files and manifests checked:", evidence.size);
const pins = new Map(read("results.sha256").toString().trim().split("\n").map(line => {
  const [hex, name] = line.split("  ");
  return [name, hex];
}));

function rows(file) {
  const bytes = read("results/" + file);
  assert.equal(createHash("sha256").update(bytes).digest("hex"), pins.get(file), file);
  return parse(file, bytes);
}

function parse(file, bytes) {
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

// Daily intraday observations are a source ledger, not proof of executable prices.
// Check each earlier high against every subsequent low, using the original
// public cash returns for capital. Do not compare a later high to an earlier
// low within a session. The ordered within-day loss is supplied separately.
const marks = new Map(), risk = new Map();
if (pins.has("test/mark_risk.csv")) {
  for (const r of rows("test/mark_risk.csv")) {
    const key = r.window + "/" + r.rule;
    assert(!risk.has(key));
    risk.set(key, r);
  }
  assert.equal(risk.size, 126);
  for (const t of parse("mark_checks.csv.gz", read("mark_checks.csv.gz"))) {
    const key = t.window + "/" + t.rule + "/" + t.date;
    assert(!marks.has(key));
    marks.set(key, t);
  }
}

function checkObservations(r, orders, calendar) {
  const key = r.window + "/" + r.rule;
  const report = risk.get(key);
  assert(report && risk.delete(key));
  const groups = new Map();
  for (const order of orders) {
    if (!groups.has(order.date)) groups.set(order.date, []);
    groups.get(order.date).push(order);
  }
  const list = [], formerHighs = [1];
  let wealth = 1, dd = 0;
  for (const day of calendar) {
    const change = +day[r.rule + "/base"];
    if (!groups.has(day.date)) {
      assert.equal(change, 0);
      continue;
    }
    const id = key + "/" + day.date;
    const t = marks.get(id);
    assert(t && marks.delete(id));
    close(id, change, t.close, 2e-10);
    const group = groups.get(day.date);
    assert.equal(+t.fills, group.length);
    const occupied = new Set();
    for (const order of group) {
      for (let k = +order.entry_min; k < +order.exit_min; k++) occupied.add(k);
    }
    assert.equal(+t.scheduled, occupied.size);
    assert(+t.observed > 0 && +t.observed <= +t.scheduled);
    const low = wealth * (1 + +t.low);
    for (const higher of formerHighs) dd = Math.min(dd, low / higher - 1);
    dd = Math.min(dd, +t.drawdown);
    formerHighs.push(wealth * (1 + +t.high));
    wealth *= 1 + change;
    list.push(t);
  }
  assert.equal(list.length, +report.active);
  assert.equal(orders.length, +report.fills);
  assert.equal(sum(list, t => +t.scheduled), +report.scheduled_minutes);
  assert.equal(sum(list, t => +t.observed), +report.observed_minutes);
  assert.equal(list.filter(t => t.observed === t.scheduled).length, +report.complete_days);
  close(key, 100 * (wealth - 1), report.total_pct);
  close(key, 100 * dd, report.observed_dd_pct);
  close(key, +r.max_dd_pct, report.close_dd_pct);
  close(key, +r.max_dd_pct - 100 * dd, report.depth_added_pp);
  close(key, 100 * Math.min(...list.map(x => +x.low)), report.worst_observation_pct);
  for (const p of [1, 2]) {
    const hit = list.filter(t => +t.low <= -p / 100);
    const suffix = p + "pct";
    assert.equal(hit.length, +report["down_" + suffix]);
    assert.equal(hit.filter(t => +t.close > 0).length, +report["positive_close_after_" + suffix]);
    assert.equal(list.filter(t => +t.close <= -p / 100).length, +report["close_down_" + suffix]);
  }
}

const fromMonth = new Map(rows("test/cash_months.csv").map(t => [t.month, t]));
assert.equal(fromMonth.size, 135);
const restart = new Map();
for (const r of parse("start_checks.csv.gz", read("start_checks.csv.gz"))) {
  const key = [r.start, r.rule, r.scenario, r.months].join("/");
  assert(!restart.has(key));
  restart.set(key, r);
}
assert.equal(restart.size, 14112);

function checkStarts(window, daily, targets, trades, missed) {
  const months = [...new Set(daily.map(d => d.date.slice(0, 7)))];
  const orders = new Map();
  for (const t of [...trades, ...missed]) {
    const key = t.rule + "/" + t.date.slice(0, 7);
    orders.set(key, 1 + (orders.get(key) ?? 0));
  }
  const tests = targets.filter(t => t.scenario === "base" || t.scenario === "stress_late");
  assert.equal(tests.length, 84);
  for (const width of [12, 24]) {
    for (let i = 0; i <= months.length - width; i++) {
      const span = months.slice(i, i + width);
      const first = fromMonth.get(span[0]).first, last = fromMonth.get(span.at(-1)).last;
      const part = daily.filter(d => first <= d.date && d.date <= last);
      let factor = 1;
      for (const m of span) {
        const row = fromMonth.get(m);
        assert.equal(row.window, window);
        if (m !== span[0]) factor *= +row.first_100;
        factor *= +row.rest_100;
      }
      for (const t of tests) {
        const id = [first, t.rule, t.scenario, width].join("/");
        const r = restart.get(id);
        assert(r && restart.delete(id), id);
        assert.equal(r.window, window);
        assert.equal(r.end, last);
        assert.equal(+r.sessions, part.length);
        const count = sum(span, m => orders.get(t.rule + "/" + m) ?? 0);
        assert.equal(count, +r.plans);
        assert.equal(count, +r.trades + +r.missed);
        assert(+r.trades >= +r.unresolved && +r.unresolved >= 0);
        const col = t.rule + "/" + t.scenario;
        const carried = part.reduce((v, d) => v * (1 + +d[col]), 1);
        close(id, (carried - 1) * 100, r.carried_pct);
        close(id, (factor - 1) * 100, r.cash_pct);
        close(id, r.gross_usd - r.costs_usd, r.net_usd);
        close(id, r.net_usd / 300, r.fresh_pct);
        if (!i) close(id, +r.fresh_pct, r.carried_pct);
      }
    }
  }
}

function checkWindow(window, summary) {
  const prefix = (window === "test" ? "test" : "validate") + "/" + window + "/";
  const daily = rows(prefix + "daily.csv.gz");
  const trades = rows(prefix + "trades.csv.gz");
  const missed = rows(prefix + "missed.csv.gz");
  const targets = summary.filter(r => r.window === window);
  checkStarts(window, daily, targets, trades, missed);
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
    if (pins.has("test/mark_risk.csv")) checkObservations(r, orders, daily);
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
assert.equal(restart.size, 0);
console.log("Reconciled 14,112 start calendars, returns on continuing balances and cash references.");
if (pins.has("test/mark_risk.csv")) {
  assert.equal(risk.size + marks.size, 0);
  console.log("Verified drawdown and holding-time summaries for all 126 account windows.");
}
checkSummary("test/rolling_summary", 864);
checkSummary("test/resolution_summary", 480);
checkSummary("test/joint_summary", 720);
console.log("Reconciled 1,512 daily paths and 3,576 summary records including those paths.");
