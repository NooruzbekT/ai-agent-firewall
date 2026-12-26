import type { OperationStatus } from "@/entities/operation";

export interface OperationFilterOption {
  label: string;
  statuses: readonly OperationStatus[];
}

export const FILTERS: readonly OperationFilterOption[] = [
  { label: "Все", statuses: [] },
  { label: "Исполнено", statuses: ["executed"] },
  { label: "Откачено", statuses: ["rolled_back"] },
  { label: "С ошибкой", statuses: ["failed", "rollback_failed"] },
  { label: "Исход неизвестен", statuses: ["unknown"] },
];

export function isActive(option: OperationFilterOption, statuses: readonly OperationStatus[]) {
  return (
    option.statuses.length === statuses.length && option.statuses.every((s) => statuses.includes(s))
  );
}
