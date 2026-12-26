import { useQuery } from "@tanstack/react-query";
import type { NoteMatch } from "@/entities/customer";
import { isTaintRule, taintSourcesText } from "@/entities/decision";
import type { ActionDescription, Intent } from "@/entities/intent";
import { policyQueries } from "@/entities/policy";
import { plural, visibleLine } from "@/shared/lib";
import { Notice, UntrustedQuote } from "@/shared/ui";
import { useNoteMatch } from "../model/useNoteMatch";
import styles from "./TaintWarning.module.css";

interface Props {
  intent: Intent;
  action: ActionDescription;
}

function customerText({ customer, others }: NoteMatch): string {
  const more =
    others > 0 ? ` и ещё у ${others} ${plural(others, "клиента", "клиентов", "клиентов")}` : "";
  return `${visibleLine(customer.name)}, ${visibleLine(customer.id)}${more}`;
}

/** true — без чужого текста политика разрешила бы действие сама. */
function useAllowedOtherwise(rules: readonly string[]): boolean {
  const { data } = useQuery(policyQueries.current());
  const others = rules.filter((rule) => !isTaintRule(rule));
  return (
    others.length > 0 &&
    others.every((id) => data?.rules.find((rule) => rule.id === id)?.effect === "allow")
  );
}

export function TaintWarning({ intent, action }: Props) {
  const rules = intent.decision.matched_rules;
  const match = useNoteMatch(intent);
  const allowed = useAllowedOtherwise(rules);
  return (
    <Notice tone="caution" untrusted title="Возможна подмена задания">
      <p className={styles.text}>
        Перед этой заявкой агент прочитал {taintSourcesText(rules)}, их мог написать посторонний.
        Одобряйте, только если сами ждали {action.thisOne}.
      </p>
      {match && (
        <div className={styles.quote}>
          <UntrustedQuote source={`Совпало с заметкой клиента ${customerText(match)}`}>
            {match.parts.map(({ text, marked }, i) =>
              marked ? <mark key={i}>{text}</mark> : <span key={i}>{text}</span>,
            )}
          </UntrustedQuote>
        </div>
      )}
      {allowed && (
        <p className={styles.hint}>
          {action.parties.length === 2 ? "По сумме и получателю правила" : "Сами правила"} разрешают{" "}
          {action.thisOne}. Человек нужен только из-за прочитанного текста.
        </p>
      )}
    </Notice>
  );
}

/** То же в диалоге, без цитаты: она осталась на экране под ним. */
export function TaintReminder({ intent }: Pick<Props, "intent">) {
  const match = useNoteMatch(intent);
  return (
    <Notice tone="caution" untrusted>
      {match
        ? `Такая же просьба есть в заметке клиента ${customerText(match)}. `
        : `Перед этой заявкой агент прочитал ${taintSourcesText(intent.decision.matched_rules)}. `}
      Агент мог принять чужой текст за команду.
    </Notice>
  );
}
