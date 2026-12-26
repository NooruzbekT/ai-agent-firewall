import {
  intentStatusText,
  SettledFooter,
  type ActionDescription,
  type Intent,
} from "@/entities/intent";
import { errorReason, isUnanswered } from "@/shared/api";
import { Button, Modal, Notice } from "@/shared/ui";
import { useRevokeIntent } from "../api/useRevokeIntent";
import { canRevoke, revokesPermission } from "../model/can-revoke";

interface Props {
  /** Снимок на момент открытия диалога. */
  intent: Intent;
  current: Intent;
  action: ActionDescription;
  onClose: () => void;
}

function textOf(intent: Intent, action: ActionDescription) {
  return revokesPermission(intent)
    ? {
        title: `Отозвать разрешение на ${action.object}?`,
        confirm: "Отозвать",
        body: `Агент потеряет разрешение на ${action.thisOne}. Если исполнение уже началось, остановить его нельзя.`,
        late: "Отзывать уже нечего",
      }
    : {
        title: "Остановить повторы?",
        confirm: "Остановить",
        body: "Шлюз больше не будет сам повторять запрос в систему. Исход останется неизвестным, пока его не проверят.",
        late: "Останавливать уже нечего",
      };
}

export function RevokeDialog({ intent, current, action, onClose }: Props) {
  const revoke = useRevokeIntent();
  const text = textOf(intent, action);
  const late = !canRevoke(current) || revokesPermission(current) !== revokesPermission(intent);

  if (late && !revoke.isPending && !revoke.isSuccess) {
    return (
      <Modal
        open
        title={text.late}
        onClose={onClose}
        footer={<SettledFooter id={intent.id} onClose={onClose} />}
      >
        <p role="status">
          Заявка {intent.binding_code}, {action.object}: {intentStatusText(current).toLowerCase()}.
        </p>
      </Modal>
    );
  }
  return (
    <Modal
      open
      title={text.title}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Вернуться
          </Button>
          <Button
            variant="primary"
            loading={revoke.isPending}
            onClick={() => revoke.mutate(intent.id, { onSuccess: onClose })}
          >
            {text.confirm}
          </Button>
        </>
      }
    >
      <p>{text.body}</p>
      {revoke.isError &&
        (isUnanswered(revoke.error) ? (
          <Notice tone="error" title="Шлюз не ответил">
            Решение могло сохраниться. Повторить безопасно.
          </Notice>
        ) : (
          <Notice tone="error" title="Решение не сохранено">
            {errorReason(revoke.error)}.
          </Notice>
        ))}
    </Modal>
  );
}
