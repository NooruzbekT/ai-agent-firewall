import { useQuery } from "@tanstack/react-query";
import type { Intent } from "../model/types";
import { intentQueries } from "./queries";

interface OpenIntent {
  /** Последнее известное состояние; null — заявка ещё не нашлась. */
  latest: Intent | null;
  /** Заявки нет в очереди; true и до ответа на отдельный запрос. */
  settled: boolean;
  error: unknown;
}

/**
 * Пропавшая из очереди заявка запрашивается отдельно: её могли решить, отозвать или вытеснить
 * более новыми.
 */
export function useOpenIntent(id: string, current: Intent | null): OpenIntent {
  const waits = current?.status === "pending_approval";
  const detail = useQuery({ ...intentQueries.detail(id), enabled: !waits });
  if (waits) return { latest: current, settled: false, error: null };
  const latest = detail.data?.intent ?? null;
  return {
    latest,
    settled: latest?.status !== "pending_approval",
    error: latest ? null : detail.error,
  };
}
