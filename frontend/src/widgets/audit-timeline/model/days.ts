import type { AuditEvent } from "@/entities/audit-event";
import { formatDay } from "@/shared/lib";

export interface AuditDay {
  title: string;
  events: AuditEvent[];
}

export function byDay(events: readonly AuditEvent[]): AuditDay[] {
  const days: AuditDay[] = [];
  for (const event of events) {
    const title = formatDay(event.ts);
    const last = days.at(-1);
    if (last?.title === title) last.events.push(event);
    else days.push({ title, events: [event] });
  }
  return days;
}
