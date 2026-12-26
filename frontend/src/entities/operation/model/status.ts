import { isKeyOf, visibleLine } from "@/shared/lib";
import type { GateKind, Tone } from "@/shared/ui";
import type { OperationStatus } from "./types";

const STATUSES: Record<OperationStatus, { label: string; tone: Tone; kind: GateKind }> = {
  executing: { label: "Исполняется", tone: "allow", kind: "allow" },
  executed: { label: "Исполнено", tone: "allow", kind: "allow" },
  failed: { label: "Не исполнено", tone: "deny", kind: "deny" },
  unknown: { label: "Исход неизвестен", tone: "unknown", kind: "unknown" },
  rolling_back: { label: "Откатывается", tone: "rollback", kind: "back" },
  rolled_back: { label: "Откачено", tone: "rollback", kind: "back" },
  rollback_failed: { label: "Откат не подтверждён", tone: "deny", kind: "deny" },
};

export function isOperationStatus(value: unknown): value is OperationStatus {
  return isKeyOf(STATUSES, value);
}

export function operationStatusLabel(status: string): string {
  return isOperationStatus(status) ? STATUSES[status].label : visibleLine(status);
}

export function operationStatusTone(status: string): Tone {
  return isOperationStatus(status) ? STATUSES[status].tone : "unknown";
}

export function operationStatusKind(status: string): GateKind {
  return isOperationStatus(status) ? STATUSES[status].kind : "unknown";
}
