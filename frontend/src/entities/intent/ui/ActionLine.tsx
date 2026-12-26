import { partyText, type ActionDescription } from "../model/action";
import styles from "./ActionLine.module.css";

export function ActionLine({ action }: { action: ActionDescription }) {
  return (
    <span className={styles.line} title={action.parties.map(partyText).join(" → ") || undefined}>
      <span className={styles.title}>{action.title}</span>
      {action.detail && (
        <span className={action.known ? styles.detail : styles.code}>{action.detail}</span>
      )}
    </span>
  );
}
