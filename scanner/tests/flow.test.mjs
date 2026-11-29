import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const { createFlow } = createRequire(import.meta.url)("../app/static/flow.js");

test("a read freezes: later reads are ignored", () => {
  const f = createFlow();
  assert.equal(f.state, "scanning");
  assert.equal(f.read("a", 0), true);
  assert.equal(f.state, "card");
  assert.equal(f.read("b", 10), false);
  assert.equal(f.code, "a");
});

test("one send per card, only next() resumes", () => {
  const f = createFlow();
  f.read("a", 0);
  const token = f.startSend();
  assert.ok(token);
  assert.equal(f.startSend(), null);
  assert.equal(f.read("b", 0), false);
  f.done();
  assert.equal(f.state, "result");
  assert.equal(f.startSend(), null);
  assert.equal(f.read("b", 0), false);
  f.next(1000);
  assert.equal(f.read("b", 1001), true);
});

test("a rejected request returns to the card with a new token", () => {
  const f = createFlow();
  f.read("a", 0);
  const first = f.startSend();
  f.back();
  assert.equal(f.state, "card");
  assert.notEqual(f.startSend(), first);
});

test("the item just handled is ignored briefly, others are not", () => {
  const f = createFlow();
  f.read("a", 0);
  f.next(1000);
  assert.equal(f.read("a", 2000), false);
  assert.equal(f.read("a", 4000), true);
});

test("a typed code is never ignored", () => {
  const f = createFlow();
  f.read("a", 0);
  f.next(1000);
  assert.equal(f.read("a"), true);
});

test("each card has its own number, so late replies can be dropped", () => {
  const f = createFlow();
  f.read("a", 0);
  const card = f.card;
  f.next(1);
  f.read("b", 2);
  assert.notEqual(f.card, card);
});
