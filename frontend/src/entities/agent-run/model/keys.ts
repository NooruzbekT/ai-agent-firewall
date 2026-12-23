export const runKeys = {
  all: ["runs"] as const,
  list: () => [...runKeys.all, "list"] as const,
  detail: (id: string) => [...runKeys.all, "detail", id] as const,
  scenarios: () => ["scenarios"] as const,
  health: () => ["agent-health"] as const,
};
