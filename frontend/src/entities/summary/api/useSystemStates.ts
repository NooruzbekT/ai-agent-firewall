import { useQuery } from "@tanstack/react-query";
import { connectorState, type SystemState } from "../model/system-state";
import { summaryQueries } from "./queries";

/** Состояние банка и CRM берётся только отсюда: иначе экраны с разным опросом спорят. */
export function useSystemStates(): (connector: string) => SystemState {
  const { data, isPending, isError } = useQuery(summaryQueries.summary());
  return (connector) => {
    if (isPending) return { text: "проверяем", failed: false, refuses: false };
    const state = isError || !data ? null : connectorState(data.resources, connector);
    return state ?? { text: "неизвестно", failed: false, refuses: false };
  };
}
