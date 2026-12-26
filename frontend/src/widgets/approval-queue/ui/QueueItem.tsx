import { useState } from "react";
import { Link } from "react-router";
import { isTainted } from "@/entities/decision";
import {
  ActionGist,
  BindingCode,
  changeRows,
  ChangesTable,
  IntentFacts,
  refusalText,
  TechnicalDetails,
  type ActionDescription,
  type Intent,
} from "@/entities/intent";
import { TaintWarning } from "@/features/approve-intent";
import { routes } from "@/shared/config";
import { Button, Countdown, Notice } from "@/shared/ui";
import styles from "./QueueItem.module.css";

interface Props {
  intent: Intent;
  action: ActionDescription;
  names: ReadonlyMap<string, string>;
  /** Время открытия страницы: заявки новее него появляются с анимацией. */
  since: number;
  onApprove: () => void;
  onReject: () => void;
}

// Число записей уже стоит в сути заявки.
const SHOWN = new Set(["records"]);

export function QueueItem({ intent, action, names, since, onApprove, onReject }: Props) {
  const [fresh] = useState(() => Date.parse(intent.created_at) > since);
  const tainted = isTainted(intent.decision.matched_rules);
  const refusal = refusalText(intent.preview);
  const changes = changeRows(
    intent.preview.effects.diff.filter((item) => !Object.hasOwn(intent.params, item.path)),
    names,
    SHOWN,
  );
  const approve = (
    <Button variant={tainted ? "secondary" : "allow"} size="large" onClick={onApprove}>
      Одобрить
    </Button>
  );
  const reject = (
    <Button variant={tainted ? "primary" : "secondary"} size="large" onClick={onReject}>
      Отклонить
    </Button>
  );
  return (
    <article
      className={styles.item}
      data-fresh={fresh}
      aria-label={`Заявка ${intent.binding_code}`}
    >
      <div className={styles.main}>
        <ActionGist action={action} />
        {tainted && <TaintWarning intent={intent} action={action} />}
        <IntentFacts intent={intent} action={action} />
        {refusal ? (
          <Notice tone="caution">{refusal}</Notice>
        ) : (
          changes.length > 0 && <ChangesTable rows={changes} title="Что изменится" />
        )}
        {intent.preview.reversibility === "irreversible" && (
          <p className={styles.irreversible}>Отменить {action.bare} после одобрения нельзя.</p>
        )}
        <TechnicalDetails intent={intent} />
      </div>
      <div className={styles.aside}>
        <div>
          <p className={styles.label}>Код заявки</p>
          <BindingCode code={intent.binding_code} size="large" />
          <p className={styles.note}>тот же код видит агент</p>
        </div>
        {intent.expires_at && <Countdown until={intent.expires_at} />}
        <div className={styles.buttons}>
          {tainted ? (
            <>
              {reject}
              {approve}
            </>
          ) : (
            <>
              {approve}
              {reject}
            </>
          )}
        </div>
        <Link className={styles.more} to={routes.intent(intent.id)} viewTransition>
          Открыть заявку
        </Link>
      </div>
    </article>
  );
}
