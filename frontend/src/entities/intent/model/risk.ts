import { formatAmount, lookup, riskWord, visibleLine } from "@/shared/lib";
import { columnLabel } from "./fields";
import type { Intent } from "./types";

const FACTORS: Record<string, string> = {
  "counterparty not seen before": "получателю ещё не переводили",
  "action is irreversible": "отменить нельзя",
  "no simulation available": "результат нельзя проверить заранее",
  "simulation predicts failure": "проверка предсказывает отказ",
  "shadow execution failed": "предварительная проверка не удалась",
};
const SHARE = /^amount is (\d+)% of source balance$/;
const ABOVE = /^amount above (\d+)$/;
const PERSONAL = /^personal data requested: (.+)$/;

function factorText(factor: string): string {
  const share = SHARE.exec(factor)?.[1];
  if (share) return share === "100" ? "весь остаток счёта" : `${share}\u00a0% остатка счёта`;
  const above = ABOVE.exec(factor)?.[1];
  if (above) return `сумма больше ${formatAmount(above)}`;
  const personal = PERSONAL.exec(factor)?.[1];
  if (personal) return `личные данные: ${personal.split(/,\s*/).map(columnLabel).join(", ")}`;
  return lookup(FACTORS, factor) ?? visibleLine(factor);
}

/** Порог 1 000 рядом с порогом 5 000 ничего не добавляет: остаётся больший. */
function withoutLowerThresholds(factors: readonly string[]): string[] {
  const top = Math.max(...factors.map((f) => Number(ABOVE.exec(f)?.[1] ?? 0)));
  return factors.filter((f) => !ABOVE.test(f) || Number(ABOVE.exec(f)?.[1]) === top);
}

/** «низкий, 18 из 100: 7 % остатка счёта, сумма больше 1 000». */
export function riskText({ level, score, factors }: Intent["risk"]): string {
  const head = score === null ? riskWord(level) : `${riskWord(level)}, ${score} из 100`;
  const texts = withoutLowerThresholds(factors).map(factorText);
  return texts.length > 0 ? `${head}: ${texts.join(", ")}` : head;
}

export function isHighRisk(level: string): boolean {
  return level === "high" || level === "critical";
}
