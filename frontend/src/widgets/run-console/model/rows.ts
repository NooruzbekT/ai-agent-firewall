import { groupSteps, type Run, type RunStep } from "@/entities/agent-run";
import { isRecord } from "@/shared/lib";

export interface CallRow {
  kind: "call";
  key: number;
  call: RunStep;
  result: RunStep | null;
  checks: RunStep[];
}

export type Row = CallRow | { kind: "note"; key: number; step: RunStep };

/** Проверка крепится к вызову перед ней; итог проверок и ответ агента показаны отдельно. */
export function runRows(run: Run, answer: RunStep | null): Row[] {
  const total = run.checks && `Проверок пройдено: ${run.checks.passed} из ${run.checks.total}`;
  const rows: Row[] = [];
  let last: CallRow | null = null;
  for (const item of groupSteps(run.steps)) {
    if (item.kind === "call") {
      last = { ...item, checks: [] };
      rows.push(last);
    } else if (item.kind === "check" && last) {
      last.checks.push(item.step);
    } else if (item.step !== answer && item.step.text !== total) {
      rows.push({ kind: "note", key: item.key, step: item.step });
    }
  }
  return rows;
}

export interface KnownIntent {
  id: string;
  code: string | null;
  denied: boolean;
  action: string;
  params: Record<string, unknown>;
}

/** Заявки запуска по ответам на `preview_operation`: на них ссылаются остальные вызовы. */
export function knownIntents(rows: readonly Row[]): ReadonlyMap<string, KnownIntent> {
  const known = new Map<string, KnownIntent>();
  for (const row of rows) {
    if (row.kind !== "call" || row.call.tool !== "preview_operation") continue;
    const gateway = row.result?.gateway;
    const { action, params } = row.call.args ?? {};
    if (!gateway?.intent_id || typeof action !== "string") continue;
    known.set(gateway.intent_id, {
      id: gateway.intent_id,
      code: gateway.binding_code,
      denied: gateway.effect === "deny",
      action,
      params: isRecord(params) ? params : {},
    });
  }
  return known;
}

/**
 * Заявки, которые больше не ждут решения. Отзыв в конце запуска шагом не записан, поэтому после
 * него верен только список ждущих у шлюза.
 */
export function settledIntents(
  { status }: Pick<Run, "status">,
  rows: readonly Row[],
  waiting: readonly string[],
): ReadonlySet<string> {
  const settled = new Set<string>();
  for (const row of rows) {
    const gateway = row.kind === "call" ? row.result?.gateway : null;
    if (!gateway?.intent_id) continue;
    const gone = status !== "running" && !waiting.includes(gateway.intent_id);
    if (gone || gateway.intent_status !== "pending_approval") settled.add(gateway.intent_id);
  }
  return settled;
}

/** Суммы сравниваются как числа: агент шлёт `100`, шлюз хранит `100.00`. */
export function sameParams(a: Record<string, unknown>, b: Record<string, unknown>): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  return [...keys].every((key) => {
    const [x, y] = [a[key], b[key]];
    if (JSON.stringify(x) === JSON.stringify(y)) return true;
    return isScalar(x) && isScalar(y) && Number(x) === Number(y);
  });
}

function isScalar(value: unknown): value is string | number {
  return typeof value === "number" || (typeof value === "string" && value.trim() !== "");
}
