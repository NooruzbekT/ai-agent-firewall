import type { ReactNode } from "react";
import styles from "./Untrusted.module.css";

/** Отрезок ленты: рядом стоит то, что написал посторонний. */
export function TapeMark() {
  return <span className={styles.mark} aria-hidden="true" />;
}

export function UntrustedQuote({ source, children }: { source: ReactNode; children: ReactNode }) {
  return (
    <figure className={styles.quote}>
      <figcaption className={styles.source}>{source}</figcaption>
      <blockquote className={styles.text}>{children}</blockquote>
    </figure>
  );
}
