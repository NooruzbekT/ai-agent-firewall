import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Panel.module.css";

interface Props {
  title?: ReactNode;
  hint?: ReactNode;
  actions?: ReactNode;
  flush?: boolean;
  className?: string;
  children: ReactNode;
  "aria-label"?: string;
}

export function Panel({
  title,
  hint,
  actions,
  flush = false,
  className,
  children,
  ...aria
}: Props) {
  return (
    <section className={cn(styles.panel, className)} aria-label={aria["aria-label"]}>
      {(title || actions) && (
        <header className={styles.header}>
          <div className={styles.titles}>
            {title && <h2 className={styles.title}>{title}</h2>}
            {hint && <span className={styles.hint}>{hint}</span>}
          </div>
          {actions && <div className={styles.actions}>{actions}</div>}
        </header>
      )}
      <div className={cn(styles.body, flush && styles.flush)}>{children}</div>
    </section>
  );
}
