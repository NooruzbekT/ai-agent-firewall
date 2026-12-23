import type { GatewaySchema } from "@/shared/api";

export type AuditEvent = GatewaySchema["AuditEventView"];
export type AuditEventType = GatewaySchema["AuditEventType"];
export type AuditVerification = GatewaySchema["AuditVerifyView"];

export interface AuditFilter {
  event?: AuditEventType[];
  intent_id?: string;
  agent_id?: string;
}
