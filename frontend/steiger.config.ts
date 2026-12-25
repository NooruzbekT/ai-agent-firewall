import fsd from "@feature-sliced/steiger-plugin";
import { defineConfig } from "steiger";

export default defineConfig([
  ...fsd.configs.recommended,
  {
    // Срез с одним потребителем допустим.
    rules: { "fsd/insignificant-slice": "off" },
  },
]);
