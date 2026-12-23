import "@tanstack/react-query";

declare module "@tanstack/react-query" {
  interface Register {
    mutationMeta: { errorTitle?: string };
    queryMeta: { silent?: boolean };
  }
}
