import { useEffect, useRef, useState } from "react";
import { AUDIT_GROUPS, auditEventLabel } from "@/entities/audit-event";
import { errorTitle } from "@/shared/api";
import { TextInput, ToggleChip } from "@/shared/ui";
import { SEARCH_DEPTH, useIntentSearch } from "../api/useIntentSearch";
import { parseSearch } from "../model/search";
import { useAuditFilter } from "../model/useAuditFilter";
import styles from "./AuditFilterBar.module.css";

export function AuditFilterBar() {
  const { state, update } = useAuditFilter();
  const findIntent = useIntentSearch();
  const [missed, setMissed] = useState<{ value: string; text: string; failed?: true } | null>(null);
  // Что ищется сейчас: ответ на прежний запрос уже не нужен.
  const asked = useRef<string | null>(null);
  const found = state.intent || state.agent;

  useEffect(
    () => () => {
      asked.current = null;
    },
    [],
  );

  async function search(input: string) {
    const value = input.trim();
    if (value === found || value === asked.current) return;
    if (value === missed?.value && !missed.failed) return;
    asked.current = null;
    const query = parseSearch(value);
    if (query.kind === "intent") return update({ intent: query.id, agent: "" });
    if (query.kind === "agent") return update({ intent: "", agent: query.name });
    asked.current = value;
    try {
      const id = await findIntent(query.needle);
      if (asked.current !== value) return;
      if (id) update({ intent: id, agent: "" });
      else if (query.maybeAgent) update({ intent: "", agent: value });
      else setMissed({ value, text: `Среди последних ${SEARCH_DEPTH} заявок нет «${value}»` });
    } catch (error) {
      if (asked.current !== value) return;
      setMissed({ value, text: `Поиск не удался. ${errorTitle(error)}`, failed: true });
    }
    asked.current = null;
  }

  function toggleGroup(id: string) {
    update({
      groups: state.groups.includes(id)
        ? state.groups.filter((g) => g !== id)
        : [...state.groups, id],
    });
  }

  return (
    <div className={styles.bar}>
      <div className={styles.chips} role="group" aria-label="Какие события показать">
        <ToggleChip
          pressed={state.groups.length + state.events.length === 0}
          onToggle={() => update({ groups: [], events: [] })}
        >
          Всё
        </ToggleChip>
        {AUDIT_GROUPS.map((group) => (
          <ToggleChip
            key={group.id}
            pressed={state.groups.includes(group.id)}
            onToggle={() => toggleGroup(group.id)}
          >
            {group.label}
          </ToggleChip>
        ))}
        {state.events.map((event) => (
          <ToggleChip
            key={event}
            pressed
            onToggle={() => update({ events: state.events.filter((e) => e !== event) })}
          >
            {auditEventLabel(event)}
          </ToggleChip>
        ))}
      </div>
      <div className={styles.search}>
        <TextInput
          key={found}
          type="search"
          aria-label="Код заявки, её ID или агент"
          placeholder="Код заявки, её ID или агент"
          defaultValue={found}
          maxLength={128}
          onBlur={(event) => void search(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") void search(event.currentTarget.value);
          }}
          onInput={(event) => {
            setMissed(null);
            asked.current = null;
            if (!event.currentTarget.value) void search("");
          }}
        />
        {missed && (
          <p className={styles.missed} role="status">
            {missed.text}
          </p>
        )}
      </div>
    </div>
  );
}
