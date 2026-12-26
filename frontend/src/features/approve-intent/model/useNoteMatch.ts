import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { customersOf, matchCustomerNote, type NoteMatch } from "@/entities/customer";
import type { Intent } from "@/entities/intent";
import { summaryQueries } from "@/entities/summary";

export function useNoteMatch({ params }: Pick<Intent, "params">): NoteMatch | null {
  const { data } = useQuery(summaryQueries.summary());
  return useMemo(
    () => matchCustomerNote(customersOf(data?.resources ?? [])?.items ?? [], params),
    [data, params],
  );
}
