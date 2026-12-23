import { formatValue } from "@/shared/lib";
import styles from "./ParamsLine.module.css";

export function ParamsLine({ params }: { params: Record<string, unknown> }) {
  const entries = Object.entries(params);
  if (entries.length === 0) return null;
  return (
    <dl className={styles.params}>
      {entries.map(([key, value]) => (
        <div key={key} className={styles.item}>
          <dt className={styles.key}>{key}</dt>
          <dd className={styles.value} style={{ margin: 0 }}>
            {formatValue(value)}
          </dd>
        </div>
      ))}
    </dl>
  );
}
