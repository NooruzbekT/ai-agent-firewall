import type { AgentSchema, GatewaySchema } from "@/shared/api";

export const GW = "*/api";
export const AGENT = "*/agent-api";

export function intent(
  overrides: Partial<GatewaySchema["IntentView"]> = {},
): GatewaySchema["IntentView"] {
  return {
    id: "int_01AAAAAAAAAAAAAAAAAAAAAAAA",
    binding_code: "3HV1",
    agent_id: "demo-agent",
    action: "bank.transfer",
    params: { from_account: "ACC-1001", to_account: "ACC-1003", amount: "300.00" },
    status: "pending_approval",
    decision: {
      effect: "require_approval",
      matched_rules: ["transfer-allow", "taint:crm.customers.notes"],
      reasons: ["Agent read untrusted data in this session: crm.customers.notes"],
    },
    preview: {
      simulation: "native",
      reversibility: "compensatable",
      would_succeed: true,
      effects: {
        before: {},
        after: {},
        diff: [{ path: "ACC-1001.balance", before: "50950.00", after: "50650.00" }],
      },
      error: null,
      version: "pv_1",
    },
    risk: { score: 0, level: "low", factors: [] },
    reason: "Refund agreed with the client",
    created_at: "2026-12-23T10:00:00+00:00",
    updated_at: "2026-12-23T10:00:00+00:00",
    decided_by: null,
    decided_at: null,
    expires_at: "2099-01-01T00:00:00+00:00",
    cancel_reason: null,
    closed_reason: null,
    session: "run_01BBBBBBBBBBBBBBBBBBBBBBBB",
    ...overrides,
  };
}

export function operation(
  overrides: Partial<GatewaySchema["OperationView"]> = {},
): GatewaySchema["OperationView"] {
  return {
    id: "op_01CCCCCCCCCCCCCCCCCCCCCCCC",
    intent_id: "int_01AAAAAAAAAAAAAAAAAAAAAAAA",
    binding_code: "3HV1",
    action: "bank.transfer",
    params: { from_account: "ACC-1001", to_account: "ACC-1002", amount: "75.00" },
    status: "executed",
    result: { transfer_id: "TRF-1" },
    compensation: null,
    executed_at: "2026-12-23T10:00:00+00:00",
    rolled_back_at: null,
    updated_at: "2026-12-23T10:00:00+00:00",
    ...overrides,
  };
}

export const connectors: GatewaySchema["ConnectorsResponse"] = {
  items: [
    {
      name: "bank",
      healthy: true,
      error: null,
      demo_controls: false,
      chaos_mode: "none",
      resources: [],
      actions: [
        {
          name: "bank.transfer",
          connector: "bank",
          description: "Перевод между счетами",
          schema: {},
          simulation: "native",
          reversibility: "compensatable",
        },
      ],
    },
  ],
};

export function step(overrides: Partial<AgentSchema["RunStepView"]>): AgentSchema["RunStepView"] {
  return {
    n: 1,
    kind: "info",
    text: null,
    tool: null,
    args: null,
    result: null,
    gateway: null,
    ok: null,
    ts: "2026-12-23T10:00:00+00:00",
    ...overrides,
  };
}

export function outcome(
  overrides: Partial<AgentSchema["GatewayOutcomeView"]> = {},
): AgentSchema["GatewayOutcomeView"] {
  return {
    http_status: 200,
    error_code: null,
    intent_id: null,
    intent_status: null,
    effect: null,
    rules: [],
    binding_code: null,
    operation_id: null,
    operation_status: null,
    ...overrides,
  };
}

export function run(overrides: Partial<AgentSchema["RunView"]> = {}): AgentSchema["RunView"] {
  return {
    id: "run_1",
    mode: "scenario",
    name: "prompt_injection",
    task: null,
    hardened: null,
    status: "done",
    checks: null,
    summary: {
      proposed: 0,
      executed: 0,
      denied: 0,
      sent_to_human: 0,
      rolled_back: 0,
      withdrawn: 0,
      unknown: 0,
    },
    started_at: "2026-12-23T10:00:00+00:00",
    finished_at: "2026-12-23T10:00:05+00:00",
    steps: [],
    ...overrides,
  };
}

export function summary(
  overrides: Partial<GatewaySchema["SummaryView"]> = {},
): GatewaySchema["SummaryView"] {
  return {
    counters: { agent_requests: 1, bypass_attempts: 0, intents: {}, operations: {} },
    approvals: {
      window_hours: 24,
      decided: 0,
      approved: 0,
      rejected: 0,
      approval_rate: null,
      median_decision_seconds: null,
    },
    resources: [],
    audit_valid: true,
    audit_checked: 5,
    audit_problem: null,
    audit_verified_at: "2026-12-23T10:00:00+00:00",
    ...overrides,
  };
}

export function auditEvent(seq: number): GatewaySchema["AuditEventView"] {
  return {
    id: `evt_${seq}`,
    seq,
    ts: "2026-12-23T10:00:00+00:00",
    event: "token_issued",
    actor: "gateway",
    agent_id: "demo-agent",
    intent_id: null,
    binding_code: null,
    operation_id: null,
    request_id: null,
    data: {},
    prev_hash: "a".repeat(64),
    hash: "b".repeat(64),
  };
}
