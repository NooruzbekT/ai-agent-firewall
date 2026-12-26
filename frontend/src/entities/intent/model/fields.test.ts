import { expect, it } from "vitest";
import { fieldValue } from "./fields";

it("удаление в расчёте не обещает будущего: его же показывают после исполнения", () => {
  expect(fieldValue("deleted_at", "<execution time>")).toBe("удалён");
});
