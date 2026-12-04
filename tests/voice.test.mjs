// Run with: node --test tests/voice.test.mjs   (pytest runs this too when node is installed)
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const { interpret, MIN_CONF } = createRequire(import.meta.url)("../stitches/static/voice.js");

const word = (w, conf) => ({ word: w, conf, start: 0, end: 1 });

test("single commands", () => {
  assert.deepEqual(interpret({ text: "next", result: [word("next", 0.9)] }).actions, ["next"]);
  assert.deepEqual(interpret({ text: "back", result: [word("back", 0.9)] }).actions, ["back"]);
});

test("undo is the same as back", () => {
  assert.deepEqual(interpret({ text: "undo", result: [word("undo", 0.9)] }).actions, ["back"]);
});

test("a repeated command counts every time (no lost stitches)", () => {
  const r = { text: "next next next", result: [word("next", 0.9), word("next", 0.9), word("next", 0.9)] };
  assert.deepEqual(interpret(r).actions, ["next", "next", "next"]);
});

test("everything outside the grammar is ignored", () => {
  assert.deepEqual(interpret({ text: "[unk]", result: [word("[unk]", 0.9)] }).actions, []);
  assert.deepEqual(interpret({ text: "[unk] next", result: [word("[unk]", 0.9), word("next", 0.8)] }).actions, ["next"]);
  assert.deepEqual(interpret({ text: "" }).actions, []);
});

test("low-confidence commands are not executed but are reported", () => {
  const r = interpret({ text: "next", result: [word("next", MIN_CONF - 0.1)] });
  assert.deepEqual(r.actions, []);
  assert.deepEqual(r.unsure, ["next"]);
});

test("falls back to the plain text when word details are missing", () => {
  assert.deepEqual(interpret({ text: "Next back" }).actions, ["next", "back"]);
});
