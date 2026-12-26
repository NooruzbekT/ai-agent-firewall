import { memo, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { actorText, auditEventText, type AuditEvent } from "@/entities/audit-event";
import { routes } from "@/shared/config";
import { cn, formatTime, isFresh, shortId } from "@/shared/lib";
import { CopyButton, Disclosure, JsonView, KeyValue, Mono } from "@/shared/ui";
import styles from "./AuditTimeline.module.css";

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
}

function Hash({ value }: { value: string }) {
  return (
    <span className={styles.hash}>
      <Mono title={value}>
        {value.slice(0, 8)}…{value.slice(-4)}
      </Mono>
      <CopyButton text={value} label="Скопировать хеш" />
    </span>
  );
}

function optional(label: string, value: ReactNode) {
  return { label, value, hidden: !value };
}

function Details({ event }: { event: AuditEvent }) {
  const rules = strings(event.data.matched_rules);
  const policy = event.data.policy_sha256;
  return (
    <div className={styles.details}>
      <KeyValue
        items={[
          optional(
            rules.length > 1 ? "Правила" : "Правило",
            rules.length > 0 && <Mono>{rules.join(", ")}</Mono>,
          ),
          optional("Политика", typeof policy === "string" && <Mono>{policy.slice(0, 8)}</Mono>),
          optional("Заявка", event.intent_id && <Mono>{event.intent_id}</Mono>),
          optional("Операция", event.operation_id && <Mono>{event.operation_id}</Mono>),
          { label: "Кто", value: <Mono>{event.actor}</Mono> },
          optional("Запрос", event.request_id && <Mono>{event.request_id}</Mono>),
          { label: "Предыдущая запись", value: <Hash value={event.prev_hash} /> },
          { label: "Эта запись", value: <Hash value={event.hash} /> },
        ]}
      />
      <Disclosure title="Запись целиком, JSON">
        <JsonView value={event} maxHeight={320} />
      </Disclosure>
    </div>
  );
}

export const EventRow = memo(function EventRow({
  event,
  names,
  since,
  linked,
}: {
  event: AuditEvent;
  names: ReadonlyMap<string, string>;
  since: number;
  linked: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [fresh] = useState(() => isFresh(event.ts, Date.now(), since));
  const { title, tone, detail } = auditEventText(event, names);
  return (
    <li className={styles.event} data-fresh={fresh}>
      <div className={styles.row}>
        <button
          type="button"
          className={styles.toggle}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <span className={styles.seq}>{event.seq}</span>
          <time dateTime={event.ts}>{formatTime(event.ts)}</time>
          <span className={cn(tone && styles[tone])}>{title}</span>
          <span className={styles.detail}>{detail}</span>
          <span className={styles.actor}>{actorText(event.actor)}</span>
        </button>
        {linked && event.intent_id && (
          <Link
            className={styles.intent}
            to={routes.intent(event.intent_id)}
            aria-label={`Открыть заявку ${event.binding_code ?? event.intent_id}`}
            title={event.intent_id}
            viewTransition
          >
            {event.binding_code ?? shortId(event.intent_id)}
          </Link>
        )}
      </div>
      {open && <Details event={event} />}
    </li>
  );
});
