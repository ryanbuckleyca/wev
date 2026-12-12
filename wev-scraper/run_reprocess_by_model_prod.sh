#!/bin/bash
# Reprocess organizations by model tracking status

set -e

cd "$(dirname "$0")"

# Load .env first for keys like TAVILY_API_KEY; .env.production is sourced
# after it so its database settings win over the local ones.
if [[ -f "../.env" ]]; then
	set -a
	# shellcheck disable=SC1091
	source ../.env || exit 1
	set +a
	echo "✓ Loaded .env for API keys"
fi

# Then the production environment (overrides .env)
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

# Enable production database
export USE_PROD_DB=1

# Disable Groq in environment so it won't be used
export GROQ_API_KEY=""

echo ""
echo "Usage: $0 <mode> [--limit N]   or   $0 --org-id ID[,ID...]"
echo "Modes: groq, no_tracking"
echo ""

.venv/bin/python reprocess_by_model.py "$@"
