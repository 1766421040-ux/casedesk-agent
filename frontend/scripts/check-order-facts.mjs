import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const { orderFacts } = await import(
  pathToFileURL("frontend/src/lib/orderFacts.ts")
);
const { knowledge, results } = JSON.parse(readFileSync(0, "utf8"));
const expected = {
  r09: { topic: "shipping", deliveryDays: null, callId: "local_1_0" },
  r10: { topic: "shipping", deliveryDays: 3, callId: "local_1_0" },
  r27: {
    topic: "refund",
    returnEligible: true,
    deliveryDays: 3,
    ceiling: 15900,
  },
  r28: { topic: "refund", returnEligible: false, deliveryDays: 45, ceiling: 0 },
  r29: { topic: "refund", ceiling: 29900 },
  r30: { topic: "refund", ceiling: 15900 },
};
assert.deepEqual(results.map((r) => r.id).sort(), Object.keys(expected));
const out = [];
for (const { id, visible, ticket, run } of results) {
  const before = structuredClone(run);
  const facts = orderFacts(ticket, visible, run, knowledge);
  assert.deepEqual(run, before);
  assert.ok(facts, id);
  assert.equal(run.proposal.action, "reply");
  assert.equal(run.proposal.amountCents, 0);
  assert.equal(run.approvalId, null);
  for (const [k, v] of Object.entries(expected[id]))
    assert.equal(facts[k], v, id);
  if (facts.topic === "shipping")
    assert.deepEqual(Object.keys(facts).sort(), [
      "callId",
      "capturedAt",
      "deliveryDays",
      "topic",
    ]);
  out.push({
    id,
    orderId: ticket.orderId,
    action: run.proposal.action,
    amountCents: run.proposal.amountCents,
    facts,
  });
}
console.log(JSON.stringify(out, null, 2));
