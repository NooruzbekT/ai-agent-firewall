import { describe, expect, it } from "vitest";
import { ApiError, errorTitle, toApiError } from "./errors";
import { unwrap } from "./request";

describe("toApiError", () => {
  it("reads the service error body", () => {
    const error = toApiError(409, {
      error: {
        code: "invalid_state",
        message: "Intent is not pending",
        details: { a: 1 },
        request_id: "r",
      },
    });
    expect([error.status, error.code, error.message, error.requestId]).toEqual([
      409,
      "invalid_state",
      "Intent is not pending",
      "r",
    ]);
    expect(error.details).toEqual({ a: 1 });
    expect(errorTitle(error)).toBe("Действие уже недоступно");
  });

  it("treats a foreign 5xx body as an unavailable service", () => {
    expect(toApiError(500, "proxy error").code).toBe("service_unavailable");
    expect(toApiError(403, undefined).code).toBe("forbidden");
    expect(toApiError(418, undefined).code).toBe("http_418");
  });

  it("shows an unknown code instead of guessing", () => {
    expect(errorTitle(new ApiError(400, "something_new", "Raw message"))).toBe(
      "Код ошибки: something_new",
    );
    expect(errorTitle(new ApiError(400, "constructor", ""))).toBe("Код ошибки: constructor");
    expect(errorTitle(new Error("x"))).toBe("Неожиданная ошибка");
  });
});

describe("unwrap", () => {
  it("turns a failed fetch into network_error", async () => {
    await expect(unwrap(Promise.reject(new TypeError("fetch failed")))).rejects.toMatchObject({
      code: "network_error",
      status: 0,
    });
  });

  it("returns data for ok responses and throws for others", async () => {
    const ok = { data: { x: 1 }, response: new Response(null, { status: 200 }) };
    await expect(unwrap(Promise.resolve(ok))).resolves.toEqual({ x: 1 });
    const failed = { error: "boom", response: new Response(null, { status: 503 }) };
    await expect(unwrap(Promise.resolve(failed))).rejects.toBeInstanceOf(ApiError);
  });
});
