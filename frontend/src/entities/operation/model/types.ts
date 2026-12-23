import type { GatewaySchema } from "@/shared/api";

export type Operation = GatewaySchema["OperationView"];
export type OperationStatus = GatewaySchema["OperationStatus"];

export interface OperationFilter {
  status?: OperationStatus[];
  action?: string;
  intent_id?: string;
  limit?: number;
}
