import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { mayContinue, planSteps } from "./scrape-prod";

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

  it("carries on only after a partial scrape, never after a crash", () => {
    const [scrape, backup] = planSteps([]);
    assert.equal(mayContinue(scrape, 0), true);
    assert.equal(mayContinue(scrape, 3), true);
    assert.equal(mayContinue(scrape, 1), false);
    assert.equal(mayContinue(scrape, 2), false);
    assert.equal(mayContinue(scrape, null), false);
    assert.equal(mayContinue(backup, 3), false);
  });

  it("refuses another target", () => {
    for (const flag of ["--staging", "--env", "--env=staging", "--prod"]) {
      assert.throws(() => planSteps([flag]), /always scrapes into main/);
    }
  });
});
