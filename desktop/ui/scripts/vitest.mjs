// Runs Vitest from a working directory whose drive letter is upper case.
// On Windows a shell may start in "c:\..." while Node resolves modules to "C:\...";
// Vitest then loads two copies of itself and fails with "failed to find the runner".
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const upperDrive = (path) =>
  process.platform === "win32" ? path.replace(/^[a-z]:/, (drive) => drive.toUpperCase()) : path;
const cwd = upperDrive(process.cwd());
const cli = upperDrive(
  fileURLToPath(new URL("../node_modules/vitest/vitest.mjs", import.meta.url)),
);
const result = spawnSync(process.execPath, [cli, ...process.argv.slice(2)], {
  cwd,
  stdio: "inherit",
});
process.exit(result.status ?? 1);
