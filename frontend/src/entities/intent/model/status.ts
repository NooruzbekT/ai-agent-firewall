import type { Tone } from "@/shared/ui";
import type { IntentStatus, RiskLevel } from "./types";

const STATUSES: Record<IntentStatus, { label: string; tone: Tone }> = {
  denied: { label: "Запрещена", tone: "deny" },
  pending_approval: { label: "Ждёт решения", tone: "approval" },
  approved: { label: "Одобрена", tone: "allow" },
  rejected: { label: "Отклонена", tone: "deny" },
  executing: { label: "Выполняется", tone: "neutral" },
  executed: { label: "Выполнена", tone: "allow" },
  failed: { label: "Ошибка", tone: "deny" },
  unknown: { label: "Исход неизвестен", tone: "unknown" },
  invalidated: { label: "Аннулирована", tone: "neutral" },
  cancelled: { label: "Отозвана агентом", tone: "neutral" },
  expired: { label: "Истекла", tone: "neutral" },
  rolled_back: { label: "Откачена", tone: "rollback" },
};

export const INTENT_STATUSES = Object.keys(STATUSES) as IntentStatus[];

export function intentStatusLabel(status: IntentStatus): string {
  return STATUSES[status].label;
}

export function intentStatusTone(status: IntentStatus): Tone {
  return STATUSES[status].tone;
}

export function isIntentStatus(value: unknown): value is IntentStatus {
  return typeof value === "string" && value in STATUSES;
}

const RISKS: Record<RiskLevel, { label: string; tone: Tone }> = {
  low: { label: "Низкий риск", tone: "neutral" },
  medium: { label: "Средний риск", tone: "approval" },
  high: { label: "Высокий риск", tone: "deny" },
  critical: { label: "Критический риск", tone: "deny" },
};

export function riskLabel(level: RiskLevel): string {
  return RISKS[level].label;
}

export function riskTone(level: RiskLevel): Tone {
  return RISKS[level].tone;
}
