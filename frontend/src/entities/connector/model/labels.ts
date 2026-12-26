import { lookup, systemWords } from "@/shared/lib";
import type { ChaosMode, Reversibility, Simulation } from "./types";

const CHAOS: Record<ChaosMode, string> = {
  none: "Без сбоев",
  error_500: "Отвечает ошибкой",
  timeout: "Не отвечает",
  slow: "Отвечает медленно",
  fail_compensation: "Не даёт откатить",
};

export const CHAOS_MODES = Object.keys(CHAOS) as ChaosMode[];

export function chaosLabel(mode: string): string {
  return lookup(CHAOS, mode) ?? mode;
}

const SIMULATION: Record<Exclude<Simulation, "native">, string> = {
  snapshot: "Шлюз считает по снимку данных",
  none: "Заранее не проверить",
};

export function simulationLabel(value: string, connector: string): string {
  if (value === "native") {
    const system = systemWords(connector);
    return `${system.name} считает ${system.itself}, ничего не меняя`;
  }
  return lookup(SIMULATION, value) ?? value;
}

export function reversibilityLabel(value: Reversibility): string {
  return value === "compensatable" ? "Можно откатить" : "Откатить нельзя";
}
