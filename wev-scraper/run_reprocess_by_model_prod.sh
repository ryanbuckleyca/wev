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
	# The evaluated production database settings, quoted by `export -p` so
	# restoring them below can't re-expand anything .env changes.
	prod_db_settings=$(export -p | grep -E '^declare -x SUPABASE_[A-Z_]*=')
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

# .env's local SUPABASE_* settings must not win: restore the production
# database settings, leaving the rest (e.g. ENV_MODE) as .env sets it.
eval "${prod_db_settings}"

# Enable production database
export USE_PROD_DB=1

# Disable Groq in environment so it won't be used
export GROQ_API_KEY=""

echo ""
echo "Usage: $0 <mode> [--limit N]   or   $0 --org-id ID[,ID...]"
echo "Modes: groq, no_tracking"
echo ""

.venv/bin/python reprocess_by_model.py "$@"
