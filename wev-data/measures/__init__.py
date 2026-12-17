"""The report's statistical measurements, one per file.

Each module computes one kind of number from the postings and returns it;
none of them print. The report text that explains and shows each number to
the reader lives in sections/.

    skill_counts            how many postings ask for each skill
    pair_lift               which two skills appear together more than chance
    chi_square              the significance test used by pair_lift and
                            distinctive_skills
    skill_families          larger groups of skills asked for together
                            (frequent pattern mining)
    distinctive_skills      skills more common in one group of postings than
                            another (cooperatives vs non-profits)
    sector_specialization   how broad and how sector-specific each sector's skills are
    family_by_group         how often each group of postings asks for a whole family
    pay                     median advertised pay, after a range check
    role_families           folding job titles into role families
"""
