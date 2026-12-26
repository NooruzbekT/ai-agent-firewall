import { useRef } from "react";
import {
  ActionSubject,
  CodeLine,
  SETTLED_TITLE,
  SettledFooter,
  SettledIntent,
  useOpenIntent,
  type ActionDescription,
  type Intent,
} from "@/entities/intent";
import { errorReason, isUnanswered } from "@/shared/api";
import { Button, Modal, Notice } from "@/shared/ui";
import { useRejectIntent } from "../api/useRejectIntent";

interface Props {
  intent: Intent;
  /** Заявка в живых данных; null — пропала из очереди. */
  current: Intent | null;
  action: ActionDescription;
  onClose: () => void;
}

export function RejectDialog({ intent, current, action, onClose }: Props) {
  const { latest, settled, error } = useOpenIntent(intent.id, current);
  const reject = useRejectIntent();
  const openerGone = useRef(false);

  // Свой отказ тоже убирает заявку из очереди.
  if (settled && !reject.isPending && !reject.isSuccess) {
    return (
      <Modal
        open
        title={SETTLED_TITLE}
        onClose={onClose}
        footer={<SettledFooter id={intent.id} onClose={onClose} />}
      >
        <SettledIntent latest={latest} error={error} action={action} />
      </Modal>
    );
  }

  function submit() {
    reject.mutate(intent.id, {
      onSuccess: () => {
        openerGone.current = true;
        onClose();
      },
    });
  }

  return (
    <Modal
      open
      title={`Отклонить ${action.object}?`}
      onClose={onClose}
      openerGone={openerGone}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Вернуться
          </Button>
          <Button variant="primary" loading={reject.isPending} onClick={submit}>
            {reject.isError ? "Повторить отказ" : "Отклонить"}
          </Button>
        </>
      }
    >
      <ActionSubject action={action} params={intent.params} />
      <p>
        Агент не сможет исполнить {action.bare} по этой заявке. Для новой попытки ему придётся
        подать другую.
      </p>
      <CodeLine code={intent.binding_code} />
      {reject.isError &&
        (isUnanswered(reject.error) ? (
          <Notice tone="error" title="Шлюз не ответил">
            Отказ мог сохраниться. Повторить безопасно.
          </Notice>
        ) : (
          <Notice tone="error" title="Решение не сохранено">
            {errorReason(reject.error)}. Повторить отказ безопасно.
          </Notice>
        ))}
    </Modal>
  );
}
