import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import type { GatewaySchema } from "@/shared/api";
import { GW, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { useAuditCheck } from "../model/useAuditCheck";
import { AuditCheck } from "./AuditCheck";
import { AuditProblem } from "./AuditProblem";

function Check() {
  const check = useAuditCheck();
  return (
    <>
      <AuditCheck check={check} />
      <AuditProblem check={check} />
    </>
  );
}

function show(state: Partial<GatewaySchema["SummaryView"]>) {
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary(state))));
  renderWithApp(<Check />);
}

const broken: GatewaySchema["AuditVerifyView"] = {
  valid: false,
  checked: 9,
  broken_at: null,
  anchor_mismatch: false,
  state_checked: 3,
  state_mismatches: [{ intent_id: "int_1", reason: "params_changed" }],
};

it("не выдаёт беглую проверку за полную", async () => {
  show({ audit_verified_at: null });
  expect(await screen.findByText(/Полной проверки после запуска ещё не было/)).toBeInTheDocument();
});

it("называет расхождение, найденное фоновой проверкой", async () => {
  show({ audit_valid: false, audit_problem: "anchor" });
  expect(await screen.findByText(/Конец журнала не совпал/)).toBeInTheDocument();
});

it("перечисляет заявки, которые разошлись с журналом", async () => {
  show({ audit_valid: false, audit_problem: "state" });
  server.use(http.get(`${GW}/admin/audit/verify`, () => HttpResponse.json(broken)));
  await screen.findByText("Заявки расходятся с журналом");
  await userEvent.click(screen.getByRole("button", { name: "Проверить сейчас" }));

  expect(await screen.findByText("Заявки расходятся с журналом: 1")).toBeInTheDocument();
  const [item] = screen.getAllByRole("listitem");
  expect(within(item!).getByRole("link", { name: "int_1" })).toHaveAttribute(
    "href",
    "/intents/int_1",
  );
});

it("показывает номер повреждённой записи", async () => {
  show({ audit_valid: false, audit_problem: "chain" });
  server.use(
    http.get(`${GW}/admin/audit/verify`, () =>
      HttpResponse.json({ ...broken, broken_at: 118, state_mismatches: [] }),
    ),
  );
  await userEvent.click(await screen.findByRole("button", { name: "Проверить сейчас" }));
  expect(await screen.findByText("Запись №118 изменена или удалена")).toBeInTheDocument();
});

it("сорвавшуюся проверку не выдаёт за изменённую запись", async () => {
  show({ audit_valid: false, audit_problem: "not_confirmed" });
  expect(await screen.findByText("Целостность журнала не подтверждена")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Проверка не завершилась");
  expect(document.body).not.toHaveTextContent(/повреждён|изменена или удалена/);
});
