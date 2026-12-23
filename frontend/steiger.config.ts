import fsd from "@feature-sliced/steiger-plugin";
import { defineConfig } from "steiger";

export default defineConfig([
  ...fsd.configs.recommended,
  {
    // Срезы закреплены в SPEC §11.3: срез с одним потребителем допустим.
    rules: { "fsd/insignificant-slice": "off" },
  },
]);
