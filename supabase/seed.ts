import { spawnSync } from "node:child_process";
import path from "node:path";
import { envHelpLines, parseEnvFlag } from "../scripts/parse-env";

function main() {
  const args = process.argv.slice(2).filter((a) => a !== "--");

  if (args.includes("--help") || args.includes("-h")) {
    console.error(envHelpLines("seed", ["local"]));
    process.exit(0);
  }

  parseEnvFlag(args, {
    allow: ["local"],
    defaultEnv: "local",
  });

  const scriptPath = path.join(__dirname, "seed-local.ts");
  const result = spawnSync("npx", ["tsx", scriptPath], {
    stdio: "inherit",
    shell: true,
  });
  process.exit(result.status ?? 1);
}

main();
