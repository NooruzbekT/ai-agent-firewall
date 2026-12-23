import { useEffect, useState } from "react";
import { FRESH_MS } from "@/shared/config";

export function useNow(stepMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), stepMs);
    return () => window.clearInterval(timer);
  }, [stepMs]);
  return now;
}

/** Время открытия страницы: строки старше него не подсвечиваются при первой загрузке. */
export function useMountedAt(): number {
  const [at] = useState(() => Date.now());
  return at;
}

export function isFresh(iso: string | null | undefined, now: number, since: number): boolean {
  if (!iso) return false;
  const at = Date.parse(iso);
  return at > since && now - at < FRESH_MS;
}

export function secondsLeft(iso: string | null | undefined, now: number): number | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  return Number.isNaN(at) ? null : Math.max(0, Math.round((at - now) / 1000));
}
