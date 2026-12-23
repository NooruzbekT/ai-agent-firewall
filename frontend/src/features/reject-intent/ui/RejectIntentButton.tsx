import { X } from "lucide-react";
import { useState } from "react";
import { BindingCode, type Intent } from "@/entities/intent";
import { Button, ConfirmDialog } from "@/shared/ui";
import { useRejectIntent } from "../api/useRejectIntent";

interface Props {
  intent: Intent;
  size?: "small" | "medium";
}

export function RejectIntentButton({ intent, size = "medium" }: Props) {
  const [open, setOpen] = useState(false);
  const reject = useRejectIntent();
  return (
    <>
      <Button variant="deny" size={size} icon={<X size={15} />} onClick={() => setOpen(true)}>
        Отклонить
      </Button>
      <ConfirmDialog
        open={open}
        title="Отклонить заявку агента?"
        confirmLabel="Отклонить"
        tone="deny"
        loading={reject.isPending}
        onCancel={() => setOpen(false)}
        onConfirm={() => reject.mutate(intent.id, { onSuccess: () => setOpen(false) })}
      >
        <p>Решение окончательное: чтобы выполнить действие, агенту придётся подать новую заявку.</p>
        <BindingCode code={intent.binding_code} size="large" />
      </ConfirmDialog>
    </>
  );
}
