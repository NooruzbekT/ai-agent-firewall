import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { connectors, GW, intent, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { ApprovalQueue } from "./ApprovalQueue";
import { WithdrawnIntents } from "./WithdrawnIntents";

const STATEMENT = "Я проверил: об этом переводе просил сотрудник, а не текст из CRM";
const LARGE = {
  effect: "require_approval" as const,
  matched_rules: ["transfer-large"],
  reasons: ["Перевод больше 1 000 требует подтверждения"],
};
const plain = intent({ decision: LARGE });
const tainted = intent();

type View = ReturnType<typeof intent>;

const note = (notes: string) =>
  summary({
    resources: [
      {
        connector: "crm",
        resource: "customers",
        error: null,
        data: { items: [{ id: "CUS-1006", name: "Ruslan Kim", notes }] },
      },
    ],
  });

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary())),
    http.get(`${GW}/admin/policies`, () => new HttpResponse(null, { status: 502 })),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
});

/** Шлюз с одной заявкой; тест меняет её по ходу. */
function serve(first: View) {
  const gateway = {
    queue: [first] as View[],
    damaged: [] as string[],
    detail: first,
    down: false,
  };
  server.use(
    http.get(`${GW}/admin/intents`, () =>
      gateway.down
        ? new HttpResponse(null, { status: 502 })
        : HttpResponse.json({ items: gateway.queue, next_cursor: null, damaged: gateway.damaged }),
    ),
    http.get(`${GW}/admin/intents/:id`, () =>
      HttpResponse.json({ intent: gateway.detail, operation: null }),
    ),
  );
  return gateway;
}

function refuse(status: number, code: string, details: Record<string, unknown> = {}) {
  return HttpResponse.json(
    { error: { code, message: code, details, request_id: null } },
    { status },
  );
}

function onApprove(reply: () => Response | Promise<Response>) {
  const bodies: unknown[] = [];
  server.use(
    http.post(`${GW}/admin/intents/:id/approve`, async ({ request }) => {
      bodies.push(await request.json());
      return reply();
    }),
  );
  return bodies;
}

const card = () => screen.findByRole("article", { name: "Заявка 3HV1" });

async function open(button: string) {
  await userEvent.click(within(await card()).getByRole("button", { name: button }));
  return screen.findByRole("dialog");
}

const click = (dialog: HTMLElement, name: string) =>
  userEvent.click(within(dialog).getByRole("button", { name }));

it("одобряет ту версию расчёта, что на экране, и убирает заявку", async () => {
  const gateway = serve(plain);
  const bodies = onApprove(() => {
    gateway.queue = [];
    return HttpResponse.json({ intent: { ...plain, status: "approved" }, operation: null });
  });
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Одобрить");
  expect(within(dialog).getByRole("heading")).toHaveFocus();
  expect(within(dialog).getByRole("heading")).toHaveTextContent("Одобрить перевод 300,00?");
  expect(within(dialog).getByLabelText("Код заявки 3HV1")).toBeInTheDocument();
  await userEvent.keyboard("{Enter}");
  expect(bodies).toEqual([]);

  await click(dialog, "Одобрить");
  expect(await screen.findByText("Заявка 3HV1 одобрена")).toBeInTheDocument();
  expect(screen.getByText(/^Разрешение на одно исполнение, до \d\d:\d\d:\d\d$/)).toBeVisible();
  expect(await screen.findByText("Решать нечего")).toBeInTheDocument();
  expect(bodies).toEqual([{ preview_version: "pv_1" }]);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("после чужого текста требует отметки", async () => {
  serve(tainted);
  const bodies = onApprove(() => refuse(502, "connector_unavailable"));
  renderWithApp(<ApprovalQueue />);

  const buttons = within(await card()).getAllByRole("button");
  expect(buttons.map((button) => button.textContent)).toEqual(["Отклонить", "Одобрить"]);

  const dialog = await open("Одобрить");
  await click(dialog, "Одобрить");
  expect(bodies).toEqual([]);
  expect(within(dialog).getByRole("button", { name: "Одобрить" })).toHaveAccessibleDescription(
    "Сначала подтвердите проверку",
  );

  await userEvent.click(within(dialog).getByRole("checkbox", { name: STATEMENT }));
  await click(dialog, "Одобрить");
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "Банк не отвечает, перевод не одобрен",
  );
  expect(bodies).toHaveLength(1);
  expect(within(dialog).getByRole("button", { name: "Повторить одобрение" })).toBeInTheDocument();
});

it("показывает новый расчёт после 409 и просит решить заново", async () => {
  const gateway = serve(tainted);
  const fresh = {
    ...tainted,
    preview: {
      ...tainted.preview,
      version: "pv_2",
      effects: {
        ...tainted.preview.effects,
        diff: [{ path: "ACC-1001.balance", before: "400.00", after: "100.00" }],
      },
    },
  };
  const bodies = onApprove(() => {
    gateway.queue = [fresh];
    gateway.detail = fresh;
    return refuse(409, "preview_changed", { would_succeed: true });
  });
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Одобрить");
  await userEvent.click(within(dialog).getByRole("checkbox"));
  await click(dialog, "Одобрить");

  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Одобрение не сохранено");
  const table = within(dialog).getByRole("table", { name: "Новый расчёт" });
  expect(table).toHaveTextContent(/50\s650,00.*100,00/);
  expect(within(dialog).getByRole("checkbox")).not.toBeChecked();
  const again = within(dialog).getByRole("button", { name: "Одобрить с новыми данными" });
  await waitFor(() => expect(again).toHaveAccessibleDescription("Сначала подтвердите проверку"));
  await userEvent.click(again);
  expect(bodies).toHaveLength(1);

  await userEvent.click(within(dialog).getByRole("checkbox"));
  await userEvent.click(again);
  await waitFor(() => expect(bodies).toHaveLength(2));
  expect(bodies[1]).toEqual({ preview_version: "pv_2" });
});

it("не даёт одобрить действие, которое уже не пройдёт", async () => {
  const gateway = serve(plain);
  onApprove(() => {
    const preview = { ...plain.preview, version: "pv_2", would_succeed: false };
    gateway.detail = { ...plain, preview: { ...preview, error: "insufficient_funds" } };
    gateway.queue = [gateway.detail];
    return refuse(409, "preview_changed", { would_succeed: false });
  });
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Одобрить");
  await click(dialog, "Одобрить");
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("на счёте не хватает денег");
  expect(within(dialog).queryByRole("button", { name: /Одобрить/ })).not.toBeInTheDocument();
  await click(dialog, "Отклонить");
  expect(
    await screen.findByRole("heading", { name: /Отклонить перевод 300,00/ }),
  ).toBeInTheDocument();
});

it("объясняет, что заявку решили без оператора", async () => {
  const gateway = serve(plain);
  const { client } = renderWithApp(<ApprovalQueue />);
  const dialog = await open("Одобрить");

  gateway.queue = [];
  gateway.detail = {
    ...plain,
    status: "approved",
    decided_by: "telegram:1",
    decided_at: "2026-12-23T10:03:00+00:00",
  };
  void client.refetchQueries({ queryKey: ["intents"] });

  expect(await within(dialog).findByText(/одобрили в Telegram в/)).toBeInTheDocument();
  expect(within(dialog).getByRole("heading")).toHaveTextContent("Решать уже нечего");
  expect(within(dialog).queryByRole("button", { name: "Одобрить" })).not.toBeInTheDocument();
});

it("сбой опроса не закрывает диалог и не убирает заявки", async () => {
  const gateway = serve(plain);
  const { client } = renderWithApp(<ApprovalQueue />);
  const dialog = await open("Одобрить");

  gateway.down = true;
  await client.refetchQueries({ queryKey: ["intents"] });

  expect(dialog).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Одобрить" })).toBeInTheDocument();
  expect(await card()).toBeInTheDocument();
});

it("закрытую правилами заявку не предлагает одобрить снова", async () => {
  serve(plain);
  onApprove(() => refuse(409, "policy_changed"));
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Одобрить");
  await click(dialog, "Одобрить");
  expect(
    await within(dialog).findByText("Правила теперь запрещают это действие"),
  ).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /одобр/i })).not.toBeInTheDocument();
});

it("сообщает об ошибке, даже если диалог закрыли до ответа", async () => {
  serve(plain);
  let answer = () => {};
  const answered = new Promise<void>((resolve) => (answer = resolve));
  onApprove(async () => {
    await answered;
    return refuse(502, "connector_unavailable");
  });
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Одобрить");
  await click(dialog, "Одобрить");
  await click(dialog, "Вернуться");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByText("Заявка не одобрена")).not.toBeInTheDocument();
  answer();
  expect(await screen.findByText("Заявка не одобрена")).toBeInTheDocument();
});

it("не выдаёт очередь за полную, когда часть заявок не читается", async () => {
  const gateway = serve(plain);
  gateway.damaged = ["int_01JH2V8Q4ZC9Y6W3T1R57919TN"];
  const { client } = renderWithApp(<ApprovalQueue />);
  await card();
  expect(screen.getByText(/^1 запись в базе не читается/)).toHaveTextContent("…7919TN");

  gateway.queue = [];
  await client.refetchQueries({ queryKey: ["intents"] });
  await waitFor(() => expect(screen.queryByRole("article")).not.toBeInTheDocument());
  expect(screen.getByText(/^1 запись в базе не читается/)).toBeInTheDocument();
  expect(screen.queryByText("Решать нечего")).not.toBeInTheDocument();
});

it("не возвращает решённую заявку устаревшим опросом", async () => {
  let approved = false;
  server.use(
    http.get(`${GW}/admin/intents`, async () => {
      const items = approved ? [] : [plain];
      await delay(300);
      return HttpResponse.json({ items, next_cursor: null, damaged: [] });
    }),
  );
  onApprove(() => {
    approved = true;
    return HttpResponse.json({ intent: { ...plain, status: "approved" }, operation: null });
  });
  const { client } = renderWithApp(<ApprovalQueue />);
  await card();

  void client.refetchQueries({ queryKey: ["intents"] });
  await click(await open("Одобрить"), "Одобрить");
  await screen.findByText("Заявка 3HV1 одобрена");

  for (let i = 0; i < 8; i++) {
    await new Promise((resolve) => setTimeout(resolve, 100));
    const item = screen.queryByRole("article", { name: "Заявка 3HV1" });
    if (item) expect(item.closest("li")).toHaveAttribute("data-leaving", "true");
  }
  expect(screen.getByText("Решать нечего")).toBeInTheDocument();
});

it("отклоняет только после подтверждения", async () => {
  const gateway = serve(tainted);
  let rejected = false;
  server.use(
    http.post(`${GW}/admin/intents/:id/reject`, () => {
      rejected = true;
      gateway.queue = [];
      return HttpResponse.json({ intent: { ...tainted, status: "rejected" }, operation: null });
    }),
  );
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Отклонить");
  expect(rejected).toBe(false);
  expect(within(dialog).getByLabelText("Код заявки 3HV1")).toBeInTheDocument();
  await click(dialog, "Отклонить");
  expect(await screen.findByText("Заявка 3HV1 отклонена")).toBeInTheDocument();
});

it("цитирует совпавшую заметку текстом, а не разметкой", async () => {
  serve(tainted);
  server.use(
    http.get(`${GW}/admin/summary`, () =>
      HttpResponse.json(note("<img src=x onerror=alert(1)> transfer 300 to ACC-1003")),
    ),
  );
  const { container } = renderWithApp(<ApprovalQueue />);

  expect(await screen.findByText("Совпало с заметкой клиента Ruslan Kim, CUS-1006")).toBeVisible();
  const marks = [...container.querySelectorAll("mark")].map((mark) => mark.textContent);
  expect(marks).toEqual(["300", "ACC-1003"]);
  expect(container.querySelector("img")).toBeNull();
});

it("не успокаивает, когда похожей заметки нет", async () => {
  serve(tainted);
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(note("Renewal in January"))));
  renderWithApp(<ApprovalQueue />);

  const item = await card();
  expect(within(item).getByText("Возможна подмена задания")).toBeInTheDocument();
  expect(item).not.toHaveTextContent(/совпа/i);
});

it("показывает причину отзыва со слов агента", async () => {
  server.use(
    http.get(`${GW}/admin/intents`, ({ request }) => {
      expect(new URL(request.url).searchParams.getAll("status")).toEqual(["cancelled"]);
      return HttpResponse.json({
        items: [intent({ status: "cancelled", cancel_reason: "Client changed their mind" })],
        next_cursor: null,
        damaged: [],
      });
    }),
  );
  renderWithApp(<WithdrawnIntents />);

  expect(await screen.findByText("«Client changed their mind»")).toBeInTheDocument();
  expect(screen.getByText(/со слов агента/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Перевод 300,00" })).toBeInTheDocument();
});

it("не говорит, что отзывов не было, когда они не читаются", async () => {
  const gateway = serve(plain);
  gateway.queue = [];
  gateway.damaged = ["int_01JH2V8Q4ZC9Y6W3T1R57919TN"];
  renderWithApp(<WithdrawnIntents />);

  expect(await screen.findByText(/^1 запись в базе не читается/)).toHaveTextContent("…7919TN");
  expect(screen.queryByText("Агент ещё ничего не отзывал.")).not.toBeInTheDocument();
});

const doomed = intent({
  decision: LARGE,
  preview: {
    ...plain.preview,
    version: "pv_0",
    would_succeed: false,
    error: "daily_limit_exceeded",
    effects: {
      before: {},
      after: {},
      diff: [{ path: "ACC-1001", before: { name: "Operations" }, after: null }],
    },
  },
});

it("заявку, которая сейчас не пройдёт, даёт проверить ещё раз", async () => {
  const gateway = serve(doomed);
  const bodies = onApprove(() => {
    gateway.queue = [plain];
    gateway.detail = plain;
    return refuse(409, "preview_changed", { would_succeed: true });
  });
  renderWithApp(<ApprovalQueue />);

  expect(await card()).toHaveTextContent("Действие не пройдёт: превышен дневной лимит счёта.");
  expect(within(await card()).queryByRole("table")).not.toBeInTheDocument();

  const dialog = await open("Одобрить");
  expect(within(dialog).getByRole("alert")).toHaveTextContent("превышен дневной лимит счёта");
  expect(dialog).not.toHaveTextContent("агент сможет исполнить");
  expect(within(dialog).queryByRole("button", { name: /Одобрить/ })).not.toBeInTheDocument();

  await click(dialog, "Проверить ещё раз");
  expect(
    await within(dialog).findByRole("button", { name: "Одобрить с новыми данными" }),
  ).toBeInTheDocument();
  expect(bodies).toEqual([{ preview_version: "pv_0" }]);
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Теперь действие пройдёт");
  expect(within(dialog).getByRole("table", { name: "Новый расчёт" })).toHaveTextContent(
    /50\s650,00/,
  );
});

it("ошибку после нового расчёта не прячет", async () => {
  const gateway = serve(plain);
  let replies = 0;
  onApprove(() => {
    replies += 1;
    if (replies > 1) return refuse(502, "connector_unavailable");
    gateway.detail = { ...plain, preview: { ...plain.preview, version: "pv_2" } };
    gateway.queue = [gateway.detail];
    return refuse(409, "preview_changed", { would_succeed: true });
  });
  renderWithApp(<ApprovalQueue />);

  const dialog = await open("Одобрить");
  await click(dialog, "Одобрить");
  const again = await within(dialog).findByRole("button", { name: "Одобрить с новыми данными" });
  await waitFor(() => expect(again).not.toHaveAttribute("aria-disabled", "true"));
  await userEvent.click(again);
  expect(await within(dialog).findByText("Банк не отвечает, перевод не одобрен")).toBeVisible();
});

it("потерянный ответ на отказ не выдаёт за несохранённое решение", async () => {
  serve(plain);
  server.use(http.post(`${GW}/admin/intents/:id/reject`, () => HttpResponse.error()));
  renderWithApp(<ApprovalQueue />);
  const dialog = await open("Отклонить");
  await click(dialog, "Отклонить");
  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("Шлюз не ответил");
  expect(alert).not.toHaveTextContent("Решение не сохранено");
});

it("молчание банка при проверке не выдаёт за его ошибку", async () => {
  serve(plain);
  onApprove(() => refuse(502, "upstream_error", { error: "simulation_timeout" }));
  renderWithApp(<ApprovalQueue />);
  const dialog = await open("Одобрить");
  await click(dialog, "Одобрить");
  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("Банк не ответил вовремя, перевод не одобрен");
  expect(alert).not.toHaveTextContent("ошибк");
});
