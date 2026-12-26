import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Notice.module.css";

interface Props {
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  tone: "error" | "caution";
  /** Лента чужого текста: только если речь о том, что написал посторонний. */
  untrusted?: boolean;
}

export function Notice({ title, children, action, tone, untrusted = false }: Props) {
  return (
    <div
      className={cn(styles.notice, styles[tone], untrusted && styles.untrusted)}
      role={tone === "error" ? "alert" : undefined}
    >
      <div className={styles.text}>
        {title && <p className={styles.title}>{title}</p>}
        {children && <div>{children}</div>}
      </div>
      {action}
    </div>
  );
}
