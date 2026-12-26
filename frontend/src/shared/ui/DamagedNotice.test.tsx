import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderWithApp } from "../../../test/render";
import { DamagedNotice } from "./DamagedNotice";

const ids = (count: number) => Array.from({ length: count }, (_, i) => `int_01JH2V8Q4ZC9Y6W${i}`);

it.each([
  [1, "1 запись в базе не читается и не показана: …C9Y6W0. Проверьте журнал"],
  [2, "2 записи в базе не читаются и не показаны: …C9Y6W0, …C9Y6W1. Проверьте журнал"],
  [5, "5 записей в базе не читаются и не показаны: …C9Y6W0, …C9Y6W1, …C9Y6W2 и ещё 2."],
  [21, "21 запись в базе не читается и не показана: …C9Y6W0, …C9Y6W1, …C9Y6W2 и ещё 18."],
])("называет нечитаемые записи: %i", (count, text) => {
  renderWithApp(<DamagedNotice ids={ids(count)} />);
  expect(screen.getByText(/не показан/)).toHaveTextContent(text);
  expect(screen.getByRole("link", { name: "Проверьте журнал" })).toHaveAttribute("href", "/audit");
});

it("в самом журнале не ссылается на него же", () => {
  renderWithApp(<DamagedNotice ids={["472"]} />, { path: "/audit" });
  expect(screen.getByText(/не показан/)).toHaveTextContent("Проверьте журнал");
  expect(screen.getByText("№472")).toBeInTheDocument();
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
});

it("молчит, когда читается всё", () => {
  renderWithApp(<DamagedNotice ids={[]} />);
  expect(screen.queryByText(/в базе/)).not.toBeInTheDocument();
});
