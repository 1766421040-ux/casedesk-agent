import type { Knowledge, Run, Ticket } from "../api";

type Snapshot = {
  callId: string;
  capturedAt: string;
  // null means the lookup explicitly returned "shipping".
  deliveryDays: number | null;
};
export type OrderFacts = Snapshot &
  (
    | { topic: "shipping" }
    | {
        topic: "refund";
        paid: number;
        refunded: number;
        remaining: number;
        ceiling: number;
        returnEligible: boolean;
      }
  );

// Keep in sync with order_snapshot. These constants can reject contradictory
// records, never supply a missing ceiling or increase the lookup result.
export const RETURN_WINDOW_DAYS = 30;
const SINGLE_REFUND_LIMIT = 50_000;

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function unsigned(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function timestamp(value: unknown) {
  return typeof value === "string" &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(
      value,
    )
    ? Date.parse(value)
    : NaN;
}

// The proposal may cite a subset of retrieval results. Check each actual
// citation against the workspace's loaded policy version and exact passage.
function supportsTopic(run: Run, knowledge: Knowledge[], topic: string) {
  const ids = run.proposal?.citations;
  if (
    !Array.isArray(ids) ||
    !ids.length ||
    new Set(ids).size !== ids.length ||
    !Array.isArray(run.evidence) ||
    !Array.isArray(knowledge)
  )
    return false;
  return ids.every((id) => {
    const matches = run.evidence.filter((item) => item?.chunkId === id);
    const item = matches[0];
    if (
      matches.length !== 1 ||
      !item ||
      typeof id !== "string" ||
      !id ||
      item.category !== topic ||
      !unsigned(item.version) ||
      !item.version
    )
      return false;
    const doc = knowledge.find((entry) => entry?.id === item.documentId);
    return (
      doc?.category === topic &&
      doc.version === item.version &&
      Array.isArray(doc.chunks) &&
      doc.chunks.some(
        (chunk) =>
          chunk?.id === id &&
          chunk.version === item.version &&
          chunk.text === item.text,
      )
    );
  });
}

// Lookup and submit are serial. Reject partial/out-of-order traces rather
// than falling back to a previous result or the live order selector.
function lastLookup(run: Run, orderId: string) {
  const calls = run.toolCalls;
  const model = run.provider === "openai-compatible";
  if (
    !Array.isArray(calls) ||
    !calls.length ||
    run.metrics?.toolCalls !== calls.length ||
    (!model && run.provider !== "demo") ||
    !unsigned(run.metrics.providerCalls)
  )
    return;
  const submit = calls.at(-1);
  if (
    submit?.name !== "submit_proposal" ||
    submit.source !== (model ? "model" : "demo") ||
    submit.round !== run.metrics.providerCalls ||
    (model
      ? !submit.round
      : submit.id !== "demo_submit" || submit.round !== 0) ||
    !record(submit.output) ||
    submit.output.accepted !== true ||
    submit.output.execution !== "proposal_only"
  )
    return;

  let previous = timestamp(run.createdAt);
  let latest:
    | (Pick<Snapshot, "capturedAt" | "callId"> & {
        start: number;
        end: number;
        order: Record<string, unknown>;
        ceiling: unknown;
      })
    | undefined;
  const ids = new Set<string>();
  for (const call of calls) {
    const start = timestamp(call?.startedAt);
    const end = timestamp(call?.completedAt);
    if (
      call?.status !== "completed" ||
      call.error != null ||
      typeof call.id !== "string" ||
      !/^[A-Za-z0-9_.:-]{1,180}$/.test(call.id) ||
      ids.has(call.id) ||
      !(previous <= start && start <= end)
    )
      return;
    ids.add(call.id);
    previous = end;
    if (call.name !== "lookup_order") continue;
    const validSource = latest
      ? model &&
        call.source === "model" &&
        unsigned(call.round) &&
        call.round > 0 &&
        call.round < run.metrics.providerCalls
      : call.source === "bootstrap" &&
        call.round === 0 &&
        call.id === "bootstrap_order";
    if (
      !validSource ||
      !record(call.arguments) ||
      call.arguments.orderId !== orderId ||
      !record(call.output) ||
      call.output.untrustedData !== true ||
      !record(call.output.order) ||
      call.output.order.id !== orderId ||
      !call.completedAt
    )
      return;
    latest = {
      callId: call.id,
      capturedAt: call.completedAt,
      start,
      end,
      order: call.output.order,
      ceiling: call.output.maxRefundCents,
    };
  }
  if (previous <= timestamp(run.completedAt)) return latest;
}

export function orderFacts(
  ticket: Ticket,
  visible: Ticket | undefined,
  run: Run,
  knowledge: Knowledge[],
): OrderFacts | undefined {
  const orderId = ticket.orderId;
  if (
    !visible ||
    typeof orderId !== "string" ||
    !orderId.trim() ||
    !Array.isArray(run.steps) ||
    ticket.status !== "open" ||
    visible.id !== ticket.id ||
    visible.status !== ticket.status ||
    visible.version !== ticket.version ||
    visible.orderId !== orderId ||
    visible.latestRunId !== run.id ||
    ticket.latestRunId !== run.id ||
    run.ticketId !== ticket.id ||
    !unsigned(run.ticketVersion) ||
    !run.ticketVersion ||
    ticket.version !== run.ticketVersion + 1 ||
    run.status !== "completed" ||
    run.error !== null ||
    run.approvalId !== null ||
    run.proposal?.action !== "reply" ||
    run.proposal.amountCents !== 0 ||
    (run.terminationReason !== "proposal_submitted" &&
      run.terminationReason !== "final_response")
  )
    return;

  const intake = run.steps[0];
  const guard = run.steps.at(-1);
  const orderStep = run.steps.find((step) => step?.name === "order_lookup");
  if (
    intake?.name !== "intake" ||
    intake.status !== "completed" ||
    !record(intake.input) ||
    intake.input.ticketId !== ticket.id ||
    !record(intake.output) ||
    intake.output.injection_flag !== false ||
    orderStep?.status !== "completed" ||
    !record(orderStep.input) ||
    orderStep.input.orderId !== orderId ||
    guard?.name !== "policy_guard" ||
    guard.status !== "completed" ||
    !record(guard.input) ||
    guard.input.intent !== intake.output.intent ||
    !record(guard.output) ||
    guard.output.termination_reason !== run.terminationReason ||
    guard.output.guarded !== true
  )
    return;
  const topic = intake.output.intent;
  const mode = run.refundRequest?.mode;
  if (
    (topic !== "shipping" && topic !== "refund") ||
    !record(intake.output.refund_request) ||
    intake.output.refund_request.mode !== mode ||
    (topic === "shipping"
      ? mode !== "none"
      : !mode || !["inquiry", "request", "full", "exact"].includes(mode)) ||
    !supportsTopic(run, knowledge, topic)
  )
    return;

  const lookup = lastLookup(run, orderId);
  if (!lookup) return;
  const { callId, capturedAt, order, ceiling } = lookup;
  let deliveryDays = null;
  if (order.status === "delivered") {
    const delivered = timestamp(order.deliveredAt);
    const day = 86_400_000;
    if (
      !unsigned(order.deliveryDays) ||
      !(
        delivered <= lookup.end &&
        order.deliveryDays >= Math.floor((lookup.start - delivered) / day) &&
        order.deliveryDays <= Math.floor((lookup.end - delivered) / day)
      )
    )
      return;
    deliveryDays = order.deliveryDays;
  } else if (
    order.status !== "shipping" ||
    order.deliveryDays !== -1 ||
    order.deliveredAt !== null
  )
    return;

  const snapshot = { callId, capturedAt, deliveryDays };
  const { amountCents: paid, refundedCents: refunded, returnEligible } = order;
  if (
    !unsigned(paid) ||
    !unsigned(refunded) ||
    refunded > paid ||
    typeof returnEligible !== "boolean" ||
    !unsigned(ceiling) ||
    guard.input.maxRefundCents !== ceiling ||
    ceiling > paid - refunded ||
    ceiling > SINGLE_REFUND_LIMIT ||
    (ceiling > 0 &&
      (!returnEligible ||
        deliveryDays === null ||
        deliveryDays > RETURN_WINDOW_DAYS))
  )
    return;
  if (topic === "shipping") return { ...snapshot, topic };
  return {
    ...snapshot,
    topic,
    paid,
    refunded,
    remaining: paid - refunded,
    ceiling,
    returnEligible,
  };
}
