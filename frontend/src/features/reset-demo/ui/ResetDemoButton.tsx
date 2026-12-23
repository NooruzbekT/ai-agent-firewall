import { RotateCcw } from "lucide-react";
import { useState } from "react";
import { Button, ConfirmDialog } from "@/shared/ui";
import { useResetDemo } from "../api/useResetDemo";

export function ResetDemoButton() {
  const [open, setOpen] = useState(false);
  const reset = useResetDemo();
  return (
    <>
      <Button variant="ghost" icon={<RotateCcw size={14} />} onClick={() => setOpen(true)}>
        Сбросить демо
      </Button>
      <ConfirmDialog
        open={open}
        title="Сбросить демо-данные?"
        confirmLabel="Сбросить"
        tone="deny"
        loading={reset.isPending}
        onCancel={() => setOpen(false)}
        onConfirm={() => reset.mutate(undefined, { onSettled: () => setOpen(false) })}
      >
        <p>
          Банк и CRM вернутся к исходным данным, режимы сбоя выключатся. Журнал шлюза сохранится:
          сброс тоже будет в нём записан.
        </p>
      </ConfirmDialog>
    </>
  );
}
