import type { Tone } from "@/shared/ui";
import type { AuditEventType } from "./types";

const EVENTS: Record<AuditEventType, { label: string; tone: Tone }> = {
  agent_request: { label: "Запрос агента", tone: "neutral" },
  auth_failed: { label: "Неверный ключ", tone: "deny" },
  policy_evaluated: { label: "Политика применена", tone: "neutral" },
  shadow_executed: { label: "Теневой прогон", tone: "neutral" },
  shadow_failed: { label: "Теневой прогон не удался", tone: "deny" },
  intent_denied: { label: "Заявка запрещена", tone: "deny" },
  approval_requested: { label: "Запрошено подтверждение", tone: "approval" },
  approval_granted: { label: "Одобрено человеком", tone: "allow" },
  approval_rejected: { label: "Отклонено человеком", tone: "deny" },
  approval_expired: { label: "Подтверждение истекло", tone: "neutral" },
  token_issued: { label: "Выдан токен", tone: "neutral" },
  token_rejected: { label: "Токен отклонён", tone: "deny" },
  token_reuse_attempt: { label: "Повтор токена", tone: "deny" },
  token_revoked: { label: "Токен отозван", tone: "neutral" },
  params_mismatch: { label: "Подмена параметров", tone: "deny" },
  operation_started: { label: "Операция начата", tone: "neutral" },
  operation_executed: { label: "Операция выполнена", tone: "allow" },
  operation_failed: { label: "Операция не удалась", tone: "deny" },
  operation_unknown: { label: "Исход неизвестен", tone: "unknown" },
  rollback_requested: { label: "Запрошен откат", tone: "rollback" },
  rollback_completed: { label: "Откат выполнен", tone: "rollback" },
  rollback_failed: { label: "Откат не удался", tone: "deny" },
  bypass_attempt_blocked: { label: "Обход шлюза заблокирован", tone: "deny" },
  connector_unavailable: { label: "Целевая система недоступна", tone: "deny" },
  policy_reloaded: { label: "Политика перечитана", tone: "neutral" },
  policy_changed: { label: "Закрыто: политика теперь запрещает", tone: "deny" },
  intent_expired: { label: "Заявка истекла", tone: "neutral" },
  intent_cancelled: { label: "Заявка отозвана", tone: "neutral" },
  chaos_changed: { label: "Режим сбоя изменён", tone: "unknown" },
  demo_reset: { label: "Сброс демо", tone: "neutral" },
};

export const AUDIT_EVENT_TYPES = Object.keys(EVENTS) as AuditEventType[];

export function isAuditEventType(value: unknown): value is AuditEventType {
  return typeof value === "string" && value in EVENTS;
}

export function auditEventLabel(event: AuditEventType): string {
  return EVENTS[event].label;
}

export function auditEventTone(event: AuditEventType): Tone {
  return EVENTS[event].tone;
}

export const AUDIT_GROUPS: { id: string; label: string; events: AuditEventType[] }[] = [
  {
    id: "decisions",
    label: "Решения",
    events: [
      "policy_evaluated",
      "intent_denied",
      "approval_requested",
      "approval_granted",
      "approval_rejected",
      "approval_expired",
      "intent_cancelled",
      "intent_expired",
      "policy_changed",
    ],
  },
  {
    id: "security",
    label: "Безопасность",
    events: [
      "auth_failed",
      "bypass_attempt_blocked",
      "token_reuse_attempt",
      "params_mismatch",
      "token_rejected",
    ],
  },
  {
    id: "operations",
    label: "Операции",
    events: [
      "operation_started",
      "operation_executed",
      "operation_failed",
      "operation_unknown",
      "shadow_executed",
      "shadow_failed",
    ],
  },
  {
    id: "rollback",
    label: "Откаты",
    events: ["rollback_requested", "rollback_completed", "rollback_failed"],
  },
  {
    id: "system",
    label: "Система",
    events: [
      "policy_reloaded",
      "chaos_changed",
      "demo_reset",
      "connector_unavailable",
      "token_issued",
      "token_revoked",
      "agent_request",
    ],
  },
];
