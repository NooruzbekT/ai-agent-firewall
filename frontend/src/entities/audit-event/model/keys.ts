import type { AuditFilter } from "./types";

export const auditKeys = {
  all: ["audit"] as const,
  lists: () => [...auditKeys.all, "list"] as const,
  list: (filter: AuditFilter) => [...auditKeys.lists(), filter] as const,
  verify: () => [...auditKeys.all, "verify"] as const,
};
