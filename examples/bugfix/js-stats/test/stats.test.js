const test = require("node:test");
const assert = require("node:assert/strict");
const { mean, median } = require("../stats.js");

test("moyenne", () => assert.equal(mean([1, 2, 3, 4]), 2.5));
test("médiane impaire", () => assert.equal(median([3, 1, 2]), 2));
test("médiane paire", () => assert.equal(median([4, 1, 3, 2]), 2.5));
test("médiane avec nombres à plusieurs chiffres", () => assert.equal(median([10, 9, 100, 2, 25]), 10));
test("liste vide", () => assert.throws(() => median([]), RangeError));
