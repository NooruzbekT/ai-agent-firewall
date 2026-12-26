import "@tanstack/react-query";

declare module "@tanstack/react-query" {
  interface Register {
    /** `silent` — ошибку показывает сам экран или диалог, а не всплывающее сообщение. */
    mutationMeta: { errorTitle?: string; silent?: boolean };
  }
}
