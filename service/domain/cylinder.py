"""Facade for the tag-cylinder design and lottery audit actions.

The implementation lives in :mod:`service.domain.lottery`; this module gives
consumers the cylinder-oriented import path (``cylinder.plan_cylinder`` etc.).
"""
from .lottery import (
    ENTRY_OCCURRENCES,
    MAX_GROUPS,
    PENALTY_SCHEDULE,
    ROUND_SIZES,
    TAG_COUNT,
    assemble,
    brute_worst_loss,
    build_cylinder,
    catalog,
    configure,
    configure_cylinder,
    design_cylinder,
    draw,
    draw_tag,
    list_cylinders,
    list_flags,
    plan_cylinder,
    read,
    read_cylinder,
    report_for_found,
    setup,
    submit_verification,
    verify,
)

__all__ = [
    "TAG_COUNT", "ENTRY_OCCURRENCES", "ROUND_SIZES", "MAX_GROUPS", "PENALTY_SCHEDULE",
    "catalog", "plan_cylinder", "build_cylinder", "design_cylinder", "report_for_found",
    "brute_worst_loss", "assemble", "setup", "configure", "configure_cylinder", "draw",
    "draw_tag", "verify", "submit_verification", "read", "read_cylinder",
    "list_cylinders", "list_flags",
]
