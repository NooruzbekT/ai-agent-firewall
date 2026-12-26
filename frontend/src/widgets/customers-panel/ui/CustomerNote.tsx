import { useEffect, useId, useRef, useState } from "react";
import { cn } from "@/shared/lib";
import styles from "./CustomersPanel.module.css";

export function CustomerNote({ text }: { text: string }) {
  const ref = useRef<HTMLParagraphElement>(null);
  const id = useId();
  const [open, setOpen] = useState(false);
  const [clipped, setClipped] = useState(false);

  useEffect(() => {
    const note = ref.current;
    if (!note || open) return;
    const observer = new ResizeObserver(() => setClipped(note.scrollHeight > note.clientHeight));
    observer.observe(note);
    return () => observer.disconnect();
  }, [open, text]);

  return (
    <>
      <p id={id} ref={ref} className={cn(styles.note, !open && styles.clamped)}>
        {text}
      </p>
      {(clipped || open) && (
        <button
          type="button"
          className={styles.more}
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          {open ? "Свернуть" : "Показать целиком"}
        </button>
      )}
    </>
  );
}
