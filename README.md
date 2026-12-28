# Wev Monorepo

Welcome to the Wev project. This repository contains the Bulletin app, the Scraper service, and the Supabase infrastructure:

- **Bulletin App (Next.js)**: [wev-bulletin/README.md](wev-bulletin/README.md)
- **Scraper Service (Python)**: [wev-scraper/README.md](wev-scraper/README.md)
- **Supabase Infrastructure**: [supabase/README.md](supabase/README.md)

For database design goals and schema requirements, see [supabase/DATABASE_OBJECTIVES.md](supabase/DATABASE_OBJECTIVES.md). For testing practices, see [TESTING.md](TESTING.md).

## Prerequisites (manual install)

These cannot be automated; install them first.

- **Node.js**: v22.22.2+ (the repo pins Node 22.22.2 in `.nvmrc`; use `nvm use` before running installs or tests).
- **Python**: `3.10`, `3.11`, or `3.12` (Python 3.13 has no torch wheel on macOS x86_64). Python 3.11 is the safest choice on Intel Mac.
- **Docker Desktop**: Required for local Supabase. Must be running before `npm run migrate`.
- **Supabase CLI**: installed automatically as a dev dependency via `npm install`.
- **Ollama** (optional): for local LLM work; see **LLM / embeddings** below. `make doctor` checks it.

Run `make doctor` to verify versions and venv/.env.

```bash
nvm use                     # pick the Node version pinned in .nvmrc
make setup                  # npm install + scraper venv + requirements (incl. -dev) + .env scaffold
# edit .env with your secrets
# start Docker Desktop
npm run migrate             # start main and apply new migrations (never wipes data)
npm run skills:index -- --upsert-db
npm run skills:embeddings   # populate ESCO embeddings (needed for skills matching)
npm run dev                 # sample data, at http://localhost:3000
```

Local emails are intercepted by **Mailpit**: [http://localhost:55324](http://localhost:55324) for `npm run dev` (sample data), [http://localhost:54324](http://localhost:54324) for `npm run dev:full` (main).

## Data: local to prod

The local database ("main") is the source of truth and holds everything. Prod is a published copy with only SSE organizations and their open jobs from the last 6 weeks, plus the sources and skills they use. IDs are the same in both.

| Database          | Holds                            | Changed by                              |
| ----------------- | -------------------------------- | --------------------------------------- |
| main (`wev`)      | every job and org                | scraping, processing, local admin pages |
| test (`wev-test`) | sample data                      | tests and `npm run dev`                 |
| staging           | rehearsal copy                   | `publish:staging`                       |
| prod              | SSE orgs, recent SSE jobs, users | `publish:prod`; users sign up here      |

```bash
npm run scrape:prod     # scrape into main, back it up, then publish recent SSE jobs to prod
```

It shows what would change in prod and asks for YES first. To run the parts yourself: `scrape:local`, `backup:local`, `publish:prod -- --dry-run`, `publish:prod`.

The app runs on either database:

```bash
npm run dev             # sample data, safe to break; it prints an admin sign-in
npm run test:db:reset   # start the sample data over
npm run dev:full        # main; edits here go live at the next publish
```

To edit in main, sign up once with `dev:full` running (the email arrives in [Mailpit](http://localhost:54324)), then run `npm run admin:add -- you@example.com`. Accounts are separate in every database.

- **Prod keeps 6 weeks of jobs at most.** Each publish removes jobs that are older or past their closing date, and their matches; a bookmark of one stays as an "Expired listing" the user can remove. Main keeps everything; add `?activity=all` to an organization's page in `dev:full` to see its older jobs.
- **To fix or delete something in prod**, change it in main (`dev:full`) and publish. Job and org editing is off in prod.
- **Publishing is all or nothing.** If the result doesn't match main, prod is left as it was. Accounts and profiles are never touched.
- **Safety stops:** publishing halts if someone edited prod directly, or if it would remove more than 5% of jobs or orgs (jobs that only closed or passed 6 weeks don't count). The message says how to continue.
- **Schema changes:** `npm run migrate`, then `migrate:staging`, then `migrate:prod`, before publishing and before deploying the site that needs them.
- **Undo:** `npm run restore -- supabase/backups/local/<file>.dump` puts main back to a backup taken before the unwanted changes; publish again to correct prod. Plain `npm run restore` uses the newest backup, which `scrape:prod` takes after its scrape, so it would keep those changes. See [supabase/backup.md](supabase/backup.md).

## Make targets

- `make setup` — full bootstrap: `npm install` + scraper venv + `requirements.txt` (editable install) + `requirements-dev.txt` + scaffold `.env`.
- `make setup-py` / `make setup-py-dev` — Python deps only. `setup-py-dev` adds **torch / transformers / einops** for **local Jina v3** skill embeddings. Required for any scrape that does skills tagging or vector embeddings.
- `make setup-env` — copy `.env.example` → `.env` if missing.
- `make doctor` — verify Node/Python/Docker/Supabase versions and venv/.env presence.
- `make clean-py` — wipe the scraper venv (use if it gets corrupted).
- `make reset` — `clean-py` then `setup`.

The Makefile auto-detects a torch-compatible Python (`python3.11` → `python3.12` → `python3.10` → `python3`). Override with `make setup PYTHON_BIN=python3.12`.

## Useful npm scripts

- `npm run help` — cheat sheet for scripts and flags (`npm run` alone only lists script names).
- `npm run dev` / `dev:full` — start the Bulletin app on sample data / on main.
- `npm run migrate` / `migrate:staging` / `migrate:prod` — apply new migrations; existing data stays.
- `npm run backup:local` / `backup:prod` / `backup:check` — back up main or prod; prove the newest main backup restores.
- `npm run restore` — replace main with a local backup.
- `npm run publish:staging` / `publish:prod` — see **Data: local to prod**.
- `npm run test:db:reset` — wipe and rebuild the test database.
- `npx supabase status` — check local Supabase services.

### Script naming

| Pattern                 | When to use                                                          | Examples                                             |
| ----------------------- | -------------------------------------------------------------------- | ---------------------------------------------------- |
| `family:target`         | **Named env/target** — thin alias → `npm run family -- --env target` | `scrape:staging` → `npm run scrape -- --env staging` |
| `command` + `--` flags  | Extra options on top of a named script                               | `npm run scrape:local -- --source mac`               |
| `family:member` (colon) | **Different tasks** (not env variants)                               | `skills:index`, `test:e2e`                           |

Run `npm run help` for a cheat sheet. `npm run` alone lists script names but not flags.

### Scrape

**Named targets** (visible in `npm run`):

| Script                | Target            |
| --------------------- | ----------------- |
| `scrape:local`        | Main              |
| `scrape:prod`         | Main, then prod   |
| `scrape:staging`      | Staging           |
| `scrape:list-sources` | List slugs (fast) |

Scrapers write to main or staging, never to prod; publishing copies recent SSE jobs from main to prod. Add options after `--`: `npm run scrape:local -- --source mac`

Same via flags on `scrape`: `npm run scrape -- --env staging --source cent`

```bash
npm run scrape:list-sources
npm run scrape:local
npm run scrape:local -- --source mac

npm run process:staging -- --limit 50
# or: npm run process -- --env staging --limit 50

npm run skills:index # ESCO API → JSON file only
npm run skills:index -- --upsert-db # upsert skills to local DB
npm run skills:index -- --upsert-db --staging
npm run skills:embeddings # embed skills in local DB
npm run skills:embeddings -- --staging
```

- `npm run test` — full test suite (Bulletin + scraper).
- `npm run verify` — lint + tsc + tests (run automatically on `git push`; bypass with `npm run push:skip`).

## LLM / embeddings (scraper)

- **Jina v3** (skill embeddings): runs **locally** when `ENV_MODE=local` (via `transformers` + `torch`; `make setup-py-dev`, ~570MB model on first use). Any other `ENV_MODE` uses the REST API path when configured.
- **Ollama** (optional): used for unified / local LLM work when `ENV_MODE=local`. Install from [ollama.com/download](https://ollama.com/download), run `ollama serve`, and pull `LOCAL_LLM_MODEL` (e.g. `ollama pull llama3.2:3b`).
- **Gemini** / **Groq**: API keys used for processing. Gemini free tier can be tight on volume; consider paid tier or smaller batches (`--limit` on the post-processor).

## Notes

- Pre-push hook runs `npm run verify:fix`. To bypass: `SKIP_VERIFY=1 git push` or `npm run push:skip`.
- Avoid wrapping scraper Python in `dotenv-cli` (**first-wins**). Use `npm run scrape` so env layering matches `scrape.py`.

## Architectural Roadmap

- **CV Uploads**: Architectural considerations and scaling roadmap are documented in [wev-bulletin/lib/cv/README.md](wev-bulletin/lib/cv/README.md).
