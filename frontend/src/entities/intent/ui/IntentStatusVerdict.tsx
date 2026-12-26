import { GateVerdict } from "@/shared/ui";
import { intentStatusKind, intentStatusLabel } from "../model/status";
import type { Intent } from "../model/types";

interface Props {
  intent: Pick<Intent, "status" | "decided_by" | "closed_reason">;
  size?: "medium" | "large";
}

export function IntentStatusVerdict({ intent, size }: Props) {
  return (
    <GateVerdict kind={intentStatusKind(intent.status)} size={size}>
      {intentStatusText(intent)}
    </GateVerdict>
  );
}

export function intentStatusText({ status, decided_by, closed_reason }: Props["intent"]): string {
  if (closed_reason === "revoked_by_admin") return "Отозвано оператором";
  // Без человека разрешение дал сам шлюз, «Одобрено» приписало бы решение оператору.
  return status === "approved" && !decided_by ? "Разрешено" : intentStatusLabel(status);
}
