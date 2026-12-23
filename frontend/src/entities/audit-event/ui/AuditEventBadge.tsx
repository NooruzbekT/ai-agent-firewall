import { Badge } from "@/shared/ui";
import { auditEventLabel, auditEventTone } from "../model/events";
import type { AuditEventType } from "../model/types";

export function AuditEventBadge({ event }: { event: AuditEventType }) {
  return (
    <Badge tone={auditEventTone(event)} title={event}>
      {auditEventLabel(event)}
    </Badge>
  );
}
