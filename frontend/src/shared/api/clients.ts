import createClient from "openapi-fetch";
import type { paths as AgentPaths, components as AgentComponents } from "./agent/schema";
import type { paths as GatewayPaths, components as GatewayComponents } from "./gateway/schema";

// Ключи подставляет прокси (Vite в разработке, nginx в Docker): в браузер они не попадают.
// Абсолютный адрес: Request вне браузера (тесты) не разбирает относительный путь.
const origin = globalThis.location?.origin ?? "";
// fetch берётся при каждом запросе, а не при импорте: так его перехватывает MSW в тестах.
const fetch = (request: Request) => globalThis.fetch(request);

export const gateway = createClient<GatewayPaths>({ baseUrl: `${origin}/api`, fetch });
export const agent = createClient<AgentPaths>({
  baseUrl: `${origin}/agent-api`,
  fetch,
  // Второй слой к прокси: редирект агента на /api/ ушёл бы с правами оператора.
  redirect: "error",
});

export type GatewaySchema = GatewayComponents["schemas"];
export type AgentSchema = AgentComponents["schemas"];
