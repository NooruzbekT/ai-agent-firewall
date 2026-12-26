import type { Operation } from "@/entities/operation";
import { Button } from "@/shared/ui";

interface Props {
  operation: Operation;
  size?: "small" | "medium";
  onOpen: (operation: Operation) => void;
}

export function RollbackOperationButton({ operation, size = "medium", onOpen }: Props) {
  return (
    <Button variant="rollback" size={size} onClick={() => onOpen(operation)}>
      {operation.status === "rollback_failed" ? "Откатить ещё раз" : "Откатить"}
    </Button>
  );
}
