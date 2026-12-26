import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ActionSubject,
  describeAction,
  intentQueries,
  rollbackRows,
  RollbackTable,
  SettledFooter,
} from "@/entities/intent";
import type { Operation } from "@/entities/operation";
import { useResourceNames } from "@/entities/summary";
import { isUnanswered } from "@/shared/api";
import { systemWords } from "@/shared/lib";
import { Button, Modal, Notice } from "@/shared/ui";
import { useRollbackOperation } from "../api/useRollbackOperation";
import { canRollback } from "../model/can-rollback";
import { recordedFailure, rollbackFailure } from "../model/failure";

const OUTCOMES: Record<string, string> = {
  bank: "Шлюз вернёт прежнее состояние счёта. Если счёт с тех пор изменился и откат его испортит, он остановится.",
  "bank.transfer":
    "Шлюз вернёт деньги обратным переводом. Если счета с тех пор изменились и откат их испортит, он остановится.",
  crm: "Шлюз вернёт прежние данные клиента. Если их с тех пор изменили и откат их испортит, он остановится.",
};
const OTHER =
  "Шлюз вернёт прежнее состояние. Если данные с тех пор изменились и откат их испортит, он остановится.";

function outcomeText(action: string): string {
  const key = [action, action.split(".")[0] ?? ""].find((name) => Object.hasOwn(OUTCOMES, name));
  return (key && OUTCOMES[key]) || OTHER;
}

interface Props {
  /** Снимок на момент открытия диалога. */
  operation: Operation;
  onClose: () => void;
}

/** Монтируется выше строки операции: кнопка в ней исчезает, как только откат начался. */
export function RollbackDialog({ operation, onClose }: Props) {
  const rollback = useRollbackOperation();
  const { data } = useQuery(intentQueries.detail(operation.intent_id));
  const names = useResourceNames();
  const action = describeAction(operation.action, operation.params, { names });
  const system = systemWords(operation.action);
  const latest = rollback.data?.operation ?? data?.operation ?? operation;
  // Неудачу прошлой попытки не выдавать за исход этой.
  const [seen, setSeen] = useState(operation);
  const running = rollback.isPending || latest.status === "rolling_back";

  if (latest.status === "rolled_back") {
    const { compensation } = latest;
    const rows =
      data && compensation && Object.keys(compensation.after).length > 0
        ? rollbackRows(
            data.intent.preview.effects.diff,
            { result: latest.result, compensation },
            names,
          )
        : [];
    return (
      <Modal
        open
        title={`Откачено: ${action.object}`}
        onClose={onClose}
        footer={<SettledFooter id={operation.intent_id} onClose={onClose} />}
      >
        <p role="status">
          {system.name} {system.confirmed} откат.
        </p>
        {rows.length > 0 && <RollbackTable rows={rows} />}
      </Modal>
    );
  }

  const failed =
    !running &&
    (rollback.isError ||
      (latest.status === "rollback_failed" && operation.status !== "rollback_failed"));
  const recorded =
    latest.status === "rollback_failed" &&
    (seen.status !== "rollback_failed" || seen.updated_at !== latest.updated_at);
  const failure =
    recorded && (!rollback.error || isUnanswered(rollback.error))
      ? recordedFailure(latest.compensation?.error, operation.action)
      : rollbackFailure(rollback.error, operation.action);
  return (
    <Modal
      open
      title={running ? `Откатываем ${action.object}` : `Откатить ${action.object}?`}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {running ? "Закрыть" : "Вернуться"}
          </Button>
          {(running || canRollback(latest, true)) && (
            <Button
              variant="rollback"
              loading={running}
              onClick={() => {
                setSeen(latest);
                rollback.mutate(operation);
              }}
            >
              {failed ? "Откатить ещё раз" : "Откатить"}
            </Button>
          )}
        </>
      }
    >
      <ActionSubject action={action} params={operation.params} />
      {running ? (
        <p role="status">
          Ждём ответа: {system.name}. Окно можно закрыть, откат от этого не остановится.
        </p>
      ) : (
        <p>{outcomeText(operation.action)}</p>
      )}
      {failed && (
        <Notice tone="error" title={failure.title}>
          {failure.text}
        </Notice>
      )}
    </Modal>
  );
}
