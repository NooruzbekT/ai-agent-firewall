import { formatMoney, isRecord, visibleLine } from "@/shared/lib";
import { fieldValue, stateLabel } from "./fields";
import type { DiffItem } from "./types";

type Names = ReadonlyMap<string, string>;

export interface ChangeRow {
  path: string;
  label: string;
  before: string;
  after: string;
  /** «+300,00»; null — не число. */
  delta: string | null;
}

export interface RollbackRow {
  path: string;
  label: string;
  before: string;
  /** null — система не прислала это поле. */
  after: string | null;
  restored: string | null;
}

interface RolledBack {
  result: Record<string, unknown> | null;
  compensation: { after: Record<string, unknown> };
}

const DECIMAL = /^(-?)(\d+)(?:\.(\d{1,2}))?$/;

function splitPath(path: string): [id: string | null, field: string] {
  const at = path.lastIndexOf(".");
  return at > 0 ? [path.slice(0, at), path.slice(at + 1)] : [null, path];
}

function rowLabel(path: string, names: Names): string {
  const [id, field] = splitPath(path);
  if (id === null) return stateLabel(field);
  return `${visibleLine(names.get(id) ?? id)}, ${stateLabel(field)}`;
}

function cents(value: unknown): bigint | null {
  const match = typeof value === "string" ? DECIMAL.exec(value) : null;
  if (!match) return null;
  const whole = BigInt(`${match[2]}${(match[3] ?? "").padEnd(2, "0")}`);
  return match[1] ? -whole : whole;
}

/** Копейки целыми числами: разница крупных сумм через Number() потеряла бы разряды. */
function deltaText(before: unknown, after: unknown): string | null {
  const [from, to] = [cents(before), cents(after)];
  if (from === null || to === null) return null;
  const diff = to - from;
  const digits = (diff < 0n ? -diff : diff).toString().padStart(3, "0");
  const sign = diff < 0n ? "−" : diff > 0n ? "+" : "";
  return `${sign}${formatMoney(`${digits.slice(0, -2)}.${digits.slice(-2)}`)}`;
}

export function changeRows(
  diff: readonly DiffItem[],
  names: Names,
  skip: ReadonlySet<string> = new Set(),
): ChangeRow[] {
  return diff
    .filter((item) => !skip.has(item.path))
    .map((item) => {
      const [, field] = splitPath(item.path);
      return {
        path: item.path,
        label: rowLabel(item.path, names),
        before: fieldValue(field, item.before),
        after: fieldValue(field, item.after),
        delta: deltaText(item.before, item.after),
      };
    });
}

function stateAt(state: Record<string, unknown>, path: string): unknown {
  const [id, field] = splitPath(path);
  const record = id === null ? state : Object.hasOwn(state, id) ? state[id] : undefined;
  return isRecord(record) && Object.hasOwn(record, field) ? record[field] : undefined;
}

/** Записи из ответа на исполнение по ID: `accounts: {id: …}` либо одна `account`, `customer`. */
function resultState(result: Record<string, unknown> | null): Record<string, unknown> {
  if (!result) return {};
  if (isRecord(result.accounts)) return result.accounts;
  const record = result.account ?? result.customer;
  return isRecord(record) && typeof record.id === "string" ? { [record.id]: record } : {};
}

/**
 * Снимок перед откатом состоянием после операции не считается: откат мог пройти с прошлой
 * попытки, ответ которой потерялся.
 */
export function rollbackRows(
  diff: readonly DiffItem[],
  { result, compensation }: RolledBack,
  names: Names,
): RollbackRow[] {
  const executed = resultState(result);
  return diff.map(({ path, before }) => {
    const [, field] = splitPath(path);
    const valueIn = (state: Record<string, unknown>) => {
      const value = stateAt(state, path);
      return value === undefined ? null : fieldValue(field, value);
    };
    return {
      path,
      label: rowLabel(path, names),
      before: fieldValue(field, before),
      after: valueIn(executed),
      restored: valueIn(compensation.after),
    };
  });
}

export interface RecalculatedRow {
  path: string;
  label: string;
  shown: string;
  now: string;
}

/** Различия между расчётом, который видел оператор, и новым. */
export function recalculatedRows(
  shown: readonly DiffItem[],
  now: readonly DiffItem[],
  names: Names,
): RecalculatedRow[] {
  const paths = [...new Set([...shown, ...now].map((item) => item.path))];
  const row = (path: string, side: "before" | "after") => {
    const value = (items: readonly DiffItem[]) => {
      const item = items.find((i) => i.path === path);
      return item ? fieldValue(splitPath(path)[1], item[side]) : "нет";
    };
    const suffix = side === "before" ? ", до операции" : "";
    return {
      path: `${path}:${side}`,
      label: `${rowLabel(path, names)}${suffix}`,
      shown: value(shown),
      now: value(now),
    };
  };
  const changed = (side: "before" | "after") =>
    paths.map((path) => row(path, side)).filter((item) => item.shown !== item.now);
  const after = changed("after");
  return after.length > 0 ? after : changed("before");
}
