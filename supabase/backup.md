# Backups and restores

Main (the local database) is the source of truth, so its backup matters most. How data reaches prod is described in the root [README](../README.md#data-local-to-prod).

| Command                | What it does                                                                                         |
| ---------------------- | ---------------------------------------------------------------------------------------------------- |
| `npm run backup:local` | Saves every table in main to `backups/local/`. Sign-in accounts are not included                     |
| `npm run backup:prod`  | Saves every public prod table to a dated folder in `backups/prod/`. `publish:prod` runs it first     |
| `npm run backup:check` | Restores the newest main backup into `wev-test`, compares every table, then undoes the restore       |
| `npm run restore`      | Replaces main with its newest backup, or with `-- <file.dump>`. Backs up main first and asks for YES |

- A restore only commits when every table matches the backup, and refuses a backup made with other migrations than main has. It keeps main's current profiles and roles, so it never brings back an admin role that was taken away.
- After restoring onto a fresh main, sign up again and run `npm run admin:add`.
- `backup:local` also writes `backups/backup_public_*.json`, which the `wev-data` reports and seeding read.
- `backups/` is not in git. Set `BACKUP_COPY_DIR` in `.env` to copy each backup off this computer. Prod backups contain user data, so choose somewhere private.
- Prod sign-in accounts (`auth.users`) are not reachable through the API, so `backup:prod` does not include them. Export them from the Supabase dashboard.
- There is no command that restores prod. For jobs and orgs, fix main and publish. Profiles and bookmarks are in the `backups/prod/` folders.
