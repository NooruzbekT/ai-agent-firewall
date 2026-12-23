import type { GatewaySchema } from "@/shared/api";

export type Policy = GatewaySchema["PolicyView"];
export type PolicyRule = GatewaySchema["RuleView"];
export type PolicyCondition = GatewaySchema["ConditionView"];
export type ConditionOperator = GatewaySchema["Operator"];
