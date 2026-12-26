import { isTainted, taintSources } from "@/entities/decision";
import { isHighRisk, type ActionDescription, type Intent } from "@/entities/intent";

/** Отметка перед одобрением; условие то же, что у второго нажатия в Telegram. null — не нужна. */
export function confirmationText(intent: Intent, action: ActionDescription): string | null {
  const rules = intent.decision.matched_rules;
  if (isTainted(rules)) {
    const fromCrm = rules.flatMap(taintSources).every((source) => source.startsWith("crm."));
    return `Я проверил: об ${action.about} просил сотрудник, а не ${fromCrm ? "текст из CRM" : "чужой текст"}`;
  }
  if (intent.preview.reversibility === "irreversible") {
    return `Понимаю, что отменить ${action.bare} будет нельзя`;
  }
  if (!isHighRisk(intent.risk.level)) return null;
  return action.amount && action.parties.length === 2
    ? "Я проверил сумму и получателя"
    : "Я проверил, что именно изменится";
}
