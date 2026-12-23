import type { OperationFilter } from "./types";

export const operationKeys = {
  all: ["operations"] as const,
  lists: () => [...operationKeys.all, "list"] as const,
  list: (filter: OperationFilter) => [...operationKeys.lists(), filter] as const,
};
