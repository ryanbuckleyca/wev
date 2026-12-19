"""Clean plain text and employment types, with nothing but the standard library.

Kept apart from normalize.py, which imports the location parser and the
scraper's settings, so tools outside the scraper (wev-data/visuals) can load
this one file by path. normalize.py re-exports both functions.
"""

import re
from typing import Optional


def normalize_text(text: Optional[str]) -> Optional[str]:
    """Normalize text fields."""
    if not text:
        return None
    text = re.sub(r'[\x00-\x08\x0B-\x0C\x0E-\x1F\x7F]', '', text)
    text = ' '.join(text.split())
    text = text.strip()
    return text if text else None


def normalize_employment_type(emp_type: Optional[str]) -> Optional[str]:
    """Normalize employment type to standard values. Returns None when unknown."""
    if not emp_type:
        return None
    emp_type = normalize_text(emp_type)
    if not emp_type:
        return None
    emp_type_lower = emp_type.lower()
    type_mapping = {
        "volunteer": "volunteer", "volunteering": "volunteer",
        "intern": "internship", "internship": "internship",
        "contract": "contract", "contractor": "contract",
        "temporary": "temporary", "temp": "temporary",
        "seasonal": "seasonal",
        "casual": "casual",
        "part-time": "part-time", "part time": "part-time",
        "full-time": "full-time", "full time": "full-time",
    }
    for key, value in type_mapping.items():
        if key in emp_type_lower:
            return value
    return None
