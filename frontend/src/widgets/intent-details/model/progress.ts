import { actorText } from "@/entities/audit-event";
import { effectKind, effectLabel, isEffect, mainReason } from "@/entities/decision";
import {
  closedReasonText,
  intentStatusLabel,
  isIntentStatus,
  type AdminIntent,
  type Intent,
} from "@/entities/intent";
import type { Operation } from "@/entities/operation";
import { isRefusal, systemFailure } from "@/shared/api";
import { formatMoment, visibleLine } from "@/shared/lib";
import type { GateKind } from "@/shared/ui";

export interface Step {
  key: string;
  title: string;
  detail: string;
  /** `todo` — ещё не было. */
  kind: GateKind | "todo";
}

function at(iso: string | null): string {
  return iso ? formatMoment(iso) : "время неизвестно";
}

/** Чем закончилась заявка, которая до исполнения не дошла; null — ещё идёт или исполнена. */
function stopped(intent: Intent): Step | null {
  const when = at(intent.updated_at);
  switch (intent.status) {
    case "cancelled":
      return { key: "end", title: "Агент отозвал заявку", detail: when, kind: "none" };
    case "expired":
      return intent.decided_by || intent.decision.effect === "allow"
        ? { key: "end", title: "Срок разрешения истёк", detail: when, kind: "none" }
        : { key: "end", title: "Человек не успел решить", detail: when, kind: "none" };
    case "invalidated":
      return {
        key: "end",
        ...(intent.closed_reason === "revoked_by_admin"
          ? { title: "Оператор отозвал разрешение", detail: when }
          : {
              title: "Шлюз закрыл заявку",
              detail: [when, closedReasonText(intent)].filter(Boolean).join(", "),
            }),
        kind: "deny",
      };
    default:
      return null;
  }
}

function human(intent: Intent): Step | null {
  if (intent.decision.effect !== "require_approval") return null;
  if (intent.status === "pending_approval") {
    return { key: "human", title: "Человек решает", detail: "ждём вас", kind: "todo" };
  }
  if (!intent.decided_by) return null;
  const rejected = intent.status === "rejected";
  return {
    key: "human",
    title: rejected ? "Человек отклонил" : "Человек одобрил",
    detail: `${at(intent.decided_at)}, ${actorText(intent.decided_by)}`,
    kind: rejected ? "deny" : "allow",
  };
}

function execution(intent: Intent, operation: Operation | null): Step {
  const step = { key: "execution" };
  switch (operation?.status) {
    case undefined:
      return { ...step, title: "Исполнение", detail: "ещё не было", kind: "todo" };
    case "executing":
      return { ...step, title: "Исполняется", detail: "ждём ответа системы", kind: "wait" };
    case "unknown":
      return {
        ...step,
        title: "Исход неизвестен",
        detail: `система не подтвердила результат, ${at(operation.updated_at)}`,
        kind: "unknown",
      };
    case "failed": {
      const error = operation?.result?.error;
      return {
        ...step,
        title: "Не исполнено",
        detail: typeof error === "string" ? systemFailure(error) : at(intent.updated_at),
        kind: "deny",
      };
    }
    default:
      return {
        ...step,
        title: "Исполнено",
        detail: at(operation?.executed_at ?? null),
        kind: "allow",
      };
  }
}

function rollback(operation: Operation | null): Step | null {
  const step = { key: "rollback" };
  switch (operation?.status) {
    case "rolling_back":
      return { ...step, title: "Откатывается", detail: "ждём ответа системы", kind: "back" };
    case "rolled_back":
      return { ...step, title: "Откачено", detail: at(operation.rolled_back_at), kind: "back" };
    case "rollback_failed": {
      const error = operation.compensation?.error;
      return {
        ...step,
        ...(error && isRefusal(error)
          ? { title: "Откат не удался", kind: "deny" }
          : { title: "Итог отката неизвестен", kind: "unknown" }),
        detail: error ? systemFailure(error) : "причина не указана",
      };
    }
    default:
      return null;
  }
}

/** Ход заявки: обрывается на шаге, после которого продолжения не будет. */
export function progressOf({ intent, operation }: AdminIntent): Step[] {
  const { effect } = intent.decision;
  const steps: (Step | null)[] = [
    {
      key: "asked",
      title: "Агент попросил",
      detail: `${at(intent.created_at)}, ${visibleLine(intent.agent_id)}`,
      kind: "none",
    },
    {
      key: "gateway",
      title: `Шлюз: ${(isEffect(effect) ? effectLabel(effect) : visibleLine(effect)).toLowerCase()}`,
      detail: mainReason(intent.decision, { connector: intent.action }),
      kind: isEffect(effect) ? effectKind(effect) : "unknown",
    },
    human(intent),
  ];
  const end = stopped(intent);
  if (end) steps.push(end);
  else if (!isIntentStatus(intent.status)) {
    steps.push({
      key: "end",
      title: intentStatusLabel(intent.status),
      detail: at(intent.updated_at),
      kind: "unknown",
    });
  } else if (intent.status !== "denied" && intent.status !== "rejected") {
    steps.push(execution(intent, operation), rollback(operation));
  }
  return steps.filter((step) => step !== null);
}
