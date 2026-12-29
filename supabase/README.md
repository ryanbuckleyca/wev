# Supabase Backups & Migrations

## Overview

This folder contains scripts and migrations for managing your Supabase database schema and data backups.

- **[migrations/](migrations/README.md)**: All migration .sql files (schema changes) are stored here.
- **[backup.md](backup.md)**: How to back up and restore.
- **[DATABASE_OBJECTIVES.md](./DATABASE_OBJECTIVES.md)**: Database mission statement, domain scope, and functional design requirements.

## Migrations

```bash
npm run migrate           # local: apply new migrations and regenerate types
npm run migrate:staging
npm run migrate:prod
```

These never reset a database. To wipe and rebuild one, use the test database: `npm run test:db:reset`.

## Backups, restores and publishing

- Backing up and restoring: [backup.md](backup.md)
- How SSE jobs reach prod: [Data: local to prod](../README.md#data-local-to-prod)

---

For questions or improvements, see the script comments or contact the project maintainer.
