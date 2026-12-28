import fs from "node:fs";
import path from "node:path";
import { config as loadEnv } from "dotenv";

export type TargetEnv = "local" | "staging" | "prod";

type ParseEnvOptions = {
  allow?: readonly string[];
  defaultEnv?: string;
};

/** Parse `--env <name>` with legacy `--staging` / `--prod` support. */
export function parseEnvFlag(
  argv: string[],
  {
    allow = ["local", "staging", "prod"],
    defaultEnv = "local",
  }: ParseEnvOptions = {},
): string {
  const args = argv.filter((a) => a !== "--");

  const envIndex = args.indexOf("--env");
  if (envIndex >= 0) {
    const value = args[envIndex + 1];
    if (!value || value.startsWith("-")) {
      console.error(`Error: --env requires one of: ${allow.join(", ")}`);
      process.exit(1);
    }
    if (!allow.includes(value)) {
      console.error(
        `Error: unknown --env "${value}". Allowed: ${allow.join(", ")}`,
      );
      process.exit(1);
    }
    return value;
  }

  const legacy = args.includes("--staging")
    ? "staging"
    : args.includes("--prod")
      ? "prod"
      : null;
  if (legacy && !allow.includes(legacy)) {
    console.error(
      `Error: --${legacy} is not allowed. Allowed: ${allow.join(", ")}`,
    );
    process.exit(1);
  }
  return legacy ?? defaultEnv;
}

/** Walk up from start until the monorepo root package (`name: wev`) is found. */
export function findRepoRoot(start: string = process.cwd()): string {
  let dir = path.resolve(start);
  for (let i = 0; i < 6; i++) {
    const pkgPath = path.join(dir, "package.json");
    if (fs.existsSync(pkgPath)) {
      try {
        const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf8")) as {
          name?: string;
        };
        if (pkg.name === "wev") return dir;
      } catch {
        // keep walking
      }
    }
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return path.resolve(start);
}

/**
 * Load production credentials from `.env.production` only: never from `.env`,
 * and over any already in the shell, so prod is always what it names.
 */
export function loadProductionEnvOnly(root: string = process.cwd()): void {
  const prodPath = path.join(root, ".env.production");
  if (!fs.existsSync(prodPath)) {
    console.error(
      `Missing ${prodPath}. Copy .env.production.example to .env.production and add production Supabase credentials.`,
    );
    process.exit(1);
  }
  loadEnv({ path: prodPath, override: true });
}

/** Load repo `.env`, optionally layered with staging or production files. */
export function loadEnvFiles(
  target: string,
  root: string = process.cwd(),
): void {
  loadEnv({ path: path.join(root, ".env") });
  if (target === "staging") {
    loadEnv({ path: path.join(root, ".env.staging"), override: true });
  }
  if (target === "prod") {
    loadEnv({ path: path.join(root, ".env.production"), override: true });
  }
}

export function envHelpLines(
  command: string,
  allow: readonly string[] = ["local", "staging", "prod"],
): string {
  const variants = allow.map((env) => `npm run ${command}:${env}`).join(", ");
  return (
    `Usage: npm run ${command} [-- --env <name>]\n\n` +
    `  Aliases: ${variants}\n` +
    `  --env    One of: ${allow.join(", ")} (default: local)`
  );
}
