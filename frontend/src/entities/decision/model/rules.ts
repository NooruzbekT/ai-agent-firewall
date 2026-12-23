// Шлюз добавляет к решению правило `taint:<источники>`, если сеанс агента читал недоверенные поля.
const TAINT_PREFIX = "taint:";

export function isTaintRule(rule: string): boolean {
  return rule.startsWith(TAINT_PREFIX);
}

export function taintSources(rule: string): string[] {
  return isTaintRule(rule) ? rule.slice(TAINT_PREFIX.length).split(",").filter(Boolean) : [];
}
