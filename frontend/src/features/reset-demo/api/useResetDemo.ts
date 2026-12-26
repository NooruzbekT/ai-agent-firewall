import { useMutation, useQueryClient } from "@tanstack/react-query";
import { gateway, systemFailure, unwrap } from "@/shared/api";
import { systemWords } from "@/shared/lib";
import { toast } from "@/shared/ui";

export function useResetDemo() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(gateway.POST("/admin/reset")),
    meta: { errorTitle: "Демо-данные не сброшены" },
    onSuccess: async (result) => {
      const failed = result.items.filter((i) => !i.ok);
      if (failed.length) {
        toast.info(
          "Сброшено не всё",
          failed
            .map(
              (i) =>
                `${systemWords(i.connector).name}: ${i.error ? systemFailure(i.error) : "ошибка"}`,
            )
            .join("; "),
        );
      } else {
        toast.success("Демо-данные сброшены", "Счета и клиенты вернулись к исходным");
      }
      await client.invalidateQueries();
    },
  });
}
