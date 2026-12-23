import { CHAOS_MODES, chaosLabel, type Connector } from "@/entities/connector";
import { Field, Select } from "@/shared/ui";
import { useSetChaos } from "../api/useSetChaos";

export function ChaosSelect({ connector }: { connector: Connector }) {
  const setChaos = useSetChaos();
  const current = setChaos.isPending ? setChaos.variables.mode : (connector.chaos_mode ?? "none");
  return (
    <Field label="Режим сбоя">
      {(id) => (
        <Select
          id={id}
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
      )}
    </Field>
  );
}
