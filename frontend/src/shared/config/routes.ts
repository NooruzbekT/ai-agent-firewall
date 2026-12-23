export const routes = {
  overview: "/",
  agent: "/agent",
  run: (id: string) => `/agent/runs/${encodeURIComponent(id)}`,
  approvals: "/approvals",
  intent: (id: string) => `/intents/${encodeURIComponent(id)}`,
  operations: "/operations",
  audit: "/audit",
  policies: "/policies",
  connectors: "/connectors",
} as const;
