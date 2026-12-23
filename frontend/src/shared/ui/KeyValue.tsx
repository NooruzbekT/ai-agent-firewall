import type { ReactNode } from "react";
import styles from "./KeyValue.module.css";

export interface KeyValueItem {
  label: ReactNode;
  value: ReactNode;
  hidden?: boolean;
}

export function KeyValue({ items }: { items: KeyValueItem[] }) {
  return (
    <dl className={styles.list}>
      {items
        .filter((item) => !item.hidden)
        .map((item, i) => (
          <div key={i} style={{ display: "contents" }}>
            <dt>{item.label}</dt>
            <dd>{item.value}</dd>
          </div>
        ))}
    </dl>
  );
}
