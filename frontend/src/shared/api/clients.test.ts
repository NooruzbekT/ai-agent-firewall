import { expect, it, vi } from "vitest";
import { agent } from "./clients";

it("не следует редиректу агента", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ items: [] }));
  await agent.GET("/scenarios");
  expect((fetch.mock.calls[0]?.[0] as Request).redirect).toBe("error");
});
