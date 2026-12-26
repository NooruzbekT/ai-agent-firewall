import { Fragment } from "react";
import { Link, useLocation } from "react-router";
import { routes } from "@/shared/config";
import { plural, shortId, visibleLine } from "@/shared/lib";
import styles from "./DamagedNotice.module.css";
import { Notice } from "./Notice";

const NAMED = 3;

function nameOf(id: string): string {
  return /^\d+$/.test(id) ? `№${id}` : shortId(visibleLine(id));
}

interface Props {
  /** Поле `damaged` страницы: id, у журнала — номер записи. */
  ids: readonly string[];
  /** В панели без полей. */
  inset?: boolean;
}

export function DamagedNotice({ ids, inset = false }: Props) {
  const { pathname } = useLocation();
  if (ids.length === 0) return null;
  const count = ids.length;
  const verb = plural(
    count,
    "запись в базе не читается и не показана",
    "записи в базе не читаются и не показаны",
    "записей в базе не читаются и не показаны",
  );
  const more = count > NAMED ? ` и ещё ${count - NAMED}` : "";
  return (
    <div className={inset ? styles.inset : undefined}>
      <Notice tone="caution">
        {count} {verb}:{" "}
        {ids.slice(0, NAMED).map((id, index) => (
          <Fragment key={id}>
            {index > 0 && ", "}
            <span className={styles.id}>{nameOf(id)}</span>
          </Fragment>
        ))}
        {more}.{" "}
        {pathname === routes.audit ? (
          "Проверьте журнал"
        ) : (
          <Link to={routes.audit}>Проверьте журнал</Link>
        )}
      </Notice>
    </div>
  );
}
