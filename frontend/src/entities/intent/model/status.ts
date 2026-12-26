import { isKeyOf, visibleLine } from "@/shared/lib";
import type { GateKind, Tone } from "@/shared/ui";
import type { IntentStatus } from "./types";

const STATUSES: Record<IntentStatus, { label: string; tone: Tone; kind: GateKind }> = {
  denied: { label: "Запрещено", tone: "deny", kind: "deny" },
  pending_approval: { label: "Ждёт решения", tone: "approval", kind: "wait" },
  approved: { label: "Одобрено", tone: "allow", kind: "allow" },
  rejected: { label: "Отклонено", tone: "deny", kind: "deny" },
  executing: { label: "Исполняется", tone: "allow", kind: "allow" },
  executed: { label: "Исполнено", tone: "allow", kind: "allow" },
  failed: { label: "Не исполнено", tone: "deny", kind: "deny" },
  unknown: { label: "Исход неизвестен", tone: "unknown", kind: "unknown" },
  invalidated: { label: "Закрыто шлюзом", tone: "deny", kind: "deny" },
  cancelled: { label: "Отозвано агентом", tone: "neutral", kind: "none" },
  expired: { label: "Срок истёк", tone: "neutral", kind: "none" },
  rolled_back: { label: "Откачено", tone: "rollback", kind: "back" },
};

export function isIntentStatus(value: unknown): value is IntentStatus {
  return isKeyOf(STATUSES, value);
}

export function intentStatusLabel(status: string): string {
  return isIntentStatus(status) ? STATUSES[status].label : visibleLine(status);
}

export function intentStatusTone(status: string): Tone {
  return isIntentStatus(status) ? STATUSES[status].tone : "unknown";
}

export function intentStatusKind(status: string): GateKind {
  return isIntentStatus(status) ? STATUSES[status].kind : "unknown";
}
