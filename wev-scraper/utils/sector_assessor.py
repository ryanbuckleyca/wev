"""Ask the model which sector of shared/taxonomy/sectors.json each organization belongs to.

Shared by scripts/backfill_org_sectors.py (fills organizations with no sector)
and scripts/resort_org_sectors.py (re-sorts organizations that already have
one, e.g. after a taxonomy rule changes). The prompt carries the taxonomy's
scope notes, exclusions and decision rules (utils/sector_prompts.py).
"""

import json
import logging

from llm.base import LLMProviderError
from llm.factory import get_provider
from utils.base_grounded_classifier import BaseGroundedClassifier
from utils.sector_prompts import (
    SECTOR_BATCH_PROMPT_TEMPLATE,
    format_org_chunks,
    get_formatted_sector_taxonomy,
    sector_id_from_model_answer,
)

logger = logging.getLogger(__name__)


class SectorBatchAssessor(BaseGroundedClassifier):
    def __init__(self):
        super().__init__()
        self._provider = get_provider("gemini", model="gemini-3.5-flash-lite")
        if not self._provider:
            raise RuntimeError("LLM provider unavailable for SectorBatchAssessor")

    def assess_batch(self, orgs: list[dict]) -> dict[int, str | None]:
        """Assess a batch of organizations and return mapping of org_id -> sector_id."""
        if not orgs:
            return {}

        # Hoist extra.source_categories to the top-level key format_org_chunks expects.
        prepared: list[dict] = []
        for org in orgs:
            row = dict(org)
            if row.get("source_categories") is None:
                extra = row.get("extra")
                if isinstance(extra, dict) and extra.get("source_categories") is not None:
                    row["source_categories"] = extra["source_categories"]
            prepared.append(row)

        prompt = SECTOR_BATCH_PROMPT_TEMPLATE.format(
            taxonomy=get_formatted_sector_taxonomy(),
            organizations_text=format_org_chunks(prepared),
        )

        try:
            response_text = self._provider.complete(
                prompt,
                system= "You output only valid JSON. Do not include any text, explanation, or markdown before or after the JSON.",
                temperature=0.0,
            )
        except LLMProviderError as exc:
            logger.error("LLMProviderError during batch sector assessment: %s", exc)
            return {}

        text = self._extract_json_block(response_text)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            logger.warning("Failed to parse JSON for batch: %s — response: %r", exc, response_text[:200])
            return {}

        # Handle both {"results": [...]} and [...] formats
        if isinstance(data, list):
            results = data
        elif isinstance(data, dict):
            results = data.get("results", [])
        else:
            logger.warning("Expected JSON to be a dict or list, got %s", type(data).__name__)
            return {}

        if not isinstance(results, list):
            logger.warning("Expected 'results' to be a list, got %s", type(results).__name__)
            return {}

        mapping = {}
        for r in results:
            if not isinstance(r, dict):
                continue

            # The prompt says org_id is provided, but it could be string or int
            raw_org_id = r.get("org_id")
            if raw_org_id is None:
                continue
            try:
                org_id = int(raw_org_id)
            except (TypeError, ValueError, OverflowError):  # e.g. 1e999 is too big for an int
                continue

            raw_sector = r.get("sector_id")
            sector_id = sector_id_from_model_answer(raw_sector)
            if raw_sector and sector_id is None:
                logger.warning(
                    "Rejected unrecognized sector_id %r for org %s",
                    raw_sector,
                    org_id,
                )

            mapping[org_id] = sector_id

        return mapping
