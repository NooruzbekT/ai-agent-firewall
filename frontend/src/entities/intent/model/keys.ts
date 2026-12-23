import type { IntentFilter } from "./types";

export const intentKeys = {
  all: ["intents"] as const,
  lists: () => [...intentKeys.all, "list"] as const,
  list: (filter: IntentFilter) => [...intentKeys.lists(), filter] as const,
  details: () => [...intentKeys.all, "detail"] as const,
  detail: (id: string) => [...intentKeys.details(), id] as const,
};
