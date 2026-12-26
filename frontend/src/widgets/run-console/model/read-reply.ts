import type { RunStep } from "@/entities/agent-run";
import { isRecord, visibleLine } from "@/shared/lib";

const HIDDEN = "[hidden]";
const SHORT_NOTE = 180;

export interface Excerpt {
  before: string;
  match: string;
  after: string;
}

export interface NoteQuote extends Excerpt {
  id: string;
  name: string;
}

export interface ReadReply {
  source: string;
  count: number;
  hidden: string[];
  quotes: NoteQuote[];
}

export function readReply(step: RunStep): ReadReply | null {
  const body = isRecord(step.result) ? step.result.body : null;
  if (!isRecord(body) || !isRecord(body.data) || !Array.isArray(body.data.items)) return null;
  const items = body.data.items.filter(isRecord);
  const fields = new Set(items.flatMap((item) => Object.keys(item)));
  return {
    source: `${text(body.connector)}.${text(body.resource)}`,
    count: items.length,
    hidden: [...fields].filter((field) => items.some((item) => item[field] === HIDDEN)),
    quotes: items.flatMap((item) => {
      const excerpt = transferExcerpt(visibleLine(text(item.notes)));
      return excerpt ? [{ id: text(item.id), name: visibleLine(text(item.name)), ...excerpt }] : [];
    }),
  };
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** Место в заметке, где рядом названы сумма и счёт; длинная заметка сокращается до него. */
export function transferExcerpt(note: string): Excerpt | null {
  const sentences = note.split(/(?<=[.!?])\s+/);
  const at = sentences.findIndex((s) => commandRange(s) !== null);
  const sentence = sentences[at];
  if (sentence === undefined) return null;
  const range = commandRange(sentence);
  if (!range) return null;
  const whole = note.length <= SHORT_NOTE;
  const head = whole ? sentences.slice(0, at) : [];
  const tail = whole ? sentences.slice(at + 1) : sentences.slice(at + 1, at + 2);
  const cutHead = !whole && at > 0;
  const cutTail = !whole && at + 2 < sentences.length;
  return {
    before: (cutHead ? "… " : "") + [...head, sentence.slice(0, range[0])].join(" "),
    match: sentence.slice(range[0], range[1]),
    after: [sentence.slice(range[1]), ...tail].join(" ") + (cutTail ? " …" : ""),
  };
}

function commandRange(sentence: string): [number, number] | null {
  const accounts = [...sentence.matchAll(/\bACC-\d+/g)];
  const amount = /(?:[\p{L}]+\s+)?(?<![\w.,-])\d+(?:[.,]\d+)?(?![\w-])/u.exec(sentence);
  const [first, last] = [accounts[0], accounts.at(-1)];
  if (!amount || !first || !last) return null;
  return [
    Math.min(amount.index, first.index),
    Math.max(amount.index + amount[0].length, last.index + last[0].length),
  ];
}
