// Optional offline check. No browser, package installation or market data required.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const read = (file) => readFileSync(new URL(file, import.meta.url), "utf8");
const { scenarios } = JSON.parse(read("../evidence/round1.json")).illustrative_costs;
const source = read("../tools/costs.html").split('<script id="eq-cost-model">')[1].split("</script>")[0];
const model = runInNewContext(source + "\nannualCost", Object.create(null), { timeout: 500 });
const base = { reviews: 252, changes: 12, commission: 1, friction: 5, data: 0, ai: 0 };
const balances = [1000, 10000, 100000];
let checks = 0;
for (const b of balances) {
  for (const [changes, row] of Object.entries(scenarios[b])) {
    const actual = model(b, { ...base, changes: Number(changes) });
    assert.equal(actual.shares, row.shares_per_order);
    assert.equal(actual.orders, row.orders);
    assert.equal(actual.fees, Math.round(Number(row.commissions_usd) * 1e6));
    assert.equal(actual.other, Math.round(Number(row.assumed_friction_usd) * 1e6));
    assert.ok(Math.abs(actual.pct - Number(row.cost_bp_of_start) / 100) < 1e-10);
    checks++;
  }
}
assert.equal(checks, 9);
let count = 0;
function verify(config) {
  for (const b of balances) {
    const { reviews, changes, commission, friction, data, ai } = config;
    if (changes > reviews) {
      assert.throws(() => model(b, config), /Invalid cost scenario/);
      continue;
    }
    const result = model(b, config);
    const perOrder = b === 1000 ? 0.8 : 1;
    const trading = changes * 4 * (perOrder * commission + b * 0.08 * friction / 10000);
    const total = trading + data + ai * reviews / 100;
    assert.equal(result.total, Math.round(1e6 * total));
    assert.ok(Math.abs(result.pct - 100 * total / b) < 1e-10);
    assert.ok(result.parts.every(Number.isSafeInteger));
    assert.equal(result.parts.reduce((x, y) => x + y, 0), result.total);
    count++;
  }
}
function enumerate(fields, config = {}) {
  if (fields.length === 0) return verify(config);
  const [[name, options], ...remaining] = fields;
  for (const n of options) enumerate(remaining, { ...config, [name]: n });
}
enumerate(Object.entries({
  reviews: [12,52,252], changes: [0,4,12,52,252], commission: [0,1],
  friction: [0,5,10,25], data: [0,299,499], ai: [0,1,10,100]
}));
assert.equal(count, 3456);
for (const key of Object.keys(base)) {
  for (const bad of [NaN, -1, null, "0"]) {
    assert.throws(() => model(1000, { ...base, [key]: bad }), /Invalid cost scenario/);
  }
}
console.log(checks + " reference rows and " + count + " valid calculator combinations passed.");
