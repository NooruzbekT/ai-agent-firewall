import type { GatewayOutcome, RunStep } from "@/entities/agent-run";
import {
  effectKind,
  effectLabel,
  effectTone,
  isEffect,
  isTaintRule,
  mainReason,
  taintText,
} from "@/entities/decision";
import {
  intentStatusKind,
  intentStatusLabel,
  intentStatusTone,
  isIntentStatus,
} from "@/entities/intent";
import {
  isOperationStatus,
  operationStatusKind,
  operationStatusLabel,
  operationStatusTone,
} from "@/entities/operation";
import { errorText } from "@/shared/api";
import { isRecord, visibleLine } from "@/shared/lib";
import type { GateKind, Tone } from "@/shared/ui";

export interface Reply {
  gate: GateKind;
  tone: Tone;
  title: string;
  text?: string | null;
  code?: string | null;
  intent?: { id: string; label: string };
  note?: string;
}

export interface ReplyContext {
  /** Эффекты правил действующей политики по ID. */
  effects: ReadonlyMap<string, string>;
  settled: ReadonlySet<string>;
}

export function pendingReply(call: RunStep, running: boolean): Reply {
  if (!running)
    return { gate: "none", tone: "neutral", title: "Ответа нет, запуск закончился раньше" };
  const id = call.args?.intent_id;
  const intent = (label: string) => (typeof id === "string" ? { intent: { id, label } } : {});
  if (call.tool === "wait_for_approval")
    return {
      gate: "wait",
      tone: "approval",
      title: "Ждём вас",
      ...intent("Решить заявку"),
      note: "Агент стоит, пока вы не решите.",
    };
  if (call.tool === "wait_for_rollback")
    return {
      gate: "wait",
      tone: "approval",
      title: "Ждём отката",
      ...intent("Откатить операцию"),
      note: "Откатить может только человек.",
    };
  return { gate: "none", tone: "neutral", title: "Ждём ответа" };
}

export function gatewayReply(
  call: RunStep,
  result: RunStep,
  gateway: GatewayOutcome,
  context: ReplyContext,
): Reply {
  if (gateway.http_status === null || gateway.http_status >= 400) return refusal(result, gateway);
  switch (call.tool) {
    case "preview_operation":
      return decisionReply(result, gateway, context);
    case "wait_for_approval":
      return gateway.intent_status === "pending_approval"
        ? { gate: "wait", tone: "approval", title: "Решения не было, пока агент ждал" }
        : intentReply(gateway);
    case "get_intent":
      return {
        ...intentReply(gateway),
        ...(gateway.intent_id && { intent: { id: gateway.intent_id, label: "Открыть заявку" } }),
      };
    case "wait_for_rollback":
      return gateway.intent_status === "rolled_back"
        ? intentReply(gateway)
        : { gate: "wait", tone: "approval", title: "Отката не было, пока агент ждал" };
    case "cancel_intent": {
      const reason = call.args?.reason;
      return {
        ...intentReply(gateway),
        ...(typeof reason === "string" && { note: `Агент объясняет: «${visibleLine(reason)}»` }),
      };
    }
    default:
      return operationReply(gateway);
  }
}

function body(result: RunStep): Record<string, unknown> {
  const value = isRecord(result.result) ? result.result.body : null;
  return isRecord(value) ? value : {};
}

function refusal(result: RunStep, { http_status, error_code }: GatewayOutcome): Reply {
  if (error_code === "gateway_unavailable")
    return { gate: "unknown", tone: "unknown", title: "Шлюз не ответил" };
  const { error } = body(result);
  const details = isRecord(error) && isRecord(error.details) ? error.details : {};
  return {
    gate: "deny",
    tone: "deny",
    title: http_status === null ? "До шлюза не дошло" : "Отказ",
    text: error_code
      ? (errorText(error_code, details) ?? `Код ошибки: ${error_code}`)
      : `HTTP ${http_status}`,
  };
}

function decisionReply(
  result: RunStep,
  gateway: GatewayOutcome,
  { effects, settled }: ReplyContext,
): Reply {
  if (!isEffect(gateway.effect)) return intentReply(gateway);
  const waits = gateway.effect === "require_approval";
  const taint = taintText(gateway.rules);
  const own = gateway.rules.filter((rule) => !isTaintRule(rule));
  const harmless = own.length > 0 && own.every((rule) => effects.get(rule) === "allow");
  const reason = mainReason({
    effect: gateway.effect,
    matched_rules: gateway.rules,
    reasons: reasonsOf(result),
  });
  return {
    gate: effectKind(gateway.effect),
    tone: effectTone(gateway.effect),
    title: effectLabel(gateway.effect),
    text:
      waits && taint && harmless
        ? `${taint}. Само действие правила разрешают.`
        : [taint, reason !== taint && reason].filter(Boolean).join(". "),
    code: waits ? gateway.binding_code : null,
    ...(gateway.intent_id && {
      intent: {
        id: gateway.intent_id,
        label: waits && !settled.has(gateway.intent_id) ? "Решить заявку" : "Открыть заявку",
      },
    }),
  };
}

function reasonsOf(result: RunStep): string[] {
  const { intent } = body(result);
  const decision = isRecord(intent) ? intent.decision : null;
  const reasons = isRecord(decision) ? decision.reasons : null;
  return Array.isArray(reasons) ? reasons.filter((r) => typeof r === "string") : [];
}

function intentReply({ intent_status }: GatewayOutcome): Reply {
  if (!isIntentStatus(intent_status))
    return { gate: "unknown", tone: "unknown", title: intent_status ?? "Статус неизвестен" };
  return {
    gate: intentStatusKind(intent_status),
    tone: intentStatusTone(intent_status),
    title: intentStatusLabel(intent_status),
  };
}

function operationReply({ operation_status }: GatewayOutcome): Reply {
  if (!isOperationStatus(operation_status))
    return { gate: "allow", tone: "allow", title: "Готово" };
  return {
    gate: operationStatusKind(operation_status),
    tone: operationStatusTone(operation_status),
    title: operationStatusLabel(operation_status),
  };
}
