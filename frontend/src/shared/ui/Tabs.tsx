import type { KeyboardEvent, ReactNode } from "react";
import styles from "./Tabs.module.css";

interface Props<T extends string> {
  value: T;
  onChange: (value: T) => void;
  items: { value: T; label: ReactNode }[];
  label: string;
}

export function Tabs<T extends string>({ value, onChange, items, label }: Props<T>) {
  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    const at = items.findIndex((i) => i.value === value);
    const step = event.key === "ArrowRight" ? 1 : -1;
    const next = items[(at + step + items.length) % items.length];
    if (next) onChange(next.value);
  }
  return (
    <div className={styles.list} role="tablist" aria-label={label} onKeyDown={onKey}>
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          role="tab"
          className={styles.tab}
          aria-selected={item.value === value}
          tabIndex={item.value === value ? 0 : -1}
          onClick={() => onChange(item.value)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}
