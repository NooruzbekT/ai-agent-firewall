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
        tone="primary"
        loading={reset.isPending}
        onCancel={() => setOpen(false)}
        onConfirm={() => reset.mutate(undefined, { onSettled: () => setOpen(false) })}
      >
        <p>
          Банк и CRM вернутся к исходным данным, учебные сбои выключатся. Заявки и журнал останутся,
          сброс тоже попадёт в журнал.
        </p>
      </ConfirmDialog>
    </>
  );
}
