import type { Intent } from "@/entities/intent";

const INTENT_PREFIX = "int_";
// Код заявки — 4 знака, хвост ID — от 5; «…» перед хвостом ставит сам дашборд.
const PART = /^(…?)([0-9A-Z]{4,26})$/i;

export type Search =
  | { kind: "intent"; id: string }
  | { kind: "agent"; name: string }
  /** `maybeAgent` — столь же похоже на имя агента. */
  | { kind: "part"; needle: string; maybeAgent: boolean };

export function parseSearch(value: string): Search {
  if (value.startsWith(INTENT_PREFIX)) return { kind: "intent", id: value };
  const [, mark, needle] = PART.exec(value) ?? [];
  if (!needle) return { kind: "agent", name: value };
  return {
    kind: "part",
    needle: needle.toUpperCase(),
    maybeAgent: !mark && /^[a-z]+$/.test(needle),
  };
}

export function matchesIntent(
  { id, binding_code }: Pick<Intent, "id" | "binding_code">,
  needle: string,
): boolean {
  return binding_code === needle || (needle.length > 4 && id.endsWith(needle));
}
