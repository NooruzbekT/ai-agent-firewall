import { useMutation, useQueryClient } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useResetDemo() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(gateway.POST("/admin/reset")),
    meta: { errorTitle: "Сброс демо не выполнен" },
    onSuccess: async (result) => {
      const failed = result.items.filter((i) => !i.ok);
      if (failed.length) {
        toast.info(
          "Сброшено не всё",
          failed.map((i) => `${i.connector}: ${i.error ?? "ошибка"}`).join("; "),
        );
      } else {
        toast.success("Демо-данные сброшены", "Счета и клиенты вернулись к исходным");
      }
      await client.invalidateQueries();
    },
  });
}
