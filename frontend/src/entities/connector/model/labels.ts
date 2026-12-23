import type { ChaosMode, Reversibility, Simulation } from "./types";

const CHAOS: Record<ChaosMode, string> = {
  none: "Без сбоев",
  error_500: "Ответ 500",
  timeout: "Таймаут",
  slow: "Медленные ответы",
  fail_compensation: "Сбой отката",
};

export const CHAOS_MODES = Object.keys(CHAOS) as ChaosMode[];

export function chaosLabel(mode: ChaosMode): string {
  return CHAOS[mode];
}

const SIMULATION: Record<Simulation, string> = {
  native: "Dry-run целевой системы",
  snapshot: "Снимок и расчёт",
  none: "Без симуляции",
};

export function simulationLabel(value: Simulation): string {
  return SIMULATION[value];
}

export function reversibilityLabel(value: Reversibility): string {
  return value === "compensatable" ? "Откатываемое" : "Необратимое";
}
