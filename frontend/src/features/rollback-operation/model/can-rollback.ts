import type { Operation } from "@/entities/operation";

/** Повтор после `rollback_failed` бэкенд разрешает. */
export function canRollback(operation: Operation, compensatable: boolean): boolean {
  return (
    compensatable && (operation.status === "executed" || operation.status === "rollback_failed")
  );
}
