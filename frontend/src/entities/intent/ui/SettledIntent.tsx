import { errorTitle } from "@/shared/api";
import { routes } from "@/shared/config";
import { Button, LinkButton } from "@/shared/ui";
import type { ActionDescription } from "../model/action";
import { settledText } from "../model/settled";
import type { Intent } from "../model/types";
import styles from "./SettledIntent.module.css";

interface Props {
  latest: Intent | null;
  error: unknown;
  action: ActionDescription;
}

export const SETTLED_TITLE = "Решать уже нечего";

export function SettledIntent({ latest, error, action }: Props) {
  if (latest) return <p role="status">{settledText(latest, action)}</p>;
  if (error)
    return <p role="alert">Что стало с заявкой, узнать не удалось. {errorTitle(error)}.</p>;
  return <p role="status">Узнаём, что стало с заявкой.</p>;
}

export function SettledFooter({ id, onClose }: { id: string; onClose: () => void }) {
  return (
    <div className={styles.footer}>
      <LinkButton to={routes.intent(id)} onClick={onClose}>
        Открыть заявку
      </LinkButton>
      <Button variant="primary" onClick={onClose}>
        Закрыть
      </Button>
    </div>
  );
}
