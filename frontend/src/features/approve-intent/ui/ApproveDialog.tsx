import { useId, useRef, useState } from "react";
import { isTainted } from "@/entities/decision";
import {
  ActionSubject,
  changeRows,
  ChangesTable,
  CodeLine,
  recalculatedRows,
  RecalculatedTable,
  refusalText,
  SETTLED_TITLE,
  SettledFooter,
  SettledIntent,
  useOpenIntent,
  type ActionDescription,
  type Intent,
} from "@/entities/intent";
import { Button, Checkbox, Modal, Notice } from "@/shared/ui";
import { useApproveIntent } from "../api/useApproveIntent";
import { confirmationText } from "../model/confirmation";
import { approveFailure, hasCode } from "../model/failure";
import { usePause } from "../model/usePause";
import styles from "./ApproveDialog.module.css";
import { TaintReminder } from "./TaintWarning";

interface Props {
  /** Снимок на момент открытия диалога. */
  intent: Intent;
  /** Она же в живых данных; null — пропала из очереди. */
  current: Intent | null;
  action: ActionDescription;
  names: ReadonlyMap<string, string>;
  onReject: () => void;
  onClose: () => void;
}

function Recalculated({
  shown,
  latest,
  names,
  refused,
}: {
  shown: Intent["preview"];
  latest: Intent["preview"];
  names: Props["names"];
  refused: boolean;
}) {
  const refusal = refusalText(latest);
  const rows = recalculatedRows(shown.effects.diff, latest.effects.diff, names);
  // У расчёта, который не проходил, сравнивать нечего.
  const compare = shown.would_succeed;
  return (
    <>
      <Notice tone="error" title="Данные изменились, пока заявка ждала">
        {refused && "Одобрение не сохранено. "}
        {refusal ??
          (!compare
            ? "Теперь действие пройдёт. Проверьте новый расчёт."
            : rows.length > 0
              ? "Проверьте новый расчёт."
              : "Итоги прежние, но решение нужно принять заново.")}
      </Notice>
      {!refusal &&
        rows.length > 0 &&
        (compare ? (
          <RecalculatedTable rows={rows} />
        ) : (
          <ChangesTable
            rows={changeRows(latest.effects.diff, names)}
            title="Что изменится"
            label="Новый расчёт"
          />
        ))}
    </>
  );
}

export function ApproveDialog({ intent, current, action, names, onReject, onClose }: Props) {
  const { latest, settled, error } = useOpenIntent(intent.id, current);
  const approve = useApproveIntent();
  const openerGone = useRef(false);
  const hintId = useId();
  const { preview } = latest ?? intent;
  const version = preview.version ?? "";
  const unread = usePause(version);
  const [confirmed, setConfirmed] = useState<string | null>(null);

  if (hasCode(approve.error, "policy_changed")) {
    return (
      <Modal
        open
        title="Правила теперь запрещают это действие"
        onClose={onClose}
        footer={<SettledFooter id={intent.id} onClose={onClose} />}
      >
        <p>Заявка {intent.binding_code} закрыта, одобрить её уже нельзя.</p>
      </Modal>
    );
  }
  // Своё одобрение тоже убирает заявку из очереди.
  if (settled && !approve.isPending && !approve.isSuccess) {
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

  const refused = hasCode(approve.error, "preview_changed");
  const recalculated = version !== (intent.preview.version ?? "");
  const changed = refused || recalculated;
  const refusal = refusalText(preview);
  const failure =
    approve.isError && !refused ? approveFailure(approve.error, intent.action, action) : null;
  const statement = confirmationText(latest ?? intent, action);
  const hint = unread
    ? "Проверьте новый расчёт"
    : statement && confirmed !== version
      ? "Сначала подтвердите проверку"
      : null;

  function submit() {
    approve.mutate(
      { id: intent.id, version: preview.version },
      {
        onSuccess: () => {
          openerGone.current = true;
          onClose();
        },
      },
    );
  }

  return (
    <Modal
      open
      title={`Одобрить ${action.object}?`}
      onClose={onClose}
      openerGone={openerGone}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Вернуться
          </Button>
          {preview.would_succeed ? (
            <>
              {hint && (
                <span id={hintId} className={styles.hint}>
                  {hint}
                </span>
              )}
              <Button
                variant="allow"
                loading={approve.isPending}
                aria-disabled={hint !== null}
                aria-describedby={hint ? hintId : undefined}
                onClick={submit}
              >
                {recalculated
                  ? "Одобрить с новыми данными"
                  : failure
                    ? "Повторить одобрение"
                    : "Одобрить"}
              </Button>
            </>
          ) : (
            <>
              <Button loading={approve.isPending} onClick={submit}>
                Проверить ещё раз
              </Button>
              <Button variant="primary" onClick={onReject}>
                Отклонить
              </Button>
            </>
          )}
        </>
      }
    >
      <ActionSubject action={action} params={intent.params} />
      {isTainted(intent.decision.matched_rules) && <TaintReminder intent={intent} />}
      {changed && (
        <Recalculated shown={intent.preview} latest={preview} names={names} refused={refused} />
      )}
      {!changed && refusal && (
        <Notice tone="error" title="Одобрить сейчас нельзя">
          {refusal}
        </Notice>
      )}
      {!changed && !refusal && (
        <p>
          После одобрения агент сможет исполнить {action.thisOne} один раз.{" "}
          {action.parties.length === 2
            ? "Другая сумма или другой счёт не пройдут."
            : "Другие данные не пройдут."}
        </p>
      )}
      {preview.reversibility === "irreversible" && (
        <p className={styles.irreversible}>Отменить это действие будет нельзя.</p>
      )}
      <CodeLine code={intent.binding_code} />
      {failure && (
        <Notice tone="error" title={failure.title}>
          {failure.text}
        </Notice>
      )}
      {statement && preview.would_succeed && (
        <Checkbox
          label={statement}
          checked={confirmed === version}
          onChange={(event) => setConfirmed(event.target.checked ? version : null)}
        />
      )}
    </Modal>
  );
}
