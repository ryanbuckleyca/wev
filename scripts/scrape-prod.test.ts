import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { planSteps } from "./scrape-prod";

const commands = (argv: string[]) =>
  planSteps(argv).map(({ args }) => args.slice(1).join(" "));

describe("scrape:prod", () => {
  it("scrapes into main, backs it up, then publishes", () => {
    assert.deepEqual(commands(["--source", "mac"]), [
      "scrape:local -- --source mac",
      "backup:local",
      "publish:prod",
    ]);
  });

  it("publishes nothing on a dry run", () => {
    for (const flag of ["--dry-run", "--dry", "--compare"]) {
      assert.deepEqual(commands([flag]), [
        `scrape:local -- ${flag}`,
        "publish:prod -- --dry-run",
      ]);
    }
  });

  it("only shows help or the source list when asked", () => {
    assert.deepEqual(commands(["--help"]), ["scrape:local -- --help"]);
  });

  it("refuses another target", () => {
    for (const flag of ["--staging", "--env", "--env=staging", "--prod"]) {
      assert.throws(() => planSteps([flag]), /always scrapes into main/);
    }
  });
});
