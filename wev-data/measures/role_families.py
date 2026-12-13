"""Folding job titles into role families.

The same role arrives as "coordinator" and "coordonnateur·trice", so a title
is lower-cased, stripped of accents and split into words, and it joins the
first family below with a marker word in it. A title that matches none is
"other" rather than forced into a family. Order matters: a title with both
a coordination word and a direction word is coordination, because
coordination is checked first.
"""

from __future__ import annotations

import re

from skill_canon import _deaccent

ROLE_FAMILIES = [
    (
        "coordination",
        ("coordinateur", "coordonnateur", "coordonnatrice", "coordinator"),
    ),
    ("direction", ("directeur", "directrice", "director")),
    ("management", ("gestionnaire", "gerant", "gérant", "manager")),
    (
        "animation / facilitation",
        ("animateur", "animatrice", "facilitator", "animator"),
    ),
    (
        "intervention / frontline",
        ("intervenant", "intervenante", "travailleur", "travailleuse", "worker"),
    ),
    (
        "advice / counselling",
        (
            "conseiller",
            "conseillere",
            "conseillère",
            "advisor",
            "counsellor",
            "counselor",
        ),
    ),
    ("project lead", ("charge", "chargé", "chargée", "chargée")),
    ("assistance", ("assistant", "assistante", "adjoint", "adjointe")),
    ("development", ("developpeur", "développeur", "developer")),
    ("teaching", ("enseignant", "enseignante", "teacher", "formateur", "formatrice")),
]


def role_family(title: str) -> str:
    """The role family a job title belongs to, or "other"."""
    folded = _deaccent(str(title).lower())
    tokens = set(re.findall(r"[a-z]+", folded))
    for family, markers in ROLE_FAMILIES:
        if tokens & set(_deaccent(m) for m in markers):
            return family
    return "other"
