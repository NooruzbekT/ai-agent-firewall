import { formatValue } from "@/shared/lib";
import type { ConditionOperator, PolicyCondition } from "./types";

const OPERATORS: Record<ConditionOperator, string> = {
  eq: "=",
  ne: "≠",
  gt: ">",
  gte: "≥",
  lt: "<",
  lte: "≤",
  in: "∈",
  not_in: "∉",
  contains_any: "содержит любое из",
  matches: "соответствует",
};

export function conditionText(condition: PolicyCondition): string {
  return `${condition.field} ${OPERATORS[condition.op]} ${formatValue(condition.value)}`;
}
