import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError } from "@/shared/api";
import { toast } from "@/shared/ui";

function retryable(failures: number, error: unknown): boolean {
  // 4xx — ответ сервиса, повтор его не изменит.
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failures < 1;
}

function createQueryCache(): QueryCache {
  const failures = new WeakMap<object, Error>();
  const cache = new QueryCache({
    // Ошибку чтения показывает сам экран: опрос повторял бы сообщение каждые две секунды.
    onError: (error, query) => {
      failures.set(query, error);
      console.error(query.queryKey, error);
    },
    onSuccess: (_data, query) => failures.delete(query),
  });
  // Повторный запрос без данных сбрасывает ошибку в pending: экран при сбое мигал бы загрузкой.
  cache.subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "fetch") return;
    const error = failures.get(event.query);
    if (error && event.query.state.status === "pending") {
      event.query.setState({ status: "error", error });
    }
  });
  return cache;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: createQueryCache(),
    mutationCache: new MutationCache({
      onError: (error, _vars, _ctx, mutation) => {
        console.error(error);
        if (!mutation.meta?.silent) toast.error(error, mutation.meta?.errorTitle);
      },
    }),
    defaultOptions: {
      // Сервер на localhost, а по умолчанию без интернета запросы ждали бы сети.
      queries: { staleTime: 1_000, retry: retryable, networkMode: "always" },
      mutations: { retry: false, networkMode: "always" },
    },
  });
}
