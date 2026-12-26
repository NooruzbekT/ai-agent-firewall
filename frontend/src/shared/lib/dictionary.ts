/** `in` и прямой индекс находят `constructor` и `__proto__`, а ключ приходит извне. */
export function isKeyOf<T extends object>(record: T, value: unknown): value is keyof T & string {
  return typeof value === "string" && Object.hasOwn(record, value);
}

export function lookup<V>(record: Readonly<Record<string, V>>, key: unknown): V | undefined {
  return isKeyOf(record, key) ? record[key] : undefined;
}

export function plural(count: number, one: string, few: string, many: string): string {
  const tail = Math.abs(count) % 10;
  const teens = Math.abs(count) % 100;
  if (teens >= 11 && teens <= 14) return many;
  if (tail === 1) return one;
  return tail >= 2 && tail <= 4 ? few : many;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
