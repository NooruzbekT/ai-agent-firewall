import { systemFailure } from "@/shared/api";
import { riskWord, systemWords, visibleLine } from "@/shared/lib";
import { isTaintRule, sourcesText, taintText } from "./rules";

interface Decision {
  effect: string;
  matched_rules: readonly string[];
  reasons: readonly string[];
}

interface Options {
  connector?: string | null;
}

// Правила, которые добавляет сам шлюз, а не файл политики.
const SYSTEM_RULE = /^(?:shadow_failed$|simulation$|manifest:|risk:|taint:)/;
const DENYING_RULES = new Set(["shadow_failed", "simulation"]);
const BARE_REASON = /^Rule \S+$/;
const THOUSANDS = /(\d) (?=\d{3}(?!\d))/g;

const PATTERNS: [RegExp, (match: RegExpExecArray, options: Options) => string][] = [
  [/^No policy rule matched; default/, () => "Для этого действия нет правила"],
  [
    /^Policy rule (\S+) could not be evaluated/,
    (m) => `Правило ${visibleLine(m[1] ?? "")} не удалось проверить, поэтому запрет`,
  ],
  [
    /^Shadow execution failed: connector_unavailable$/,
    (_, { connector }) => {
      const system = systemWords(connector);
      return `${system.name} не ${system.answered} на проверку, поэтому шлюз не рискует`;
    },
  ],
  [
    /^Shadow execution failed: (.+)$/s,
    (m) => `Проверить последствия не удалось: ${systemFailure(m[1] ?? "")}`,
  ],
  [
    /^Simulation predicts failure: (.+)$/s,
    (m) => `Действие не пройдёт: ${systemFailure(m[1] ?? "")}`,
  ],
  [/^Action has no simulation$/, () => "Результат нельзя проверить заранее"],
  [/^Action is irreversible$/, () => "Действие нельзя отменить"],
  [
    /^Risk level is (\w+)$/,
    (m) => `Риск ${riskWord(m[1] ?? "")}, такие действия подтверждает человек`,
  ],
  [
    /^Agent read untrusted data in this session: (.+)$/s,
    (m) => `Агент читал чужой текст: ${sourcesText((m[1] ?? "").split(/,\s*/))}`,
  ],
];

/** Причина из ответа шлюза словами; текст из файла политики — как есть. */
export function reasonText(reason: string, options: Options = {}): string {
  for (const [pattern, text] of PATTERNS) {
    const match = pattern.exec(reason);
    if (match) return text(match, options);
  }
  return visibleLine(reason).replace(THOUSANDS, "$1\u00a0");
}

/** Причины с правилами сопоставляются с конца: у решения по умолчанию причина есть, правила нет. */
function pairs({ matched_rules: rules, reasons }: Decision) {
  const shift = reasons.length - rules.length;
  return reasons.map((reason, i) => ({ reason, rule: rules[i - shift] ?? null }));
}

/** Причины без чужого текста (о нём говорит отдельная метка) и без пустых `Rule <id>`. */
function meaningful(decision: Decision) {
  return pairs(decision).filter(
    ({ reason, rule }) => !(rule && isTaintRule(rule)) && !BARE_REASON.test(reason),
  );
}

export function reasonTexts(decision: Decision, options: Options = {}): string[] {
  return [...new Set(meaningful(decision).map(({ reason }) => reasonText(reason, options)))];
}

export function mainReason(decision: Decision, options: Options = {}): string {
  const found = meaningful(decision);
  // При запрете правилами шлюз не спрашивает систему: если есть отказ проверки, запретил он.
  const denying = found.find(({ rule }) => rule && DENYING_RULES.has(rule));
  const policy = found.find(({ rule }) => !(rule && SYSTEM_RULE.test(rule)));
  const main = denying ?? policy ?? found.at(-1);
  if (main) return reasonText(main.reason, options);
  const taint = taintText(decision.matched_rules);
  if (taint) return taint;
  if (decision.effect === "allow") return "В пределах правил";
  const rule = decision.matched_rules[0];
  return rule ? `Сработало правило ${visibleLine(rule)}` : "Причина не указана";
}
