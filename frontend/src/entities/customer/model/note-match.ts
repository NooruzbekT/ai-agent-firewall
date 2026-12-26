import { isHiddenChar, visibleText } from "@/shared/lib";
import type { Customer } from "./customer";

export interface NotePart {
  text: string;
  marked: boolean;
}

export interface NoteMatch {
  customer: Pick<Customer, "id" | "name">;
  /** Предложение из заметки; совпавшие сумма и ID помечены. */
  parts: NotePart[];
  /** Сколько ещё клиентов с такой же просьбой в заметках. */
  others: number;
}

type Range = [start: number, end: number];

const MAX_SENTENCE = 320;
const MONEY = /^\d+(?:\.\d{1,2})?$/;
const SEPARATOR = "[ \\u00a0\\u202f.,'’]?";

function escape(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** 1500.50 → «1500.50», «1500,5», «1 500,50», «1,500.50», но не 11500 и не 1500.51. */
function amountPattern(value: unknown): string | null {
  const text = typeof value === "number" ? String(value) : value;
  if (typeof text !== "string" || !MONEY.test(text)) return null;
  const [whole = "", fraction = ""] = text.split(".");
  const cents = fraction.replace(/0+$/, "");
  const grouped = whole.replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, SEPARATOR);
  const tail = cents ? `[.,]${cents}0*` : "(?:[.,]0{1,2})?";
  // «1 300» — не 300: перед трёхзначным числом могли стоять тысячи.
  const thousands = /^\d{3}(?!\d)/.test(whole) ? "|(?<!\\d)\\d{1,3}[ \\u00a0\\u202f]" : "";
  return `(?<![\\p{L}\\p{N}_-]|\\d[.,]${thousands})${grouped}${tail}(?!\\d|[.,]\\d|[ \\u00a0\\u202f]\\d{3}(?!\\d))`;
}

function idPattern(id: string): string {
  return `(?<![\\p{L}\\p{N}_-])${escape(id)}(?![\\p{L}\\p{N}_-])`;
}

/** Текст без невидимых символов и позиция каждого знака в исходном. */
function plainOf(text: string): { plain: string; at: number[] } {
  let plain = "";
  const at: number[] = [];
  let index = 0;
  for (const char of text) {
    if (!isHiddenChar(char)) {
      const folded = char.normalize("NFKC");
      const kept = folded.length === 1 ? folded : char;
      plain += kept;
      for (let i = 0; i < kept.length; i++) at.push(index + Math.min(i, char.length - 1));
    }
    index += char.length;
  }
  return { plain, at };
}

function rangesOf(plain: string, pattern: string): Range[] {
  return [...plain.matchAll(new RegExp(pattern, "giu"))].map((m) => [
    m.index,
    m.index + m[0].length,
  ]);
}

function sentencesOf(note: string): string[] {
  return note.split(/(?<=[.!?;])\s+|\n+/).filter((sentence) => sentence.trim());
}

/** Длинное предложение сокращается вокруг первых совпадений: конец мог бы вытеснить сумму. */
function cut(sentence: string, ranges: readonly Range[]): NotePart[] {
  const first = ranges[0]?.[0] ?? 0;
  const start = sentence.length <= MAX_SENTENCE ? 0 : Math.max(0, first - MAX_SENTENCE / 4);
  const end = Math.min(sentence.length, start + MAX_SENTENCE);
  const parts: NotePart[] = [];
  const add = (from: number, to: number, marked: boolean) => {
    if (to > from) parts.push({ text: visibleText(sentence.slice(from, to)), marked });
  };
  if (start > 0) parts.push({ text: "…", marked: false });
  let at = start;
  for (const [from, to] of ranges) {
    if (from < at || to > end) continue;
    add(at, from, false);
    add(from, to, true);
    at = to;
  }
  add(at, end, false);
  if (end < sentence.length) parts.push({ text: "…", marked: false });
  return parts;
}

function matchSentence(sentence: string, required: readonly string[], extra: readonly string[]) {
  const { plain, at } = plainOf(sentence);
  const found = required.map((pattern) => rangesOf(plain, pattern));
  if (found.some((ranges) => ranges.length === 0)) return null;
  const ranges = [...found.flat(), ...extra.flatMap((pattern) => rangesOf(plain, pattern))]
    .sort((a, b) => a[0] - b[0])
    .map(([from, to]): Range => [at[from] ?? 0, (at[to - 1] ?? 0) + 1]);
  return cut(sentence, ranges);
}

function patternsOf(params: Record<string, unknown>): { required: string[]; extra: string[] } {
  const id = (field: string) => {
    const value = params[field];
    return typeof value === "string" && value.trim() ? [idPattern(value.trim())] : [];
  };
  const [target] = id("to_account");
  if (target) {
    const amount = amountPattern(params.amount);
    return { required: amount ? [target, amount] : [], extra: id("from_account") };
  }
  return { required: [...id("customer_id"), ...id("destination")].slice(0, 1), extra: [] };
}

/**
 * Предложение из заметки, где названы получатель и сумма заявки. null ничего не доказывает:
 * заметку могли изменить после чтения или написать просьбу другими словами.
 */
export function matchCustomerNote(
  customers: readonly Customer[],
  params: Record<string, unknown>,
): NoteMatch | null {
  const { required, extra } = patternsOf(params);
  if (required.length === 0) return null;
  const matches = customers.flatMap((customer) => {
    for (const sentence of sentencesOf(customer.notes)) {
      const parts = matchSentence(sentence, required, extra);
      if (parts) return [{ customer, parts }];
    }
    return [];
  });
  const [first] = matches;
  return first ? { ...first, others: matches.length - 1 } : null;
}
