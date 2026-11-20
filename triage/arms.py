"""Arm and tier names shared by the harness, its summary and the report."""

RUNBOOK_ARM = "cluster+runbooks"
DOCS_ARM = "cluster+docs"
ALL_ARM = "all"
# The default arms. The two docs arms call Context7, which has a monthly call
# limit, so they run only when asked for.
ARMS = ("cluster", RUNBOOK_ARM)
ALL_ARMS = ("cluster", RUNBOOK_ARM, DOCS_ARM, ALL_ARM)
REFERENCE_ARM = "reference"
# A rule-based baseline with no model. Not part of the default arms.
RULES_ARM = "rules"
TIER_ORDER = ("plain", "runbook", "docs", "hard", "healthy")
