import { ArrowRight } from "lucide-react";
import { Fragment } from "react";
import type { Party } from "../model/action";
import styles from "./Parties.module.css";

/** Имена и ID целиком: по ним принимают решение. */
export function Parties({ parties }: { parties: readonly Party[] }) {
  return (
    <div className={styles.parties}>
      {parties.map(({ id, name }, i) => (
        <Fragment key={i}>
          {i > 0 && (
            <ArrowRight size={22} className={styles.arrow} role="img" aria-label="на счёт" />
          )}
          <div className={styles.party}>
            {name && <bdi className={styles.name}>{name}</bdi>}
            <span className={name ? styles.id : styles.idOnly}>{id}</span>
          </div>
        </Fragment>
      ))}
    </div>
  );
}
