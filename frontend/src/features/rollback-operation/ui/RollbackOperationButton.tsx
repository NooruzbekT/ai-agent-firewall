import { RotateCcw } from "lucide-react";
import { useState } from "react";
import type { Operation } from "@/entities/operation";
import { Button, ConfirmDialog, Mono } from "@/shared/ui";
import { useRollbackOperation } from "../api/useRollbackOperation";

export function RollbackOperationButton({
  operation,
  size = "medium",
}: {
  operation: Operation;
  size?: "small" | "medium";
}) {
  const [open, setOpen] = useState(false);
  const rollback = useRollbackOperation();
  return (
    <>
      <Button
        variant="rollback"
        size={size}
        icon={<RotateCcw size={14} />}
        onClick={() => setOpen(true)}
      >
        Откатить
      </Button>
      <ConfirmDialog
        open={open}
        title="Откатить операцию?"
        confirmLabel="Откатить"
        tone="rollback"
        loading={rollback.isPending}
        onCancel={() => setOpen(false)}
        onConfirm={() => rollback.mutate(operation.id, { onSettled: () => setOpen(false) })}
      >
        <p>
          Шлюз выполнит компенсацию <Mono>{operation.action}</Mono>. Если данные в целевой системе
          уже изменились после операции, откат будет остановлен.
        </p>
      </ConfirmDialog>
    </>
  );
}
