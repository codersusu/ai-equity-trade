// Optional independent replay: python verify_trios.py --tape
// Fund bars arrive over stdin, never written to disk by this checker.
// Use scalar balances, keep pending proceeds until the next settlement day,
// recreate the trigger and rank from time-stamped columns, and match all rows.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";

const { days, funds } = JSON.parse(readFileSync(0, "utf8"));
const names = Object.keys(funds).sort();
const core = names.filter(s => funds[s] === "core");
assert.deepEqual(core, ["IWM", "QQQ", "SPY"]);
const periods = { develop: [], validate: [], test: [] };
const tier = { core: [1,3], sector: [2,6], style: [2,6], industry: [3,8], overseas: [3,8] };
const cent = x => Math.ceil(100*x-1e-10)/100;
const profiles = ["", "stress_", "stress_late_", "cheap_"];
const path = join(process.argv[2], "test", "trio_paths.csv.gz");
// Only the Python verifier requests these portfolio returns. No prices or
// identifiers leave the local pair of processes, even in this mode.
const exporting = process.argv[3] === "--daily";
const returns = exporting ? Buffer.alloc(16279*813*8) : null;
let position = 0;
const csv = gunzipSync(readFileSync(path)).toString().trimEnd();
assert(!csv.includes('"'));
const [header, ...lines] = csv.split("\n");
const cols = header.split(",");
assert.equal(lines.length, 48837);

function holiday(iso) {
  const d = new Date(iso+"T00:00:00Z");
  const month = d.getUTCMonth()+1, day = d.getUTCDate(), monday = d.getUTCDay() === 1;
  return (month === 10 && monday && day >= 8 && day <= 14) ||
         (month === 11 && (day === 11 || day === 12 && monday));
}

for (const date of Object.keys(days).sort()) {
  const group = date < "2020" ? "develop" : date < "2023" ? "validate" : "test";
  const bars = {};
  for (const [sym, row] of Object.entries(days[date])) {
    const [last, a, b, size, normal, late, t386, t387, t388, t389] = row;
    if (!a || !b) continue;
    const end = t386 || t387 || t388 || t389;
    const delayed = t388 || t389;
    bars[sym] = { score:b/a-1, ref:b, cap:Math.floor(.01*size), normal, late,
      end: end || last, delayed: delayed || last, gap: !end, lateGap: !delayed,
      level: tier[funds[sym]] };
  }
  periods[group].push({bars, holiday:holiday(date)});
}
for (const [i, group] of Object.keys(periods).entries()) {
  assert.equal(periods[group].length, [1258,756,813][i]);
}

function choose(group, label) {
  const [kind, suffix] = label.split(".");
  const trio = suffix.split("-");
  assert(trio.length === 3 && new Set(trio).size === 3);
  const added = kind === "add";
  assert(added ? trio.every(s => !core.includes(s)) : kind === "replace");
  const gate = added ? core : trio;
  const pool = added ? core.concat(trio).sort() : trio.slice().sort();
  const picks = [];
  for (const {bars} of periods[group]) {
    let ok = true;
    for (const s of gate) if (!bars[s] || bars[s].score <= 0) { ok=false; break; }
    let top = null;
    if (ok) {
      for (const s of pool) {
        const bar = bars[s];
        if (bar && (!top || bar.score > top.score)) top = bar;
      }
    }
    picks.push(top);
  }
  return picks;
}

function check(values, profile, picks) {
  const record = exporting && profile === "" && values.window === "test";
  const late = profile === "stress_late_";
  const stress = late || profile === "stress_";
  let orders=0, trades=0, out=0, gross=0, cash=30000, pending=0, nav=30000;
  let high=nav, dd=0, sum=0, squares=0;
  // Zero is also available on inactive days.
  const top = [0,0,0,0,0];
  const dates = periods[values.window];
  for (let d=0; d<dates.length; d++) {
    if (!dates[d].holiday) { cash+=pending; pending=0; }
    const p = picks[d];
    if (!p) continue;
    orders++;
    const qty = Math.min(Math.floor(.90*cash/p.ref), p.cap);
    const open = late ? p.late : p.normal;
    if (!qty || !open) continue;
    const close = late ? p.delayed : p.end;
    const gap = late ? p.lateGap : p.gap;
    const friction = (profile === "cheap_" ? 1 : p.level[Number(stress)])*.0001;
    const buy = open*(1+friction);
    const sell = close*(1-friction-(gap ? .005 : 0));
    const commission = price => cent(Math.min(.01*qty*price, Math.max(1.,.005*qty)));
    const cat = cent(.000003*qty);
    const debit = qty*buy+commission(buy)+cat;
    if (debit > cash) continue;
    const saleFees = cat+cent((20.60/1e6)*qty*sell)+cent(Math.min(.000195*qty,9.79));
    const credit = qty*sell-commission(sell)-saleFees;
    cash-=debit;
    pending+=credit;
    gross+=qty*(close-open);
    trades++;
    if (gap) out++;
    const r = (credit-debit)/nav;
    if (record) returns.writeDoubleLE(r, (position*813+d)*8);
    if (r > top[0]) {
      let j=0;
      while (j<4 && top[j+1]<r) { top[j]=top[j+1]; j++; }
      top[j]=r;
    }
    sum+=r;
    squares+=r*r;
    nav+=credit-debit;
    high=Math.max(high,nav);
    dd=Math.min(dd,nav/high-1);
  }
  assert(Math.abs(nav-cash-pending)<1e-6);
  if (record) position++;
  function compare(field, actual, tol=1e-7) {
    const expected = +values[field];
    if (!(Math.abs(actual-expected)<=tol))
      throw new Error([values.basket, values.window, field, actual, expected].join(" "));
  }
  compare("signals",orders);
  compare(profile+"trades",trades);
  compare(profile+"missed",orders-trades);
  compare(profile+"unresolved",out);
  compare(profile+"total_pct",100*(nav/30000-1));
  assert(dates.length-trades>=5);
  compare(profile+"ex_five_pct",100*(nav/30000/top.reduce((a,x)=>a*(1+x),1)-1));
  if (profile === "") {
    const sd = Math.sqrt((squares-sum*sum/dates.length)/(dates.length-1));
    compare("max_dd_pct",100*dd);
    compare("gross_usd",gross,1e-5);
    compare("fees_usd",gross-nav+30000,1e-5);
    compare("daily_bp",sum*1e4/dates.length);
    compare("sharpe",sum*Math.sqrt(252)/dates.length/sd);
  }
}

for (const line of lines) {
  const fields = line.split(",");
  assert.equal(fields.length, cols.length);
  const row = Object.fromEntries(cols.map((k,i)=>[k,fields[i]]));
  const picks = choose(row.window, row.basket);
  for (const cost of profiles) check(row, cost, picks);
}
console.error("Independent Node cash replay verified", lines.length*profiles.length, "roster-period-cost paths");
if (exporting) {
  assert.equal(position, 16279);
  process.stdout.write(returns);
}
