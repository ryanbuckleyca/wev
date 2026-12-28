import { spawnSync } from "node:child_process";
import path from "node:path";
import fs from "node:fs";

import { fileURLToPath } from "node:url";

const SCRAPER_DIR = path.dirname(fileURLToPath(import.meta.url));

function execVerbose(cmd: string, args: string[] = []) {
  const result = spawnSync(cmd, args, { stdio: "inherit", cwd: SCRAPER_DIR });
  if (result.status !== 0) {
    process.exit(result.status ?? 1);
  }
}

// Pick a Python for venv creation (wev-scraper requires-python: 3.10–3.12 in pyproject.toml).
// Order matches the Makefile: prefer 3.11, then 3.12, then 3.10 — 3.11 is the safest default
// on Intel macOS for torch/transformers wheels; 3.12 is fine on most platforms (see repo README).
// Override with PYTHON_BIN=… to force a specific interpreter.
function pickPythonInterpreter(): string {
  if (process.env.PYTHON_BIN) return process.env.PYTHON_BIN;
  const candidates =
    process.platform === "win32"
      ? ["python"]
      : ["python3.11", "python3.12", "python3.10", "python3"];
  for (const candidate of candidates) {
    const probe = spawnSync(candidate, ["--version"], { stdio: "ignore" });
    if (probe.status === 0) return candidate;
  }
  return process.platform === "win32" ? "python" : "python3";
}

async function main() {
  const scraperRootDir = path.resolve(__dirname);
  process.chdir(scraperRootDir);

  const isWindows = process.platform === "win32";
  const pythonCmdName = isWindows ? "python" : "python3";
  const venvBinDir = isWindows
    ? path.join("venv", "Scripts")
    : path.join("venv", "bin");

  const venvPythonCmd = path.join(venvBinDir, pythonCmdName);
  const venvPipCmd = path.join(venvBinDir, "pip");
  const venvPlaywrightCmd = path.join(venvBinDir, "playwright");

  if (!fs.existsSync("venv")) {
    const interpreter = pickPythonInterpreter();
    console.log(
      `▶ Rebuilding Python Virtual Environment with ${interpreter}...`,
    );
    execVerbose(interpreter, ["-m", "venv", "venv"]);
  }

  const args = process.argv.slice(2);
  const task = args[0];
  const scriptArgs = args.slice(1).filter((a) => a !== "--");
  const envIndex = scriptArgs.indexOf("--env");
  const scriptEnv =
    envIndex >= 0 && scriptArgs[envIndex + 1] ? scriptArgs[envIndex + 1] : null;
  if (
    scriptArgs.includes("--prod") ||
    scriptArgs.includes("--publish") ||
    scriptEnv === "prod" ||
    scriptEnv === "publish"
  ) {
    console.error(
      "❌ Production is a published copy of the main local database, so scripts can't use it directly. Run this without --prod, then: npm run publish:prod",
    );
    process.exit(1);
  }
  // Map task names to script paths
  const taskMap: Record<string, string> = {
    scrape: "scrape.py",
    "skills:index": "scripts/build_esco_skills_index.py",
    "skills:embeddings": "scripts/seed_esco_embeddings.py",
    "unified-post": "scripts/unified_post_processor.py",
    normalize: "utils/data_updater.py",
    "municipality-backfill": "utils/backfill_municipality_canonical.py",
    // Organizations' published values (utils/org_values.py).
    "values:backfill": "scripts/backfill_org_published_values.py",
    "values:review": "scripts/review_org_values.py",
  };

  const scriptPath = taskMap[task];

  if (scriptPath) {
    const isLightweightScrape =
      task === "scrape" &&
      (scriptArgs.includes("--help") ||
        scriptArgs.includes("-h") ||
        (scriptArgs.includes("--list-sources") &&
          !scriptArgs.some((flag) => flag === "--staging") &&
          scriptEnv !== "staging"));

    // Ensure dependencies are synced if we're running a main task
    if (
      ["scrape", "skills:index", "skills:embeddings", "unified-post"].includes(
        task,
      ) &&
      !isLightweightScrape
    ) {
      console.log("▶ Syncing Python Dependencies...");
      execVerbose(venvPipCmd, ["install", "-r", "requirements.txt"]);
      if (task === "scrape") {
        console.log("▶ Provisioning Playwright browser (Chromium)...");
        const playwrightArgs =
          process.platform === "linux"
            ? ["install", "chromium", "--with-deps"]
            : ["install", "chromium"];
        execVerbose(venvPlaywrightCmd, playwrightArgs);
      }
    }

    console.log(`▶ Executing ${scriptPath}...`);
    execVerbose(venvPythonCmd, [scriptPath, ...scriptArgs]);
  } else {
    console.error(
      `Unknown task: "${task}". Valid tasks: ${Object.keys(taskMap).join(", ")}`,
    );
    process.exit(1);
  }
}

main();
