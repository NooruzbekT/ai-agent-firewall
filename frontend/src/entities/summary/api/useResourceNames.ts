import { useQuery } from "@tanstack/react-query";
import { NO_NAMES, type ResourceNames } from "../model/names";
import { summaryQueries } from "./queries";

export function useResourceNames(): ResourceNames {
  useQuery(summaryQueries.summary());
  return useQuery(summaryQueries.names()).data ?? NO_NAMES;
}
