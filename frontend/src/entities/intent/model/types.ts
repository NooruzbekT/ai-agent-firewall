import type { GatewaySchema } from "@/shared/api";

export type Intent = GatewaySchema["IntentView"];
export type AdminIntent = GatewaySchema["AdminIntentView"];
export type IntentStatus = GatewaySchema["IntentStatus"];
export type ClosedReason = GatewaySchema["ClosedReason"];
export type RiskLevel = GatewaySchema["RiskLevel"];
export type DiffItem = GatewaySchema["DiffItemView"];

export interface IntentFilter {
  status?: IntentStatus[];
  agent_id?: string;
  action?: string;
  limit?: number;
}
