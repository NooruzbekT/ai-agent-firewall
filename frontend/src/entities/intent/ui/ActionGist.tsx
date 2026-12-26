import type { ActionDescription } from "../model/action";
import styles from "./ActionGist.module.css";
import { Parties } from "./Parties";

export function ActionGist({ action }: { action: ActionDescription }) {
  const [target] = action.parties;
  return (
    <div className={styles.gist}>
      <p className={styles.kind}>{action.kind}</p>
      {action.amount ? (
        <div className={styles.row}>
          <span className={styles.amount}>{action.amount}</span>
          <Parties parties={action.parties} />
        </div>
      ) : (
        <p className={styles.subject}>
          {target ? (
            <>
              {target.name && (
                <>
                  <bdi>{target.name}</bdi>,{" "}
                </>
              )}
              {target.id}
            </>
          ) : action.known ? (
            action.title
          ) : (
            <span className={styles.code}>{action.detail ?? action.title}</span>
          )}
        </p>
      )}
    </div>
  );
}
