import type { Operation } from "@/entities/operation";

/** Повтор после `rollback_failed` бэкенд разрешает, но исчезнувший перевод вернуть нечем. */
export function canRollback(operation: Operation, compensatable: boolean): boolean {
  return (
    compensatable &&
    (operation.status === "executed" ||
      (operation.status === "rollback_failed" &&
        operation.compensation?.error !== "transfer_not_found"))
  );
}
