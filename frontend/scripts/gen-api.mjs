// Типы API из OpenAPI самих приложений (scripts/openapi.py): стенд для генерации не нужен.
import { spawnSync } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const backend = resolve(frontend, "..", "backend");

function python() {
  if (process.env.AFF_PYTHON) return process.env.AFF_PYTHON;
  const candidates = [
    join(backend, ".venv", "Scripts", "python.exe"),
    join(backend, ".venv", "bin", "python"),
  ];
  const found = candidates.find((path) => existsSync(path));
  if (!found) throw new Error("backend/.venv not found: run `make install` or set AFF_PYTHON");
  return found;
}

const dump = spawnSync(python(), [join("..", "scripts", "openapi.py")], {
  cwd: backend,
  env: { ...process.env, PYTHONIOENCODING: "utf-8" },
  encoding: "utf8",
  maxBuffer: 64 * 1024 * 1024,
  stdio: ["ignore", "pipe", "inherit"],
});
if (dump.status !== 0) process.exit(dump.status ?? 1);

const documents = JSON.parse(dump.stdout);
for (const name of ["gateway", "agent"]) {
  const target = join(frontend, "src", "shared", "api", name, "schema.d.ts");
  writeFileSync(target, astToString(await openapiTS(documents[name])));
  console.log(`  ${name.padEnd(8)} ${target}`);
}
