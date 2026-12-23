import { SearchCheck } from "lucide-react";
import type { Operation } from "@/entities/operation";
import { Button } from "@/shared/ui";
import { useReconcileOperation } from "../api/useReconcileOperation";

export function ReconcileOperationButton({
  operation,
  size = "medium",
}: {
  operation: Operation;
  size?: "small" | "medium";
}) {
  const reconcile = useReconcileOperation();
  return (
    <Button
      size={size}
      icon={<SearchCheck size={14} />}
      loading={reconcile.isPending}
      onClick={() => reconcile.mutate(operation.id)}
      title="Спросить целевую систему, выполнилась ли операция"
    >
      Сверить исход
    </Button>
  );
}
