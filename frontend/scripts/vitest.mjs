// Git Bash отдаёт cwd как c:\…, и vitest грузит свой модуль второй раз под другим путём
// («failed to find the runner»): приводим cwd к настоящему регистру до запуска CLI.
import { realpathSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

process.chdir(realpathSync.native(process.cwd()));
await import(pathToFileURL(join(process.cwd(), "node_modules", "vitest", "vitest.mjs")).href);
