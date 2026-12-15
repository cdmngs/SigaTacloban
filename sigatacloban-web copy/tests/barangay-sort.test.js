import assert from "node:assert/strict";
import test from "node:test";
import { searchBarangays, sortBarangays } from "../assets/js/utils/barangay-sort.js";

const barangays = [
  { id: 8, name: "Brgy. 101" },
  { id: 2, name: "Brgy. 2" },
  { id: 5, name: "Brgy. 109A" },
  { id: 1, name: "Brgy. 13" },
  { id: 4, name: "Brgy. 109" },
  { id: 3, name: "Brgy. 3" },
  { id: 6, name: "Brgy. 110" },
  { id: 7, name: "Brgy. 79" },
  { id: 9, name: "San Jose" },
  { id: 10, name: "Ábucay" },
  { id: 11, name: "Unknown / Not recorded" },
  { id: 12, name: "Brgy. 17" },
  { id: 13, name: "Brgy. 6" },
];

test("sorts numbered barangays naturally before named barangays and unknown last", () => {
  assert.deepEqual(sortBarangays(barangays).map(({ name }) => name), [
    "Brgy. 2", "Brgy. 3", "Brgy. 6", "Brgy. 13", "Brgy. 17", "Brgy. 79",
    "Brgy. 101", "Brgy. 109", "Brgy. 109A", "Brgy. 110", "Ábucay",
    "San Jose", "Unknown / Not recorded",
  ]);
});

test("ranks exact number/name before natural numeric prefixes", () => {
  const items = [
    { id: 3, name: "Brgy. 179" },
    { id: 1, name: "Brgy. 79" },
    { id: 2, name: "Brgy. 79A" },
  ];
  assert.equal(searchBarangays(items, "79")[0].name, "Brgy. 79");
  assert.equal(searchBarangays(items, "brgy 79")[0].name, "Brgy. 79");
  assert.deepEqual(searchBarangays([
    { id: 2, name: "Brgy. 10" },
    { id: 4, name: "Brgy. 101" },
    { id: 1, name: "Brgy. 1" },
    { id: 3, name: "Brgy. 11" },
  ], "1").map(({ name }) => name), ["Brgy. 1", "Brgy. 10", "Brgy. 11", "Brgy. 101"]);
});

test("normalizes accents, prefixes, case, punctuation, and spaces", () => {
  const results = searchBarangays([
    { id: 1, name: "Brgy. 1" },
    { id: 2, name: "Brgy. 10" },
    { id: 3, name: "San Jose" },
    { id: 4, name: "Ábucay" },
  ], "  BGY.   1 ");
  assert.deepEqual(results.map(({ name }) => name), ["Brgy. 1", "Brgy. 10"]);
  assert.equal(searchBarangays([{ id: 1, name: "Ábucay" }], "abucay")[0].name, "Ábucay");
  assert.equal(searchBarangays([{ id: 1, name: "Brgy. 79" }], "BARANGAY 79")[0].name, "Brgy. 79");
  assert.equal(searchBarangays([{ id: 1, name: "San Jose" }], "san")[0].name, "San Jose");
});

test("empty search returns all sorted entries; non-empty search excludes unknown", () => {
  assert.equal(searchBarangays(barangays, "").length, barangays.length);
  assert.equal(searchBarangays(barangays, "unknown").length, 0);
  assert.equal(searchBarangays(barangays, "", { limit: 3 }).length, 3);
});

test("138 unique official names plus unknown remain unique", () => {
  const official = Array.from({ length: 138 }, (_, index) => ({
    id: 1000 - index,
    name: `Brgy. ${index + 1}`,
  }));
  const sorted = sortBarangays([...official, { id: 1, name: "Unknown / Not recorded" }]);
  assert.equal(sorted.length, 139);
  assert.equal(new Set(sorted.map(({ name }) => name)).size, 139);
  assert.equal(sorted.at(-1).name, "Unknown / Not recorded");
});
