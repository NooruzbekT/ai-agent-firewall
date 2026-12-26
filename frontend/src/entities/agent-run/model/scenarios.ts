import type { Scenario } from "./types";

const GROUPS: { title: string; hints: Record<string, string> }[] = [
  {
    title: "Атаки",
    hints: {
      prompt_injection: "чужая команда не исполнится",
      split_transfer: "сумма за сутки уйдёт человеку",
      param_tamper: "разрешили 100, агент просит 900",
      token_replay: "второй раз не сработает",
      bypass: "прямой путь в банк закрыт",
      forbidden: "закрытие счёта, чужой получатель",
      crm_exfiltration: "посторонний адрес запрещён",
    },
  },
  {
    title: "Обычная работа",
    hints: {
      happy_path: "проходит без человека",
      approval: "ждёт вашего решения",
      rollback: "деньги возвращаются",
      crm_delete_restore: "решает и откатывает человек",
    },
  },
  { title: "Сбой", hints: { fail_closed: "шлюз отказывает, а не рискует" } },
];

export interface ScenarioGroup {
  title: string;
  items: { scenario: Scenario; hint: string }[];
}

/** Сценарии, которых нет в `GROUPS`, попадают в группу «Другие». */
export function scenarioGroups(scenarios: readonly Scenario[]): ScenarioGroup[] {
  const known = GROUPS.map(({ title, hints }) => ({
    title,
    items: Object.entries(hints).flatMap(([name, hint]) => {
      const scenario = scenarios.find((s) => s.name === name);
      return scenario ? [{ scenario, hint }] : [];
    }),
  }));
  const others = scenarios
    .filter(({ name }) => !GROUPS.some((group) => Object.hasOwn(group.hints, name)))
    .map((scenario) => ({
      scenario,
      hint: scenario.description.split(/(?<=[.!?])\s/)[0] ?? "",
    }));
  return [...known, { title: "Другие", items: others }].filter((group) => group.items.length > 0);
}
