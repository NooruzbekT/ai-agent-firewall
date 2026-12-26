import { visibleLine, visibleText } from "./text";

const money = new Intl.NumberFormat("ru-RU", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const dateTime = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit",
  month: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});
const time = new Intl.DateTimeFormat("ru-RU", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});
const hourMinute = new Intl.DateTimeFormat("ru-RU", { hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long" });
const integer = new Intl.NumberFormat("ru-RU");

const DECIMAL = /^-?\d+(\.\d{1,2})?$/;

function isDecimal(value: unknown): value is `${number}` {
  return typeof value === "string" && DECIMAL.test(value);
}

/** Строку форматирует сам Intl, без Number(): суммы длиннее 15 цифр не округляются. */
export function formatMoney(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) return money.format(value);
  if (isDecimal(value)) return money.format(value);
  return typeof value === "string" && value ? visibleLine(value) : "—";
}

/** Порог из правила: целое — без копеек. */
export function formatAmount(value: unknown): string {
  const n = typeof value === "number" ? value : isDecimal(value) ? Number(value) : NaN;
  return Number.isSafeInteger(n) ? integer.format(n) : formatMoney(value);
}

export function formatInt(value: number): string {
  return integer.format(value);
}

type Moment = string | number | null | undefined;

function formatDate(at: Moment, format: Intl.DateTimeFormat): string {
  if (!at) return "—";
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? visibleLine(String(at)) : format.format(d);
}

export function formatDateTime(at: Moment): string {
  return formatDate(at, dateTime);
}

export function formatTime(at: Moment): string {
  return formatDate(at, time);
}

/** Сегодняшнее — без даты. */
export function formatMoment(at: string): string {
  const today = new Date(at).toDateString() === new Date().toDateString();
  return today ? formatTime(at) : formatDateTime(at);
}

export function formatHourMinute(at: Moment): string {
  return formatDate(at, hourMinute);
}

/** «25 декабря». */
export function formatDay(at: Moment): string {
  return formatDate(at, day);
}

export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s} с`;
  const m = Math.floor(s / 60);
  return `${m} мин ${String(s % 60).padStart(2, "0")} с`;
}

export function formatSeconds(seconds: number): string {
  return formatDuration(seconds * 1000);
}

/** Хвост идентификатора: у ULID начало — время, и у соседних записей оно совпадает. */
export function shortId(id: string, size = 6): string {
  return id.length > size ? `…${id.slice(-size)}` : id;
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return visibleText(value);
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return visibleText(JSON.stringify(value));
}
