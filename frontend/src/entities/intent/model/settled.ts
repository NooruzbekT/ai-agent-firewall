import { formatTime, visibleLine } from "@/shared/lib";
import type { ActionDescription } from "./action";
import { closedReasonText } from "./closed";
import type { Intent } from "./types";

/** «в Telegram», «с дашборда». */
export function deciderText(actor: string): string {
  if (actor.startsWith("telegram:")) return "в Telegram";
  if (actor === "web:admin" || actor === "web:operator") return "с дашборда";
  return actor.startsWith("web:")
    ? `с дашборда (${visibleLine(actor.slice(4))})`
    : `(${visibleLine(actor)})`;
}

export function settledText(intent: Intent, action: Pick<ActionDescription, "object">): string {
  const what = `${intent.binding_code} на ${action.object}`;
  switch (intent.status) {
    case "cancelled": {
      const reason = intent.cancel_reason ? `: «${visibleLine(intent.cancel_reason)}»` : "";
      return `Агент отозвал заявку${reason}.`;
    }
    case "expired":
      return `Срок заявки истёк в ${formatTime(intent.expires_at ?? intent.updated_at)}.`;
    case "invalidated":
      return `${[`Заявка ${what} закрыта`, closedReasonText(intent)].filter(Boolean).join(": ")}.`;
    default: {
      const verb = intent.status === "rejected" ? "отклонили" : "одобрили";
      const who = intent.decided_by ? ` ${deciderText(intent.decided_by)}` : "";
      return `Заявку ${what} ${verb}${who} в ${formatTime(intent.decided_at ?? intent.updated_at)}.`;
    }
  }
}
