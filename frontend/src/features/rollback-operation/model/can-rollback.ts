import type { Operation } from "@/entities/operation";

/** Повтор после `rollback_failed` бэкенд разрешает (SPEC §5.6). */
export function canRollback(operation: Operation, compensatable: boolean): boolean {
  return (
    compensatable && (operation.status === "executed" || operation.status === "rollback_failed")
  );
}
