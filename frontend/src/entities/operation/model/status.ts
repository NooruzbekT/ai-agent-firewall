import type { Tone } from "@/shared/ui";
import type { OperationStatus } from "./types";

const STATUSES: Record<OperationStatus, { label: string; tone: Tone }> = {
  executing: { label: "Выполняется", tone: "neutral" },
  executed: { label: "Выполнена", tone: "allow" },
  failed: { label: "Ошибка", tone: "deny" },
  unknown: { label: "Исход неизвестен", tone: "unknown" },
  rolling_back: { label: "Откатывается", tone: "rollback" },
  rolled_back: { label: "Откачена", tone: "rollback" },
  rollback_failed: { label: "Откат не удался", tone: "deny" },
};

export const OPERATION_STATUSES = Object.keys(STATUSES) as OperationStatus[];

export function operationStatusLabel(status: OperationStatus): string {
  return STATUSES[status].label;
}

export function isOperationStatus(value: unknown): value is OperationStatus {
  return typeof value === "string" && value in STATUSES;
}

export function operationStatusTone(status: OperationStatus): Tone {
  return STATUSES[status].tone;
}
