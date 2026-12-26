import { useEffect, useMemo, useState } from "react";
import type { Intent } from "@/entities/intent";

const LEAVE_MS = 260;

interface Ghost {
  intent: Intent;
  index: number;
}

/**
 * Заявка, пропавшая из очереди (решение, истечение, отзыв агентом), дорисовывается на прежнем
 * месте, пока идёт анимация ухода.
 */
export function useGhosts(items: readonly Intent[]) {
  const [previous, setPrevious] = useState(items);
  const [ghosts, setGhosts] = useState<ReadonlyMap<string, Ghost>>(new Map());
  if (previous !== items) {
    const ids = new Set(items.map((i) => i.id));
    const gone = previous.flatMap((intent, index) =>
      ids.has(intent.id) ? [] : [{ intent, index }],
    );
    setPrevious(items);
    if (gone.length > 0) {
      setGhosts((prev) => new Map([...prev, ...gone.map((g) => [g.intent.id, g] as const)]));
    }
  }
  useEffect(() => {
    if (ghosts.size === 0) return;
    const timer = window.setTimeout(() => setGhosts(new Map()), LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [ghosts]);
  const rendered = useMemo(() => {
    const list = items.filter((i) => !ghosts.has(i.id));
    for (const ghost of [...ghosts.values()].sort((a, b) => a.index - b.index)) {
      list.splice(Math.min(ghost.index, list.length), 0, ghost.intent);
    }
    return list;
  }, [items, ghosts]);
  return { rendered, leaving: ghosts };
}
