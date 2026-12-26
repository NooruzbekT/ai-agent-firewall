import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { dismiss, snapshot } from "@/shared/ui/toast-store";
import { server } from "./server";

// Под нагрузкой одна отрисовка занимает больше секунды по умолчанию.
configure({ asyncUtilTimeout: 5_000 });

// В jsdom нет модального режима <dialog>: достаточно атрибута open.
if (!HTMLDialogElement.prototype.showModal) {
  HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
    this.removeAttribute("open");
    this.dispatchEvent(new Event("close"));
  };
}

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  cleanup();
  for (const item of snapshot()) dismiss(item.id);
  server.resetHandlers();
});
afterAll(() => server.close());
