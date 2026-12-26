import { useId } from "react";
import { CHAOS_MODES, chaosLabel, type Connector } from "@/entities/connector";
import { Select } from "@/shared/ui";
import { useSetChaos } from "../api/useSetChaos";
import styles from "./ChaosSelect.module.css";

export function ChaosSelect({ connector }: { connector: Connector }) {
  const id = useId();
  const setChaos = useSetChaos();
  const current = setChaos.isPending ? setChaos.variables.mode : (connector.chaos_mode ?? "none");
  return (
    <div className={styles.field}>
      <label htmlFor={id}>Включить сбой</label>
      <Select
        id={id}
        className={styles.select}
        value={current}
        disabled={setChaos.isPending || connector.chaos_mode === null}
        onChange={(event) => {
          const mode = CHAOS_MODES.find((m) => m === event.target.value);
          if (mode) setChaos.mutate({ connector: connector.name, mode });
        }}
      >
        {CHAOS_MODES.map((mode) => (
          <option key={mode} value={mode}>
            {chaosLabel(mode)}
          </option>
        ))}
      </Select>
    </div>
  );
}
