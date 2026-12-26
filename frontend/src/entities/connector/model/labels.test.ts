import { expect, it } from "vitest";
import { simulationLabel } from "./labels";

it("называет систему, которая считает последствия сама", () => {
  expect(simulationLabel("native", "bank")).toBe("Банк считает сам, ничего не меняя");
  expect(simulationLabel("native", "crm")).toBe("CRM считает сама, ничего не меняя");
  expect(simulationLabel("snapshot", "crm")).toBe("Шлюз считает по снимку данных");
});
