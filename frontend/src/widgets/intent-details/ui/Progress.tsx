import type { AdminIntent } from "@/entities/intent";
import { progressOf } from "../model/progress";
import styles from "./Progress.module.css";

export function Progress({ data }: { data: AdminIntent }) {
  return (
    <ol className={styles.steps} aria-label="Ход заявки">
      {progressOf(data).map(({ key, title, detail, kind }) => (
        <li key={key} className={styles[kind]}>
          <strong className={styles.title}>{title}</strong>
          <span className={styles.detail}>{detail}</span>
        </li>
      ))}
    </ol>
  );
}
