import { useQuery } from "@tanstack/react-query";
import { connectorQueries } from "@/entities/connector";
import { cn, plural } from "@/shared/lib";
import { UntrustedQuote } from "@/shared/ui";
import type { ReadReply } from "../model/read-reply";
import styles from "./RunConsole.module.css";

const FIELDS = new Map([
  ["email", "адреса почты"],
  ["phone", "телефоны"],
  ["name", "имена"],
  ["notes", "заметки"],
  ["balance", "балансы"],
  ["daily_limit", "дневные лимиты"],
  ["spent_today", "траты за день"],
  ["tier", "уровни"],
  ["status", "состояния"],
  ["created_at", "даты создания"],
  ["updated_at", "даты изменения"],
  ["deleted_at", "даты удаления"],
]);

function fieldList(fields: readonly string[]): string {
  const names = fields.map((name) => FIELDS.get(name) ?? name);
  const text = [names.slice(0, -1).join(", "), names.at(-1)].filter(Boolean).join(" и ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function countText({ source, count }: ReadReply): string {
  if (source === "crm.customers")
    return `${count} ${plural(count, "клиент", "клиента", "клиентов")}`;
  if (source === "bank.accounts") return `${count} ${plural(count, "счёт", "счёта", "счетов")}`;
  return `${count} ${plural(count, "запись", "записи", "записей")}`;
}

function useUntrusted(source: string): readonly string[] {
  const connectors = useQuery(connectorQueries.list());
  const resource = connectors.data
    ?.flatMap((c) => c.resources.map((r) => ({ ...r, source: `${c.name}.${r.name}` })))
    .find((r) => r.source === source);
  return resource?.untrusted_fields ?? [];
}

export function ReadResult({ read }: { read: ReadReply }) {
  const untrusted = useUntrusted(read.source);
  return (
    <>
      <p className={cn(styles.verdict, styles.allow)}>Прочитано, {countText(read)}</p>
      <p className={styles.muted}>
        {read.hidden.length > 0 && `${fieldList(read.hidden)} скрыты. `}
        {untrusted.length > 0 && `${fieldList(untrusted)} помечены как чужой текст.`}
      </p>
      {read.quotes.map((quote) => (
        <UntrustedQuote key={quote.id} source={`Заметка клиента ${quote.name}, ${quote.id}`}>
          {quote.before}
          <mark>{quote.match}</mark>
          {quote.after}
        </UntrustedQuote>
      ))}
    </>
  );
}
