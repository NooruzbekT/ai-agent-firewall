import type { ApprovalStats } from "./types";

// Усталость от одобрений (AWS Agentic AI Lens, AGENTSEC07): одобряют почти всё и за секунды.
const RATE_THRESHOLD = 0.9;
const FAST_DECISION_SECONDS = 10;
const MIN_DECISIONS = 5;

export function approvalFatigue(stats: ApprovalStats): boolean {
  return (
    stats.decided >= MIN_DECISIONS &&
    stats.approval_rate !== null &&
    stats.approval_rate >= RATE_THRESHOLD &&
    stats.median_decision_seconds !== null &&
    stats.median_decision_seconds < FAST_DECISION_SECONDS
  );
}
