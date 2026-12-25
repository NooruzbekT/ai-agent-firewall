/// <reference types="vitest/config" />
import type { IncomingMessage } from "node:http";
import { fileURLToPath, URL } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Connect, type Plugin, type ProxyOptions } from "vite";

const ROOT = fileURLToPath(new URL("..", import.meta.url));

function crossSite(req: IncomingMessage): boolean {
  const site = req.headers["sec-fetch-site"];
  if (site && site !== "same-origin") return true;
  const origin = req.headers.origin;
  if (!origin) return false;
  try {
    return new URL(origin).host !== req.headers.host;
  } catch {
    return true;
  }
}

// Прокси сам подставляет ключи, поэтому чужая страница в браузере оператора не должна до него
// дотягиваться. Пути защиты — те же ключи, по которым Vite выбирает прокси (иначе `/apiadmin/…`
// проходил мимо проверки, а прокси отдавал его в `/admin/…`).
function sameOriginOnly(proxy: Record<string, ProxyOptions>): Plugin {
  const routes = Object.keys(proxy).map((key) => new RegExp(key));
  const guard: Connect.NextHandleFunction = (req, res, next) => {
    if (routes.some((route) => route.test(req.url ?? "")) && crossSite(req)) {
      res.statusCode = 403;
      res.end();
      return;
    }
    next();
  };
  return {
    name: "aff-same-origin-proxy",
    configureServer: (server) => void server.middlewares.use(guard),
    configurePreviewServer: (server) => void server.middlewares.use(guard),
  };
}

// Ответы агента недоверенные: 307 на /api/ браузер повторил бы как свой запрос, а прокси добавил бы
// ключ администратора. Состояние origin (cookie, service worker) агенту тоже не менять, а в окно
// входа по его WWW-Authenticate оператор ввёл бы пароль, и браузер отдал бы его агенту.
const UNTRUSTED_HEADERS = [
  "location",
  "set-cookie",
  "clear-site-data",
  "service-worker-allowed",
  "www-authenticate",
];

function port(value: string | undefined, fallback: number): number {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback;
}

export default defineConfig(({ command, mode }) => {
  // Ключи и порты — из корневого .env (оболочка главнее); без префикса VITE_ в бандл не попадают.
  const env = loadEnv(mode, ROOT, "");
  const adminKey = env.ADMIN_API_KEY ?? "";
  const operatorKey = env.AGENT_OPERATOR_KEY ?? "";
  // Сборке для Docker ключи не нужны: их подставляет nginx.
  if (command === "serve" && mode !== "test" && (!adminKey || !operatorKey)) {
    console.warn("ADMIN_API_KEY or AGENT_OPERATOR_KEY is not set in .env: the API will answer 401");
  }
  const proxy: Record<string, ProxyOptions> = {
    "^/api/": {
      target: `http://127.0.0.1:${port(env.DEV_GATEWAY_PORT, 8000)}`,
      rewrite: (path) => path.replace(/^\/api/, ""),
      headers: { "X-Admin-Key": adminKey },
    },
    "^/agent-api/": {
      target: `http://127.0.0.1:${port(env.DEV_AGENT_PORT, 8100)}`,
      rewrite: (path) => path.replace(/^\/agent-api/, ""),
      headers: { "X-Operator-Key": operatorKey },
      configure: (server) =>
        void server.on("proxyRes", (res) => {
          for (const name of UNTRUSTED_HEADERS) delete res.headers[name];
        }),
    },
  };

  return {
    plugins: [react(), sameOriginOnly(proxy)],
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    server: {
      host: "127.0.0.1",
      port: port(env.DEV_WEB_PORT, 5173),
      strictPort: true,
      cors: false,
      proxy,
    },
    preview: { host: "127.0.0.1", cors: false, proxy },
    test: {
      css: false,
      restoreMocks: true,
      projects: [
        {
          extends: true,
          test: {
            name: "ui",
            include: ["src/**/*.test.{ts,tsx}"],
            environment: "jsdom",
            setupFiles: ["./test/setup.ts"],
          },
        },
        {
          extends: true,
          test: { name: "proxy", include: ["proxy.test.ts"], environment: "node" },
        },
      ],
    },
  };
});
