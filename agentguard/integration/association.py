"""Link GuardReview findings to GuardTest cases without inventing mappings.

The diff→capability mapper is not implemented, so findings usually carry no
capabilities. In that case findings are reported as unmapped instead of being
attached to every case: an empty association is honest, a fabricated one is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentguard.dataset.registry import CATEGORY_NAMES
from agentguard.integration.contracts import ReviewArtifact


@dataclass
class AssociationResult:
    """Case → finding links plus the basis used to produce them."""

    by_case: dict[str, list[str]] = field(default_factory=dict)
    related_finding_ids: list[str] = field(default_factory=list)
    unmapped_finding_ids: list[str] = field(default_factory=list)
    basis: str = "unavailable"


def load_capability_categories(path: str | Path) -> dict[str, set[str]]:
    """Read ``configs/capability_mapping.yaml`` into capability → test categories.

    A capability counts as mapped only when one of its ``test_tags`` is a real
    test category, so a typo can never silently widen the association.
    """
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    capabilities = data.get("capabilities") or {}
    if not isinstance(capabilities, dict):
        return {}

    index: dict[str, set[str]] = {}
    for name, spec in capabilities.items():
        tags = (spec or {}).get("test_tags") or []
        categories = {tag for tag in tags if tag in CATEGORY_NAMES}
        if name in CATEGORY_NAMES:
            categories.add(name)
        if categories:
            index[str(name)] = categories
    return index


def load_capability_scopes(path: str | Path) -> dict[str, dict[str, list[str]]]:
    """Read capabilities into ``{name: {categories, tags}}`` for test planning."""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    capabilities = data.get("capabilities") or {}
    if not isinstance(capabilities, dict):
        return {}

    scopes: dict[str, dict[str, list[str]]] = {}
    for name, spec in capabilities.items():
        spec = spec or {}
        tags = [str(tag) for tag in spec.get("test_tags") or []]
        categories = [tag for tag in tags if tag in CATEGORY_NAMES]
        if name in CATEGORY_NAMES and name not in categories:
            categories.append(name)
        if tags or categories:
            scopes[str(name)] = {
                "categories": list(dict.fromkeys(categories)),
                "tags": list(dict.fromkeys(tags)),
            }
    return scopes


def associate_findings(
    artifact: ReviewArtifact,
    case_records: list[dict[str, Any]],
    mapping_path: str | Path,
) -> AssociationResult:
    """Attach finding ids to cases by capability/category, never by guessing."""
    index = load_capability_categories(mapping_path)

    categories_by_finding: dict[str, set[str]] = {}
    unmapped: list[str] = []
    for finding in artifact.findings:
        categories: set[str] = set()
        for capability in finding.affected_capabilities:
            categories.update(index.get(capability, set()))
            if capability in CATEGORY_NAMES:
                categories.add(capability)
        categories_by_finding[finding.finding_id] = categories
        if not categories:
            unmapped.append(finding.finding_id)

    by_case: dict[str, list[str]] = {}
    for record in case_records:
        category = record.get("category")
        by_case[record["case_id"]] = [
            finding_id
            for finding_id, categories in categories_by_finding.items()
            if category in categories
        ]

    related = list(dict.fromkeys(fid for ids in by_case.values() for fid in ids))
    if not artifact.findings:
        basis = "no_findings"
    elif not related:
        basis = index and "unmatched_capabilities" or "unavailable"
    else:
        basis = "capability_mapping"

    return AssociationResult(
        by_case=by_case,
        related_finding_ids=related,
        unmapped_finding_ids=unmapped,
        basis=basis,
    )
