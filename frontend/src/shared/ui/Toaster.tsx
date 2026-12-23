import { X } from "lucide-react";
import { useSyncExternalStore } from "react";
import { cn } from "@/shared/lib";
import { Button } from "./Button";
import { dismiss, snapshot, subscribe } from "./toast-store";
import styles from "./Toaster.module.css";

export function Toaster() {
  const items = useSyncExternalStore(subscribe, snapshot, snapshot);
  return (
    <div className={styles.region} role="region" aria-label="Уведомления" aria-live="polite">
      {items.map((item) => (
        <div
          key={item.id}
          className={cn(styles.toast, styles[item.tone])}
          role={item.tone === "deny" ? "alert" : "status"}
        >
          <span className={styles.bar} />
          <div className={styles.text}>
            <span className={styles.title}>{item.title}</span>
            {item.detail && <span className={styles.detail}>{item.detail}</span>}
            {item.code && <span className={styles.code}>{item.code}</span>}
          </div>
          <Button
            variant="ghost"
            size="small"
            iconOnly
            aria-label="Скрыть"
            icon={<X size={14} />}
            onClick={() => dismiss(item.id)}
          />
        </div>
      ))}
    </div>
  );
}
