import { Undo2 } from "lucide-react";
import { useState } from "react";
import type { Intent } from "@/entities/intent";
import { Button, ConfirmDialog } from "@/shared/ui";
import { useRevokeIntent } from "../api/useRevokeIntent";

const TEXT = {
  token: {
    button: "Отозвать одобрение",
    title: "Отозвать одобрение?",
    confirm: "Отозвать",
    body: "Выданный агенту токен перестанет действовать, пока операция не выполнена.",
  },
  replays: {
    button: "Остановить автоповтор",
    title: "Остановить автоповтор операции?",
    confirm: "Остановить",
    body: "Шлюз перестанет сам повторять запрос в целевую систему. Статус не изменится, ручная сверка останется доступной.",
  },
};

/** Бэкенд различает отзыв по статусу: `approved` — токен, `executing`/`unknown` — автоповтор. */
export function canRevoke(intent: Intent): boolean {
  return ["approved", "executing", "unknown"].includes(intent.status);
}

export function RevokeIntentButton({ intent }: { intent: Intent }) {
  const [open, setOpen] = useState(false);
  const revoke = useRevokeIntent();
  const text = intent.status === "approved" ? TEXT.token : TEXT.replays;
  return (
    <>
      <Button variant="deny" icon={<Undo2 size={15} />} onClick={() => setOpen(true)}>
        {text.button}
      </Button>
      <ConfirmDialog
        open={open}
        title={text.title}
        confirmLabel={text.confirm}
        tone="deny"
        loading={revoke.isPending}
        onCancel={() => setOpen(false)}
        onConfirm={() => revoke.mutate(intent.id, { onSuccess: () => setOpen(false) })}
      >
        <p>{text.body}</p>
      </ConfirmDialog>
    </>
  );
}
