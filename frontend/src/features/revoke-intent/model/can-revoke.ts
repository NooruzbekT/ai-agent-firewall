import type { Intent } from "@/entities/intent";

type Status = Pick<Intent, "status">;

/** Шлюз различает отзыв по статусу: `approved` — разрешение, остальные — автоповтор. */
export function canRevoke({ status }: Status): boolean {
  return ["approved", "executing", "unknown"].includes(status);
}

export function revokesPermission({ status }: Status): boolean {
  return status === "approved";
}
