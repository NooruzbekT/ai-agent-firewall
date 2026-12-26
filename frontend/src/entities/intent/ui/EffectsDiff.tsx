import type { ChangeRow, RecalculatedRow, RollbackRow } from "../model/changes";
import styles from "./EffectsDiff.module.css";

function Head({ columns }: { columns: readonly string[] }) {
  return (
    <thead>
      <tr>
        {columns.map((column) => (
          <th key={column} scope="col">
            {column}
          </th>
        ))}
      </tr>
    </thead>
  );
}

interface ChangesProps {
  rows: readonly ChangeRow[];
  title: string;
  label?: string;
  heads?: readonly [before: string, after: string];
}

export function ChangesTable({
  rows,
  title,
  label = title,
  heads = ["Сейчас", "Станет"],
}: ChangesProps) {
  const numeric = rows.some((row) => row.delta !== null);
  return (
    <table className={styles.table} aria-label={label}>
      <Head columns={[title, ...heads, ...(numeric ? ["Разница"] : [])]} />
      <tbody>
        {rows.map((row) => (
          <tr key={row.path}>
            <th scope="row">{row.label}</th>
            <td className={styles.was}>{row.before}</td>
            <td className={styles.now}>{row.after}</td>
            {numeric && <td className={styles.number}>{row.delta ?? ""}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function RollbackTable({ rows }: { rows: readonly RollbackRow[] }) {
  return (
    <table className={styles.table} aria-label="Что изменилось">
      <Head columns={["", "До операции", "После операции", "После отката"]} />
      <tbody>
        {rows.map((row) => (
          <tr key={row.path}>
            <th scope="row">{row.label}</th>
            <td className={styles.was}>{row.before}</td>
            <td className={row.after === null ? styles.was : styles.now}>
              {row.after ?? "нет данных"}
            </td>
            <td className={row.restored === null ? styles.was : styles.restored}>
              {row.restored ?? "нет данных"}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function RecalculatedTable({ rows }: { rows: readonly RecalculatedRow[] }) {
  return (
    <table className={styles.table} aria-label="Новый расчёт">
      <Head columns={["Станет", "Было в расчёте", "Новый расчёт"]} />
      <tbody>
        {rows.map((row) => (
          <tr key={row.path}>
            <th scope="row">{row.label}</th>
            <td className={styles.was}>{row.shown}</td>
            <td className={styles.now}>{row.now}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
