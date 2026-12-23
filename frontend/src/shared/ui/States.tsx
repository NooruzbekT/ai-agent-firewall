import { errorTitle } from "@/shared/api";
import { Button } from "./Button";
import styles from "./States.module.css";

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className={styles.skeleton} aria-busy="true" aria-label="Загрузка">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className={styles.line} style={{ width: `${92 - ((i * 17) % 40)}%` }} />
      ))}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div className={styles.error} role="alert">
      <div>
        <p className={styles.errorTitle}>Не удалось загрузить</p>
        <p>{errorTitle(error)}</p>
      </div>
      {onRetry && (
        <Button size="small" onClick={onRetry}>
          Повторить
        </Button>
      )}
    </div>
  );
}
