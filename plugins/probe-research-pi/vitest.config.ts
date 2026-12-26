import { defineConfig } from "vitest/config";

/** `make queue-check` sets it: tests take longer on a machine other work shares. */
const timeFactor = Number(process.env.TEST_TIME_FACTOR ?? 1);

export default defineConfig({
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts"],
    // Every file starts with a throwaway HOME and no Probe credentials.
    setupFiles: ["tests/setup.ts"],
    testTimeout: 5_000 * timeFactor,
    hookTimeout: 10_000 * timeFactor,
  },
});
