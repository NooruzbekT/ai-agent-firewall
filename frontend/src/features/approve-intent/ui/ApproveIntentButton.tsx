import { Check } from "lucide-react";
import { useState } from "react";
import { BindingCode, type Intent } from "@/entities/intent";
import { Button, ConfirmDialog } from "@/shared/ui";
import { useApproveIntent } from "../api/useApproveIntent";

interface Props {
  intent: Intent;
  size?: "small" | "medium";
}

export function ApproveIntentButton({ intent, size = "medium" }: Props) {
  const [open, setOpen] = useState(false);
  const approve = useApproveIntent();
  return (
    <>
      <Button variant="allow" size={size} icon={<Check size={15} />} onClick={() => setOpen(true)}>
        Одобрить
      </Button>
      <ConfirmDialog
        open={open}
        title="Одобрить заявку агента?"
        confirmLabel="Одобрить"
        tone="allow"
        loading={approve.isPending}
        onCancel={() => setOpen(false)}
        onConfirm={() => approve.mutate(intent.id, { onSuccess: () => setOpen(false) })}
      >
        <p>Сверьте код связки с тем, что агент показал в своём сеансе. Не совпадает — отклоните.</p>
        <BindingCode code={intent.binding_code} size="large" />
      </ConfirmDialog>
    </>
  );
}
