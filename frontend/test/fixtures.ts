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
    },
    risk: { score: 0, level: "low", factors: [] },
    reason: "Refund agreed with the client",
    created_at: "2026-12-23T10:00:00+00:00",
    updated_at: "2026-12-23T10:00:00+00:00",
    decided_by: null,
    decided_at: null,
    expires_at: "2099-01-01T00:00:00+00:00",
    cancel_reason: null,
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
    action: "bank.transfer",
    params: { from_account: "ACC-1001", to_account: "ACC-1002", amount: "75.00" },
    status: "executed",
    result: { transfer_id: "TRF-1" },
    compensation: null,
    executed_at: "2026-12-23T10:00:00+00:00",
    rolled_back_at: null,
    ...overrides,
  };
}

export const connectors: GatewaySchema["ConnectorsResponse"] = {
  items: [
    {
      name: "bank",
      healthy: true,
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
