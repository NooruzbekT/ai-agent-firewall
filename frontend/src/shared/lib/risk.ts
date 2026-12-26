import { lookup } from "./dictionary";
import { visibleLine } from "./text";

const LEVELS: Record<string, string> = {
  low: "низкий",
  medium: "средний",
  high: "высокий",
  critical: "критический",
};

export function riskWord(level: string): string {
  return lookup(LEVELS, level) ?? visibleLine(level);
}
