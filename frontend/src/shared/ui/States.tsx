import type { ReactNode } from "react";
import { errorTitle } from "@/shared/api";
import { Button } from "./Button";
import { EmptyState } from "./EmptyState";
import empty from "./EmptyState.module.css";
import styles from "./States.module.css";

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className={styles.skeleton} role="status" aria-busy="true" aria-label="Загрузка">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className={styles.line} style={{ width: `${92 - ((i * 17) % 40)}%` }} />
      ))}
    </div>
  );
}

interface ErrorStateProps {
  title?: ReactNode;
  error: unknown;
  onRetry?: () => void;
}

export function ErrorState({ title = "Не загрузилось", error, onRetry }: ErrorStateProps) {
  return (
    <div role="alert">
      <EmptyState
        title={<span className={empty.error}>{title}</span>}
        action={onRetry && <Button onClick={onRetry}>Повторить</Button>}
      >
        {errorTitle(error)}
      </EmptyState>
    </div>
  );
}
