import { ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import styles from "./Disclosure.module.css";

/** Содержимое строится только раскрытым: JSON на сотни строк дорого перерисовывать при опросе. */
export function Disclosure({ title, children }: { title: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className={styles.details}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className={styles.summary}>
        <ChevronRight size={15} className={styles.chevron} aria-hidden />
        {title}
      </summary>
      {open && <div className={styles.body}>{children}</div>}
    </details>
  );
}
