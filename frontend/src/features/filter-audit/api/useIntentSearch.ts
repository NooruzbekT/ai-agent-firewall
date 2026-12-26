import { useQueryClient } from "@tanstack/react-query";
import { intentQueries } from "@/entities/intent";
import { matchesIntent } from "../model/search";

export const SEARCH_DEPTH = 200;

/** Журнал ищет только по полному ID: код и хвост ID сначала находят заявку. */
export function useIntentSearch(): (needle: string) => Promise<string | null> {
  const client = useQueryClient();
  return async (needle) => {
    const page = await client.fetchQuery({
      ...intentQueries.list({ limit: SEARCH_DEPTH }),
      staleTime: 0,
    });
    return page.items.find((intent) => matchesIntent(intent, needle))?.id ?? null;
  };
}
