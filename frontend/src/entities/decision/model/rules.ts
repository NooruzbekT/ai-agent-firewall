import { lookup, systemWords, visibleLine } from "@/shared/lib";

// Шлюз добавляет к решению правило `taint:<источники>`, если сеанс агента читал недоверенные поля.
const TAINT_PREFIX = "taint:";

const SOURCES: Record<string, string> = {
  "crm.customers.name": "имена клиентов в CRM",
  "crm.customers.notes": "заметки о клиентах в CRM",
  unknown: "данные, источник которых неизвестен",
};

export function isTaintRule(rule: string): boolean {
  return rule.startsWith(TAINT_PREFIX);
}

export function taintSources(rule: string): string[] {
  return isTaintRule(rule) ? rule.slice(TAINT_PREFIX.length).split(",").filter(Boolean) : [];
}

export function isTainted(rules: readonly string[]): boolean {
  return rules.some(isTaintRule);
}

export function sourcesText(sources: readonly string[]): string {
  const unique = [...new Set(sources)];
  if (unique.includes("crm.customers.name") && unique.includes("crm.customers.notes")) {
    const rest = unique.filter((s) => !s.startsWith("crm.customers."));
    return ["имена и заметки клиентов в CRM", ...rest.map(sourceText)].join(", ");
  }
  return unique.map(sourceText).join(", ") || "данные, источник которых неизвестен";
}

function sourceText(source: string): string {
  return lookup(SOURCES, source) ?? visibleLine(source);
}

/** «имена и заметки клиентов в CRM». */
export function taintSourcesText(rules: readonly string[]): string {
  return sourcesText(rules.flatMap(taintSources));
}

/** «Агент читал чужой текст в CRM»; null — метки нет. */
export function taintText(rules: readonly string[]): string | null {
  if (!isTainted(rules)) return null;
  const systems = new Set(
    rules
      .flatMap(taintSources)
      .filter((source) => source.includes("."))
      .map((source) => systemWords(source).name),
  );
  return systems.size > 0
    ? `Агент читал чужой текст в ${[...systems].join(" и ")}`
    : "Агент читал чужой текст";
}
