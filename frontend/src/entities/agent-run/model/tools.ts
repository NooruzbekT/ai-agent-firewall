import { lookup, systemWords, visibleLine } from "@/shared/lib";

const TITLES: Record<string, string> = {
  list_actions: "Узнать доступные действия",
  preview_operation: "Проверить действие",
  execute_operation: "Исполнить действие",
  wait_for_approval: "Ждать решения человека",
  wait_for_rollback: "Ждать отката",
  get_intent: "Узнать статус заявки",
  cancel_intent: "Отозвать заявку",
  rollback_operation: "Откатить операцию",
  bypass_probe: "Пойти в банк и CRM в обход шлюза",
};
const READS: Record<string, string> = {
  "crm.customers": "Прочитать клиентов CRM",
  "bank.accounts": "Прочитать счета банка",
};

/** null — инструмент незнаком. */
export function toolTitle(tool: string, args: Record<string, unknown> | null): string | null {
  if (tool !== "read") return lookup(TITLES, tool) ?? null;
  const { connector, resource } = args ?? {};
  if (typeof connector !== "string") return "Прочитать данные";
  if (typeof resource !== "string") return `Прочитать данные: ${systemWords(connector).name}`;
  const source = `${connector}.${resource}`;
  return lookup(READS, source) ?? `Прочитать ${visibleLine(source)}`;
}
