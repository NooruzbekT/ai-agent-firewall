import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError } from "@/shared/api";
import { toast } from "@/shared/ui";

function retryable(failures: number, error: unknown): boolean {
  // 4xx — ответ сервиса, повтор его не изменит.
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failures < 1;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => {
        if (!query.meta?.silent) toast.error(error);
      },
    }),
    mutationCache: new MutationCache({
      onError: (error, _vars, _ctx, mutation) => toast.error(error, mutation.meta?.errorTitle),
    }),
    defaultOptions: {
      // Дашборд на localhost: без интернета запросы идут, а не ждут сети молча.
      queries: { staleTime: 1_000, retry: retryable, networkMode: "always" },
      mutations: { retry: false, networkMode: "always" },
    },
  });
}
