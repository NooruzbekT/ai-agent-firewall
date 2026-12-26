import { chaosLabel } from "@/entities/connector/@x/audit-event";
import { effectLabel, isEffect, mainReason } from "@/entities/decision/@x/audit-event";
import {
  intentStatusLabel,
  isIntentStatus,
  isStateField,
  partyText,
  stateLabel,
} from "@/entities/intent/@x/audit-event";
import { errorText, systemErrorText, systemFailure } from "@/shared/api";
import { isRecord, lookup, systemWords, visibleLine } from "@/shared/lib";
import type { Tone } from "@/shared/ui";
import { auditEventLabel, auditEventTone } from "./events";
import type { AuditEvent } from "./types";

type Data = Record<string, unknown>;
type Names = ReadonlyMap<string, string>;
type Detail = (data: Data, names: Names) => string | null;

const ENDPOINTS: Record<string, string> = {
  preview: "просит проверить действие",
  read: "читает данные",
  execute: "просит исполнить",
  rollback: "просит откатить",
  cancel: "отзывает заявку",
  actions: "спрашивает список действий",
  tools: "спрашивает список действий",
  get_intent: "спрашивает о заявке",
};
const OUTCOME_PATHS = new Set(["would_succeed", "error"]);
const QUIET_OUTCOMES = new Set(["ok", "accepted"]);

const AUTH_REASONS: Record<string, string> = {
  invalid_api_key: "неверный ключ",
  invalid_admin_key: "неверный ключ",
  missing_api_key: "запрос без ключа",
  missing_admin_key: "запрос без ключа",
  not_admin: "нажал не администратор",
};
const REVOKE_REASONS: Record<string, string> = {
  params_mismatch: "после подмены параметров",
  policy_changed: "правила изменились",
  revoked_by_admin: "оператором",
  cancelled_by_agent: "агент отозвал заявку",
};
const UNKNOWN_REASONS: Record<string, string> = {
  stuck_executing: "ответа не было слишком долго",
  reconcile_inconclusive: "перепроверка не дала ответа",
  reconcile_stopped: "оператор остановил повторы",
  reconcile_window_closed: "система так и не подтвердила исход",
};
const BYPASS_REASONS: Record<string, string> = {
  missing_api_key: "запрос без ключа",
  invalid_api_key: "неверный ключ",
  missing_signature: "нет подписи шлюза",
  invalid_signature: "неверная подпись",
  stale_signature: "подпись устарела",
  replayed_nonce: "повтор старого запроса",
};
const REPLAY_STOPPED = "повтор операции остановлен";
const STAGES: Record<string, string> = {
  simulate: "при проверке",
  approve: "при одобрении",
  execute: "при исполнении",
  rollback: "при откате",
};
const MISMATCHES: Record<string, string> = {
  params_changed: "изменены параметры",
  status_changed: "изменён статус",
  decision_changed: "изменено решение",
  operation_changed: "изменена операция",
  unrecorded: "заявки нет в журнале",
  missing: "заявка из журнала пропала",
  unreadable: "запись не читается",
};

function text(data: Data, field: string): string | null {
  const value = data[field];
  return typeof value === "string" && value ? value : null;
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
}

function lower(value: string): string {
  return value.charAt(0).toLowerCase() + value.slice(1);
}

function from(words: Record<string, string>, code: string | null): string | null {
  return code === null ? null : (lookup(words, code) ?? visibleLine(code));
}

function failure(data: Data): string | null {
  const code = text(data, "error");
  return code === null ? null : systemFailure(code);
}

function refusal(code: string, data: Data): string {
  return lower(errorText(code, data) ?? visibleLine(code));
}

function reason(data: Data): string | null {
  const code = text(data, "reason");
  if (code) return refusal(code, data);
  const reasons = strings(data.reasons);
  if (reasons.length === 0) return null;
  const effect = text(data, "effect") ?? "";
  return mainReason({ effect, matched_rules: strings(data.matched_rules), reasons });
}

function request(data: Data): string | null {
  const endpoint = text(data, "endpoint");
  const outcome = text(data, "outcome");
  const parts = [from(ENDPOINTS, endpoint)];
  if (endpoint === "preview" && outcome === "approved") {
    // Разрешили правила: статус `approved` приписал бы решение человеку.
    parts.push(lower(effectLabel("allow")));
  } else if (outcome && !QUIET_OUTCOMES.has(outcome)) {
    parts.push(
      isIntentStatus(outcome) ? lower(intentStatusLabel(outcome)) : refusal(outcome, data),
    );
  }
  return parts.filter(Boolean).join(": ") || null;
}

function evaluated(data: Data): string | null {
  const decision = data.decision;
  const effect =
    typeof decision === "object" && decision !== null && "effect" in decision
      ? decision.effect
      : data.effect;
  const sha = text(data, "policy_sha256");
  return (
    [isEffect(effect) && lower(effectLabel(effect)), sha && `правила ${sha.slice(0, 8)}`]
      .filter(Boolean)
      .join(", ") || null
  );
}

function shadow(data: Data): string | null {
  if (data.would_succeed === true) return "действие пройдёт";
  if (data.would_succeed !== false) return null;
  const error = failure(data);
  return error ? `не пройдёт: ${error}` : "не пройдёт";
}

/** Пути расчёта `before.ACC-1002.balance` и `after.records`: сторона читателю не нужна. */
function recalculated(data: Data, names: Names): string | null {
  const outcome = new Set<string>();
  const records = new Map<string, Set<string>>();
  const totals = new Set<string>();
  for (const path of strings(data.changed)) {
    const [, first, field] = path.split(".");
    if (!first) outcome.add(OUTCOME_PATHS.has(path) ? "итог проверки" : visibleLine(path));
    else if (isStateField(first)) totals.add(stateLabel(first));
    else {
      const fields = records.get(first) ?? new Set();
      records.set(first, field ? fields.add(stateLabel(field)) : fields);
    }
  }
  const lines = [...records].map(([id, fields]) =>
    [visibleLine(partyText({ id, name: names.get(id) ?? null })), [...fields].join(", ")]
      .filter(Boolean)
      .join(": "),
  );
  return [...outcome, ...lines, [...totals].join(", ")].filter(Boolean).join("; ") || null;
}

function reloaded(data: Data): string {
  if (data.ok === false) return "ошибка в файле, действуют прежние";
  const [now, was] = [text(data, "sha256"), text(data, "previous_sha256")];
  return [
    data.reason === "startup" && "при запуске шлюза",
    now && `отпечаток ${now.slice(0, 8)}`,
    was && was !== now && `был ${was.slice(0, 8)}`,
  ]
    .filter(Boolean)
    .join(", ");
}

function bypass(data: Data): string | null {
  const why = from(BYPASS_REASONS, text(data, "reason"));
  const system = systemWords(text(data, "connector"));
  return `${system.name} ${system.refused} прямой запрос${why ? `: ${why}` : ""}`;
}

function unavailable(data: Data): string {
  const stage = from(STAGES, text(data, "stage"));
  return [systemWords(text(data, "connector")).name, stage].filter(Boolean).join(" ");
}

/** Повтор уже начатой операции: заявку он не закрывает. */
function isReplay(data: Data): boolean {
  return data.reason === "reconcile_replay";
}

function chaos(data: Data): string {
  const system = systemWords(text(data, "connector")).name;
  const mode = lower(chaosLabel(text(data, "mode") ?? "none"));
  return data.ok === false
    ? `${system}, ${mode}; не применено: ${failure(data) ?? "ошибка"}`
    : `${system}: ${mode}`;
}

function reset(data: Data): string | null {
  const results = Array.isArray(data.results) ? data.results.filter(isRecord) : [];
  const failed = results.flatMap((result) => {
    const why = failure(result);
    return why ? [`${systemWords(text(result, "connector")).name} (${why})`] : [];
  });
  return failed.length > 0 ? `не сброшено: ${failed.join(", ")}` : null;
}

const DETAILS: Record<string, Detail> = {
  agent_request: request,
  auth_failed: (data) =>
    data.reason === "rate_limited"
      ? `слишком много запросов${typeof data.refused === "number" ? `: ${data.refused}` : ""}`
      : from(AUTH_REASONS, text(data, "reason")),
  policy_evaluated: evaluated,
  shadow_executed: shadow,
  shadow_failed: failure,
  intent_denied: reason,
  approval_requested: reason,
  preview_changed: recalculated,
  token_rejected: reason,
  token_revoked: (data) => from(REVOKE_REASONS, text(data, "reason")),
  operation_executed: (data) =>
    data.reason === "late_success" ? systemErrorText("late_success") : null,
  operation_failed: failure,
  operation_unknown: (data) => from(UNKNOWN_REASONS, text(data, "reason")) ?? failure(data),
  rollback_failed: failure,
  bypass_attempt_blocked: bypass,
  connector_unavailable: unavailable,
  policy_reloaded: reloaded,
  chaos_changed: chaos,
  demo_reset: reset,
  policy_changed: (data) => (isReplay(data) ? REPLAY_STOPPED : "заявка закрыта"),
  params_mismatch: (data) =>
    [
      data.stored === true ? "параметры изменены в базе" : "агент подменил параметры",
      isReplay(data) && REPLAY_STOPPED,
    ]
      .filter(Boolean)
      .join(", "),
};

/** Пояснение собирается из полей записи и известных имён: за заявками журнал не ходит. */
export function auditEventText(
  event: Pick<AuditEvent, "event" | "data">,
  names: Names,
): {
  title: string;
  tone: Tone | null;
  detail: string | null;
} {
  return {
    title: auditEventLabel(event.event),
    tone: auditEventTone(event.event),
    detail: lookup(DETAILS, event.event)?.(event.data, names) || null,
  };
}

const ACTORS: Record<string, string> = {
  gateway: "шлюз",
  "web:admin": "оператор",
  "web:operator": "оператор",
  unknown: "неизвестный",
};

export function actorText(actor: string): string {
  const known = lookup(ACTORS, actor);
  if (known) return known;
  if (actor.startsWith("telegram:")) return "Telegram";
  return visibleLine(actor.replace(/^(agent|web):/, ""));
}

export function mismatchText(reason: string): string {
  return lookup(MISMATCHES, reason) ?? visibleLine(reason);
}
