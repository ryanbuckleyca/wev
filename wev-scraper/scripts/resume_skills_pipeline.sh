#!/usr/bin/env bash
# Resume skills pipeline against the main local database:
#   1) Extract skills_raw only for jobs where it is NULL (Gemini/Groq)
#   2) Retag all jobs that have skills_raw via Jina
#
# Usage (from wev-scraper):
#   bash scripts/resume_skills_pipeline.sh
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source ../.venv/bin/activate
export PYTHONUNBUFFERED=1
# Prefer Gemini primary → flash-lite → Groq; abort only when all three hit daily 429.
export UNIFIED_SKIP_GROQ="${UNIFIED_SKIP_GROQ:-0}"
# Top Flash first, then lite fallback (override via env if needed).
export GEMINI_SSE_PRIMARY_MODEL="${GEMINI_SSE_PRIMARY_MODEL:-gemini-3.6-flash}"
export GEMINI_SSE_LITE_MODEL="${GEMINI_SSE_LITE_MODEL:-gemini-3.5-flash-lite}"

LOG_DIR="${LOG_DIR:-/tmp/wev-skills}"
mkdir -p "${LOG_DIR}"

echo "=============================================="
echo "Step 1/2: LLM skills_raw extraction (NULL-only — new/never-extracted jobs)"
echo "  To re-extract jobs with fewer than N phrases, add: --reextract-skills-below N"
echo "  UNIFIED_SKIP_GROQ=${UNIFIED_SKIP_GROQ}"
echo "  PRIMARY=${GEMINI_SSE_PRIMARY_MODEL} LITE=${GEMINI_SSE_LITE_MODEL}"
echo "=============================================="
python -m scripts.unified_post_processor \
	--task skills \
	--page-limit 200 \
	2>&1 | tee "${LOG_DIR}/extract_bulk.log"

echo "=============================================="
echo "Step 2/2: Local Jina ESCO retag (replace job_skills)"
echo "=============================================="
python -m scripts.tag_esco_skills_vector \
	--retag \
	--backfill \
	--workers "${TAG_ESCO_WORKERS:-4}" \
	2>&1 | tee "${LOG_DIR}/retag_bulk.log"

echo "=============================================="
echo "Pipeline complete. Logs in ${LOG_DIR}"
echo "=============================================="
