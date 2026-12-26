import { isTainted, reasonTexts } from "@/entities/decision/@x/intent";
import { lookup, visibleLine } from "@/shared/lib";
import { KeyValue } from "@/shared/ui";
import type { ActionDescription } from "../model/action";
import { isHighRisk, riskText } from "../model/risk";
import type { Intent } from "../model/types";
import styles from "./IntentFacts.module.css";
import { paramItems } from "./param-items";

interface Props {
  intent: Intent;
  action: ActionDescription;
}

const WHY: Record<string, string> = {
  allow: "Почему разрешено",
  require_approval: "Почему решает человек",
  deny: "Почему запрещено",
};

export function AgentWords({ text }: { text: string }) {
  return (
    <>
      «{visibleLine(text)}» <span className={styles.note}>со слов агента, не проверено</span>
    </>
  );
}

export function IntentFacts({ intent, action }: Props) {
  const { decision, risk } = intent;
  const reasons = reasonTexts(decision, { connector: intent.action });
  return (
    <KeyValue
      items={[
        {
          label: lookup(WHY, decision.effect) ?? "Причина",
          value: reasons.map((reason, i) => (
            <strong key={i} className={styles.reason}>
              {reason}
            </strong>
          )),
          hidden: reasons.length === 0,
        },
        {
          label: "Агент объясняет",
          value: <AgentWords text={intent.reason ?? ""} />,
          hidden: !intent.reason,
        },
        ...paramItems(intent.params, action.covered),
        {
          // Оценка не учитывает, откуда просьба: «низкий» под предупреждением успокаивал бы зря.
          label: isTainted(decision.matched_rules) ? "Риск суммы и получателя" : "Риск",
          value: (
            <span className={isHighRisk(risk.level) ? styles.high : undefined}>
              {riskText(risk)}
            </span>
          ),
        },
      ]}
    />
  );
}
