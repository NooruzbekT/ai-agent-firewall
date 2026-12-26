import { systemFailure } from "@/shared/api";
import type { Intent } from "./types";

export function refusalText({ would_succeed, error }: Intent["preview"]): string | null {
  if (would_succeed) return null;
  return `Действие не пройдёт: ${error ? systemFailure(error) : "система откажет"}.`;
}
