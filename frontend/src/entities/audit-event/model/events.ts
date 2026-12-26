import { isKeyOf, visibleLine } from "@/shared/lib";
import type { Tone } from "@/shared/ui";
import type { AuditEventType } from "./types";

/** Цвет — только у решений, отказов, отката и событий безопасности. */
const EVENTS: Record<AuditEventType, { label: string; tone: Tone | null }> = {
  agent_request: { label: "Запрос агента", tone: null },
  auth_failed: { label: "Отказ в доступе", tone: "deny" },
  policy_evaluated: { label: "Проверено по правилам", tone: null },
  shadow_executed: { label: "Рассчитаны последствия", tone: null },
  shadow_failed: { label: "Последствия не рассчитаны", tone: "deny" },
  intent_denied: { label: "Заявка запрещена", tone: "deny" },
  approval_requested: { label: "Запрошено подтверждение", tone: "approval" },
  approval_granted: { label: "Одобрено человеком", tone: "allow" },
  approval_rejected: { label: "Отклонено человеком", tone: "deny" },
  approval_expired: { label: "Человек не успел решить", tone: null },
  preview_changed: { label: "Данные изменились до решения", tone: "approval" },
  policy_changed: { label: "Правила стали строже", tone: "deny" },
  intent_expired: { label: "Срок заявки истёк", tone: null },
  intent_cancelled: { label: "Заявка отозвана агентом", tone: null },
  token_issued: { label: "Выдано разрешение на одно исполнение", tone: null },
  token_rejected: { label: "Разрешение не принято", tone: "deny" },
  token_reuse_attempt: { label: "Повторное исполнение отклонено", tone: "deny" },
  token_revoked: { label: "Разрешение отозвано", tone: null },
  params_mismatch: { label: "Параметры не совпали", tone: "deny" },
  operation_started: { label: "Исполнение начато", tone: null },
  operation_executed: { label: "Исполнено", tone: "allow" },
  operation_failed: { label: "Не исполнено", tone: "deny" },
  operation_unknown: { label: "Исход неизвестен", tone: "unknown" },
  rollback_requested: { label: "Запрошен откат", tone: "rollback" },
  rollback_completed: { label: "Откачено", tone: "rollback" },
  rollback_failed: { label: "Откат не подтверждён", tone: "deny" },
  bypass_attempt_blocked: { label: "Обход шлюза заблокирован", tone: "deny" },
  connector_unavailable: { label: "Система не ответила", tone: "deny" },
  policy_reloaded: { label: "Правила перечитаны", tone: null },
  chaos_changed: { label: "Учебный сбой", tone: "unknown" },
  demo_reset: { label: "Сброс демо-данных", tone: null },
};

export function isAuditEventType(value: unknown): value is AuditEventType {
  return isKeyOf(EVENTS, value);
}

export function auditEventLabel(event: string): string {
  return isAuditEventType(event) ? EVENTS[event].label : visibleLine(event);
}

export function auditEventTone(event: string): Tone | null {
  return isAuditEventType(event) ? EVENTS[event].tone : null;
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
      "preview_changed",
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
