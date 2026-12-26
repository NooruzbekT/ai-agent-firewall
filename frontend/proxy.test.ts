import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import {
  createServer as createHttpServer,
  request,
  type IncomingHttpHeaders,
  type Server,
} from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer, preview, type PreviewServer, type ViteDevServer } from "vite";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

type Hit = Record<"admin" | "operator" | "name", string | undefined> & { url: string };
type Reply = { status: number; cors: string | undefined; headers: IncomingHttpHeaders };

const CONFIG = join(import.meta.dirname, "vite.config.ts");
const hits: Hit[] = [];
let upstream: Server;
let outDir: string;

function portOf(server: { address(): AddressInfo | string | null } | null | undefined): number {
  return (server?.address() as AddressInfo).port;
}

function send(port: number, method: string, path: string, headers: Record<string, string>) {
  return new Promise<Reply>((resolve, reject) => {
    const req = request({ host: "127.0.0.1", port, method, path, headers }, (res) => {
      res.resume();
      res.on("end", () =>
        resolve({
          status: res.statusCode ?? 0,
          cors: res.headers["access-control-allow-origin"],
          headers: res.headers,
        }),
      );
    });
    req.on("error", reject);
    req.end();
  });
}

beforeAll(async () => {
  upstream = createHttpServer((req, res) => {
    hits.push({
      url: req.url ?? "",
      admin: req.headers["x-admin-key"] as string | undefined,
      operator: req.headers["x-operator-key"] as string | undefined,
      name: req.headers["x-operator-name"] as string | undefined,
    });
    if (req.url === "/redirect") {
      res.writeHead(307, {
        Location: "/api/admin/intents/int_1/approve",
        "Set-Cookie": "a=b",
        "Clear-Site-Data": '"*"',
        "Service-Worker-Allowed": "/",
        "WWW-Authenticate": 'Basic realm="AI Agent Firewall"',
      });
    }
    res.end("{}");
  });
  await new Promise<void>((resolve) => upstream.listen(0, "127.0.0.1", resolve));
  Object.assign(process.env, {
    DEV_GATEWAY_PORT: String(portOf(upstream)),
    DEV_AGENT_PORT: String(portOf(upstream)),
    ADMIN_API_KEY: "admin-test",
    AGENT_OPERATOR_KEY: "operator-test",
  });
  outDir = mkdtempSync(join(tmpdir(), "aff-preview-"));
  writeFileSync(join(outDir, "index.html"), "<!doctype html>");
});

afterAll(async () => {
  await new Promise((resolve) => upstream.close(resolve));
  rmSync(outDir, { recursive: true, force: true });
});

const servers: [string, () => Promise<ViteDevServer | PreviewServer>][] = [
  [
    "dev",
    async () => {
      const server = await createServer({
        configFile: CONFIG,
        mode: "development",
        logLevel: "silent",
        server: { port: 0, strictPort: false, hmr: false, watch: null },
      });
      return server.listen();
    },
  ],
  [
    "preview",
    () =>
      preview({
        configFile: CONFIG,
        mode: "production",
        logLevel: "silent",
        build: { outDir },
        preview: { port: 0 },
      }),
  ],
];

describe.each(servers)("прокси %s", (_, start) => {
  let server: ViteDevServer | PreviewServer;
  let port: number;
  const host = () => `127.0.0.1:${port}`;

  beforeAll(async () => {
    server = await start();
    port = portOf(server.httpServer);
  });
  afterAll(() => server.close());

  it("подставляет ключи только своему сервису", async () => {
    hits.length = 0;
    const same = { "sec-fetch-site": "same-origin" };
    expect((await send(port, "GET", "/api/admin/summary", same)).status).toBe(200);
    expect((await send(port, "GET", "/agent-api/runs", same)).status).toBe(200);
    expect(hits).toEqual([
      { url: "/admin/summary", admin: "admin-test", operator: undefined, name: "operator" },
      { url: "/runs", admin: undefined, operator: "operator-test", name: undefined },
    ]);
  });

  it("заменяет присланное имя оператора", async () => {
    hits.length = 0;
    await send(port, "POST", "/api/admin/intents/int_1/approve", { "x-operator-name": "other" });
    expect(hits.map((hit) => hit.name)).toEqual(["operator"]);
  });

  it.each([
    ["чужой сайт", { "sec-fetch-site": "cross-site" }],
    ["тот же сайт, другой порт", { "sec-fetch-site": "same-site" }],
    ["Origin другого порта без Sec-Fetch-Site", { origin: "http://localhost:3000" }],
    ["Origin null", { origin: "null" }],
  ])("отклоняет: %s", async (_, headers) => {
    hits.length = 0;
    for (const path of ["/api/admin/reset", "/agent-api/attack/bypass"]) {
      expect((await send(port, "POST", path, headers)).status).toBe(403);
    }
    expect(hits).toEqual([]);
  });

  it("не проксирует пути, похожие на префикс", async () => {
    hits.length = 0;
    const cross = { "sec-fetch-site": "cross-site" };
    for (const path of ["/apiadmin/reset", "/agent-apiattack/bypass", "//api/admin/reset"]) {
      await send(port, "POST", path, cross);
    }
    expect(hits).toEqual([]);
  });

  it("не отдаёт браузеру редирект и состояние origin от агента", async () => {
    const reply = await send(port, "POST", "/agent-api/redirect", {
      "sec-fetch-site": "same-origin",
    });
    expect(reply.status).toBe(307);
    for (const name of [
      "location",
      "set-cookie",
      "clear-site-data",
      "service-worker-allowed",
      "www-authenticate",
    ]) {
      expect(reply.headers).not.toHaveProperty(name);
    }
  });

  it("не отвечает на CORS чужим origin", async () => {
    const reply = await send(port, "OPTIONS", "/index.html", {
      origin: "http://localhost:3000",
      "access-control-request-method": "POST",
    });
    expect(reply.cors).toBeUndefined();
  });

  it("пускает запрос своего origin без Sec-Fetch-Site", async () => {
    hits.length = 0;
    const reply = await send(port, "POST", "/api/admin/reset", { origin: `http://${host()}` });
    expect(reply.status).toBe(200);
    expect(hits).toHaveLength(1);
  });
});
