#!/usr/bin/env node
/**
 * Cheat sheet for repo scripts.
 *
 * Named env scripts are thin aliases: npm run scrape:staging → npm run scrape -- --env staging
 * Extra options after --: npm run scrape:local -- --source mac
 *
 * `npm run help` — this file. Per-command: npm run scrape -- --help
 */

const sections = [
  {
    title: "Database",
    lines: [
      "npm run migrate                  apply new migrations to main (never wipes data)",
      "npm run migrate:staging / migrate:prod",
      "npm run backup:local / backup:prod / backup:check",
      "npm run restore [-- <file.dump>]   replace main with a local backup (YES prompt)",
    ],
  },
  {
    title: "Publish (main → SSE-only copy)",
    lines: [
      "npm run publish:prod -- --dry-run  show what would change",
      "npm run publish:prod               back up prod, then publish (YES prompt)",
      "npm run publish:staging            rehearse on staging",
    ],
  },
  {
    title: "Scrape — named targets (show up in `npm run`)",
    lines: [
      "npm run scrape:list-sources      list slugs (fast, local DB)",
      "npm run scrape:list-sources:staging",
      "npm run scrape:local             local DB, all sources",
      "npm run scrape:prod              scrape into main, then publish SSE jobs (YES prompt)",
      "npm run scrape:staging           staging DB",
      "npm run scrape:local -- --source mac   one source",
    ],
  },
  {
    title: "Process (local/staging only)",
    lines: [
      "npm run process:local / process:staging",
      "npm run process -- --env staging --page-limit 50",
    ],
  },
  {
    title: "Skills",
    lines: [
      "npm run skills:index",
      "npm run skills:index -- --upsert-db [--staging]",
      "npm run skills:embeddings [-- --staging]",
    ],
  },
  {
    title: "Test",
    lines: [
      "npm run test / test:bulletin / test:scraper / test:e2e / test:db",
      "npm run test:db:reset            wipe the test database and load sample data",
      "npm run dev                      run the app on the test database (sample data)",
      "npm run dev:full                 run the app on main; edits go live at the next publish",
      "npm run admin:add -- <email>     make an account in main an admin",
      "npm run verify",
    ],
  },
];

console.log("Wev npm scripts\n");
console.log(
  "Pattern:  scrape:staging  →  npm run scrape -- --env staging  (aliases for discoverability)",
);
console.log(
  "Options:  npm run scrape:local -- --source mac  (extra flags after --)\n",
);
for (const { title, lines } of sections) {
  console.log(title);
  for (const line of lines) {
    console.log(`  ${line}`);
  }
  console.log();
}
console.log("Full docs: README.md");
