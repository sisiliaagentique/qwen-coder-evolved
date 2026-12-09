const test = require("node:test");
const assert = require("node:assert/strict");
const { mean, median } = require("../stats.js");

test("mean", () => assert.equal(mean([1, 2, 3, 4]), 2.5));
test("odd median", () => assert.equal(median([3, 1, 2]), 2));
test("even median", () => assert.equal(median([4, 1, 3, 2]), 2.5));
test("median with multi-digit numbers", () => assert.equal(median([10, 9, 100, 2, 25]), 10));
test("empty list", () => assert.throws(() => median([]), RangeError));
