import { visibleLine } from "@/shared/lib";
import { Disclosure, JsonView, KeyValue, Mono, type KeyValueItem } from "@/shared/ui";
import type { Intent } from "../model/types";
import styles from "./TechnicalDetails.module.css";

function Codes({ items }: { items: readonly string[] }) {
  return (
    <ul className={styles.codes}>
      {items.map((item, i) => (
        <li key={i}>
          <Mono>{visibleLine(item)}</Mono>
        </li>
      ))}
    </ul>
  );
}

/** Коды и причины шлюза без перевода. */
export function TechnicalDetails({
  intent,
  extra = [],
}: {
  intent: Intent;
  extra?: KeyValueItem[];
}) {
  const { decision, preview } = intent;
  return (
    <Disclosure title="Технические подробности">
      <div className={styles.details}>
        <KeyValue
          items={[
            { label: "Действие", value: <Mono>{visibleLine(intent.action)}</Mono> },
            {
              label: "Правила",
              value: <Codes items={decision.matched_rules} />,
              hidden: decision.matched_rules.length === 0,
            },
            {
              label: "Причины",
              value: <Codes items={decision.reasons} />,
              hidden: decision.reasons.length === 0,
            },
            {
              label: "Ошибка расчёта",
              value: <Mono>{visibleLine(preview.error ?? "")}</Mono>,
              hidden: !preview.error,
            },
            { label: "Агент", value: <Mono>{visibleLine(intent.agent_id)}</Mono> },
            { label: "Сеанс", value: <Mono>{visibleLine(intent.session)}</Mono> },
            {
              label: "Версия расчёта",
              value: <Mono>{preview.version}</Mono>,
              hidden: !preview.version,
            },
            { label: "ID заявки", value: <Mono>{intent.id}</Mono> },
            ...extra,
          ]}
        />
        <JsonView value={intent.params} maxHeight={240} />
      </div>
    </Disclosure>
  );
}
