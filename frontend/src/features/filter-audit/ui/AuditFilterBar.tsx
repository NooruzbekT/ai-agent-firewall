import { X } from "lucide-react";
import { AUDIT_GROUPS, auditEventLabel } from "@/entities/audit-event";
import { Button, TextInput, ToggleChip } from "@/shared/ui";
import { useAuditFilter } from "../model/useAuditFilter";
import styles from "./AuditFilterBar.module.css";

export function AuditFilterBar() {
  const { state, update } = useAuditFilter();
  const active = state.groups.length + state.events.length > 0 || state.agent || state.intent;

  function toggleGroup(id: string) {
    update({
      groups: state.groups.includes(id)
        ? state.groups.filter((g) => g !== id)
        : [...state.groups, id],
    });
  }

  return (
    <div className={styles.bar}>
      <div className={styles.chips} role="group" aria-label="Типы событий">
        {AUDIT_GROUPS.map((group) => (
          <ToggleChip
            key={group.id}
            pressed={state.groups.includes(group.id)}
            onToggle={() => toggleGroup(group.id)}
          >
            {group.label}
          </ToggleChip>
        ))}
      </div>
      {state.events.length > 0 && (
        <div className={styles.events}>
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
      )}
      <div className={styles.inputs}>
        <TextInput
          key={`agent-${state.agent}`}
          className={styles.input}
          aria-label="Агент"
          placeholder="Агент"
          defaultValue={state.agent}
          onBlur={(event) => update({ agent: event.target.value.trim() })}
          onKeyDown={(event) => {
            if (event.key === "Enter") update({ agent: event.currentTarget.value.trim() });
          }}
        />
        <TextInput
          key={`intent-${state.intent}`}
          className={styles.input}
          aria-label="Заявка"
          placeholder="ID заявки"
          defaultValue={state.intent}
          onBlur={(event) => update({ intent: event.target.value.trim() })}
          onKeyDown={(event) => {
            if (event.key === "Enter") update({ intent: event.currentTarget.value.trim() });
          }}
        />
        {active && (
          <Button
            variant="ghost"
            icon={<X size={14} />}
            onClick={() => update({ groups: [], events: [], agent: "", intent: "" })}
          >
            Сбросить
          </Button>
        )}
      </div>
    </div>
  );
}
