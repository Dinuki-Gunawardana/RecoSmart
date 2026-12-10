"""Effective specification verification status and field-level provenance service."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.models.catalog import ProductSpecification
from app.models.provenance import SpecificationProvenance

CORE_SPECIFICATION_FIELDS: tuple[str, ...] = (
    "cpu_brand",
    "cpu_model",
    "ram_gb",
    "storage_gb",
    "display_size_in",
    "display_resolution",
)

ALL_SPECIFICATION_FIELDS: frozenset[str] = frozenset(
    col.name
    for col in ProductSpecification.__table__.columns
    if col.name not in {"id", "configuration_id", "updated_at"}
)

EffectiveStatus = Literal["verified", "partial", "conflicting", "unverified"]


@dataclass(frozen=True)
class EffectiveProvenanceResult:
    """Computed verification summary for a ProductConfiguration."""

    effective_status: EffectiveStatus
    eligible_for_discovery: bool
    verified_fields: frozenset[str]
    conflicting_fields: frozenset[str]
    has_unresolved_conflicts: bool
    missing_core_fields: frozenset[str]
    unverified_populated_fields: frozenset[str]


def compute_effective_verification_status(
    spec: ProductSpecification | None,
    provenance_rows: Sequence[SpecificationProvenance],
) -> EffectiveProvenanceResult:
    """Derive effective verification status from active provenance rows.

    Deprecated rows are retained in the database as historical audit evidence
    and ignored when computing active verification status.
    """
    active_rows = [
        row for row in provenance_rows if row.verification_status != "deprecated"
    ]

    if not active_rows:
        return EffectiveProvenanceResult(
            effective_status="unverified",
            eligible_for_discovery=False,
            verified_fields=frozenset(),
            conflicting_fields=frozenset(),
            has_unresolved_conflicts=False,
            missing_core_fields=frozenset(CORE_SPECIFICATION_FIELDS),
            unverified_populated_fields=frozenset(),
        )

    raw_verified: set[str] = set()
    conflicting_fields: set[str] = set()
    has_active_verified_row = False
    has_active_conflict_row = False

    for row in active_rows:
        if row.verification_status in {"verified", "partial"}:
            raw_verified.update(row.verified_fields_json or [])
            if row.verification_status == "verified":
                has_active_verified_row = True
        elif row.verification_status == "conflicting":
            has_active_conflict_row = True
            raw_verified.update(row.verified_fields_json or [])
            conflicting_fields.update(row.conflicting_fields_json or [])

    effective_verified = raw_verified - conflicting_fields

    populated_fields: set[str] = set()
    if spec is not None:
        for field_name in ALL_SPECIFICATION_FIELDS:
            if getattr(spec, field_name) is not None:
                populated_fields.add(field_name)

    # Undocumented (NULL) fields cannot be considered verified
    verified_and_populated = effective_verified & populated_fields
    missing_core = set(CORE_SPECIFICATION_FIELDS) - verified_and_populated
    unverified_populated = populated_fields - effective_verified

    if not effective_verified:
        status: EffectiveStatus = (
            "conflicting" if has_active_conflict_row else "unverified"
        )
    elif (
        not has_active_conflict_row
        and has_active_verified_row
        and not missing_core
        and not unverified_populated
    ):
        status = "verified"
    else:
        status = "partial"

    return EffectiveProvenanceResult(
        effective_status=status,
        eligible_for_discovery=status in {"verified", "partial"},
        verified_fields=frozenset(verified_and_populated),
        conflicting_fields=frozenset(conflicting_fields),
        has_unresolved_conflicts=has_active_conflict_row,
        missing_core_fields=frozenset(missing_core),
        unverified_populated_fields=frozenset(unverified_populated),
    )
