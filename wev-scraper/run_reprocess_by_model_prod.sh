#!/bin/bash
# Reprocess organizations by model tracking status

set -e

cd "$(dirname "$0")"

# Load production environment first
if [[ -f "../.env.production" ]]; then
	set -a
	# shellcheck disable=SC1091
	source ../.env.production || exit 1
	set +a
	echo "✓ Loaded production environment"
else
	echo "⚠️  No .env.production found"
	exit 1
fi

# Also load .env for keys like TAVILY_API_KEY (and its LLM routing)
if [[ -f "../.env" ]]; then
	set -a
	# shellcheck disable=SC1091
	source ../.env || exit 1
	set +a
	echo "✓ Loaded .env for API keys"
fi

# .env's local SUPABASE_* settings must not win: re-apply only the production
# database settings, leaving the rest (e.g. ENV_MODE) as .env sets it.
# (eval, not `source <(...)`: macOS's bash 3.2 can't source a process substitution.)
# set -e stops the script here if .env.production has no SUPABASE_ settings.
prod_db_settings=$(grep -E '^(export[[:space:]]+)?SUPABASE_[A-Z_]*=' ../.env.production)
set -a
eval "${prod_db_settings}"
set +a

# Enable production database
export USE_PROD_DB=1

# Disable Groq in environment so it won't be used
export GROQ_API_KEY=""

echo ""
echo "Usage: $0 <mode> [--limit N]   or   $0 --org-id ID[,ID...]"
echo "Modes: groq, no_tracking"
echo ""

.venv/bin/python reprocess_by_model.py "$@"
