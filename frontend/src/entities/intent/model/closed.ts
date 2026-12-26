import { lookup, visibleLine } from "@/shared/lib";
import type { ClosedReason, Intent } from "./types";

const REASONS: Record<ClosedReason, string> = {
  params_mismatch: "параметры не совпали с разрешением",
  policy_changed: "правила теперь запрещают это действие",
  revoked_by_admin: "оператор отозвал разрешение",
};

/** Почему шлюз закрыл заявку; null — она закончилась иначе. */
export function closedReasonText({ closed_reason }: Pick<Intent, "closed_reason">): string | null {
  return closed_reason && (lookup(REASONS, closed_reason) ?? visibleLine(closed_reason));
}
