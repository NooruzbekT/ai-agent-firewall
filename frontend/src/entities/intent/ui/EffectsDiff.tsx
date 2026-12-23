import { formatValue } from "@/shared/lib";
import type { DiffItem } from "../model/types";
import styles from "./EffectsDiff.module.css";

export function EffectsDiff({ diff }: { diff: readonly DiffItem[] }) {
  if (diff.length === 0) return <p className={styles.none}>Симуляция не показала изменений</p>;
  return (
    <table className={styles.table}>
      <thead>
        <tr>
          <th>Поле</th>
          <th>Было</th>
          <th>Станет</th>
        </tr>
      </thead>
      <tbody>
        {diff.map((item) => (
          <tr key={item.path}>
            <td className={styles.path}>{item.path}</td>
            <td className={styles.before}>{formatValue(item.before)}</td>
            <td className={styles.after}>{formatValue(item.after)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
