"""Proposal review, manual editing, field locking, and bulk approval service (Section 7.E)."""

from __future__ import annotations

from collections.abc import Collection
from typing import Final

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import (
    ApprovalOrigin,
    FieldName,
    ProposalReviewStatus,
    ReviewStatus,
)
from infiniteprep.domain.models import (
    TENTATIVE_EVIDENCE_FIELD,
    ApprovedField,
    CandidateMatch,
    FieldProposal,
    FileAsset,
    utc_now_iso,
)

CORE_IDENTITY_FIELDS: Final[frozenset[str]] = frozenset(
    {FieldName.ARTIST.value, FieldName.TITLE.value}
)
MAX_MANUAL_FIELD_LENGTH: Final[int] = 500
DEFAULT_BULK_APPROVE_MIN_SCORE: Final[float] = 0.85


def approved_review_status(approved_fields: Collection[str]) -> ReviewStatus:
    """Return the review status that a set of approved field names gives a file."""
    has_core = CORE_IDENTITY_FIELDS.issubset(approved_fields)
    return ReviewStatus.READY_TO_WRITE if has_core else ReviewStatus.PARTIALLY_APPROVED


class ReviewService:
    """Manages proposal acceptance, manual edits, field locks, and group propagation."""

    def __init__(self, repository: Repository) -> None:
        """Initialize ReviewService with a Repository."""
        self.repo = repository

    def accept_proposal(self, proposal_id: str, lock: bool = False) -> bool:
        """Accept a FieldProposal if the target field is not currently locked."""
        proposal = self.repo.get_field_proposal_by_id(proposal_id)
        if proposal is None:
            return False

        existing = self.repo.get_approved_field(proposal.file_id, proposal.field_name)
        if existing is not None and existing.locked:
            return False

        changed = self._store_acceptance(proposal, existing, lock=lock)
        self._refresh_file_review_status(proposal.file_id, values_changed=changed)
        return True

    def _store_acceptance(
        self,
        proposal: FieldProposal,
        existing: ApprovedField | None,
        *,
        lock: bool = False,
        asset: FileAsset | None = None,
    ) -> bool:
        """Approve the value of a proposal. Return whether the approved value changed.

        The caller checks the lock of the field and refreshes the review status of the file.
        """
        approved = ApprovedField(
            file_id=proposal.file_id,
            field_name=proposal.field_name,
            approved_value=proposal.proposed_value,
            approval_origin=ApprovalOrigin.PROPOSAL_ACCEPTED,
            approved_at=utc_now_iso(),
            locked=lock,
            provider_attribution={
                "provider": proposal.provider,
                "entity_id": proposal.provider_entity_id,
                "proposal_id": proposal.id,
            },
        )
        changed = self._changes_value(existing, approved, asset)
        self.repo.upsert_approved_field(approved, respect_existing_lock=True)
        self.repo.update_proposal_status(proposal.id, ProposalReviewStatus.ACCEPTED)
        return changed

    def _changes_value(
        self,
        existing: ApprovedField | None,
        approved: ApprovedField,
        asset: FileAsset | None = None,
    ) -> bool:
        """Return whether an approval changes the value that a save would write.

        A field without an approved value keeps the text of the file's own tag. Without
        asset, the method reads the file from the library.
        """
        if existing is not None:
            return existing.approved_value != approved.approved_value
        if asset is None:
            asset = self.repo.get_file_by_id(approved.file_id)
        tags = asset.original_tags.get("standard_tags", {}) if asset is not None else {}
        return str(tags.get(approved.field_name, "")) != approved.approved_value

    def reject_proposal(self, proposal_id: str) -> bool:
        """Mark a FieldProposal as REJECTED."""
        proposal = self.repo.get_field_proposal_by_id(proposal_id)
        if proposal is None:
            return False
        self.repo.update_proposal_status(proposal_id, ProposalReviewStatus.REJECTED)
        self._refresh_file_review_status(proposal.file_id)
        return True

    def set_manual_field_value(
        self,
        file_id: str,
        field_name: str,
        value: str,
        lock: bool = True,
    ) -> ApprovedField:
        """Set a manual field override and optionally lock it against future proposals."""
        cleaned = value.strip()
        if len(cleaned) > MAX_MANUAL_FIELD_LENGTH:
            raise ValueError(
                f"Field value for '{field_name}' exceeds maximum length "
                f"({MAX_MANUAL_FIELD_LENGTH} chars)."
            )
        approved = ApprovedField(
            file_id=file_id,
            field_name=field_name,
            approved_value=cleaned,
            approval_origin=ApprovalOrigin.MANUAL_EDIT,
            approved_at=utc_now_iso(),
            locked=lock,
            provider_attribution={"provider": "user_manual"},
        )
        changed = self._changes_value(self.repo.get_approved_field(file_id, field_name), approved)
        saved = self.repo.upsert_approved_field(approved, respect_existing_lock=False)
        self._refresh_file_review_status(file_id, values_changed=changed)
        return saved

    def set_field_lock(self, file_id: str, field_name: str, locked: bool) -> None:
        """Explicitly lock or unlock an approved field on a file."""
        self.repo.set_field_lock(file_id, field_name, locked=locked)

    def bulk_approve_non_conflicting(
        self, file_ids: list[str], min_score: float = DEFAULT_BULK_APPROVE_MIN_SCORE
    ) -> int:
        """Approve fields where all pending proposals agree and meet min_score.

        One transaction holds the whole run, because a commit per write costs a disk sync
        each. An error rolls back every approval of the run and propagates.
        """
        unique_ids = list(dict.fromkeys(file_ids))
        with self.repo.batch(immediate=True):
            assets = self.repo.files_by_id(unique_ids)
            proposals = self.repo.field_proposals_by_file(unique_ids)
            approved = self.repo.approved_fields_by_file(unique_ids)
            return sum(
                self._auto_approve_file(
                    assets[file_id],
                    proposals.get(file_id, []),
                    approved.get(file_id, {}),
                    min_score,
                )
                for file_id in unique_ids
                if file_id in assets
            )

    def _auto_approve_file(
        self,
        asset: FileAsset,
        proposals: list[FieldProposal],
        approved: dict[str, ApprovedField],
        min_score: float,
    ) -> int:
        """Approve the agreed fields of one file. Return how many fields it approved."""
        changes: list[bool] = []
        for field_name, pending in self._group_pending_proposals_by_field(proposals).items():
            existing = approved.get(field_name)
            best = self._select_auto_approval(existing, pending, min_score)
            if best is not None:
                changes.append(self._store_acceptance(best, existing, asset=asset))
        if changes:
            self._refresh_file_review_status(asset.id, values_changed=any(changes))
        return len(changes)

    def _group_pending_proposals_by_field(
        self, proposals: list[FieldProposal]
    ) -> dict[str, list[FieldProposal]]:
        """Group the pending proposals by field_name.

        An accepted proposal already holds its field. A rejected or superseded proposal
        lost it. None of them takes part in a new approval.
        """
        grouped: dict[str, list[FieldProposal]] = {}
        for proposal in proposals:
            if proposal.review_status != ProposalReviewStatus.PENDING:
                continue
            grouped.setdefault(proposal.field_name, []).append(proposal)
        return grouped

    @staticmethod
    def _select_auto_approval(
        existing: ApprovedField | None,
        field_proposals: list[FieldProposal],
        min_score: float,
    ) -> FieldProposal | None:
        """Return the top proposal if all proposed values agree and score >= min_score."""
        if existing is not None and existing.locked:
            return None

        distinct_values = {proposal.proposed_value.strip().lower() for proposal in field_proposals}
        if len(distinct_values) != 1:
            return None
        # A tentative proposal rests on weak evidence. Only a per-row Accept approves its field.
        if any(proposal.evidence.get(TENTATIVE_EVIDENCE_FIELD) for proposal in field_proposals):
            return None

        best = field_proposals[0]
        score = best.application_match_score
        if score is None:
            score = best.provider_confidence or 0.0
        return best if score >= min_score else None

    def approve_release_for_source_group(
        self, source_group_id: str, candidate: CandidateMatch
    ) -> int:
        """Propagate shared release-level fields from a CandidateMatch to a SourceGroup."""
        files = self.repo.list_files(source_group_id=source_group_id)
        release = candidate.release_details
        shared_fields: list[tuple[str, str | None]] = [
            (FieldName.RELEASE_TITLE.value, release.release_title),
            (FieldName.LABEL.value, release.label),
            (FieldName.CATALOG_NUMBER.value, release.catalog_number),
            (FieldName.YEAR.value, release.year),
            (FieldName.GENRE.value, release.genre),
        ]
        updated_files = 0
        for asset in files:
            changes = self._apply_shared_release_fields(asset.id, candidate, shared_fields)
            if changes:
                updated_files += 1
                self._refresh_file_review_status(asset.id, values_changed=any(changes))
        return updated_files

    def _apply_shared_release_fields(
        self,
        file_id: str,
        candidate: CandidateMatch,
        shared_fields: list[tuple[str, str | None]],
    ) -> list[bool]:
        """Write non-empty release fields onto unlocked fields of a single file.

        The result holds one entry per written field, true when the value changed.
        """
        changes: list[bool] = []
        for field_name, value in shared_fields:
            if not value:
                continue
            existing = self.repo.get_approved_field(file_id, field_name)
            if existing is not None and existing.locked:
                continue
            approved = ApprovedField(
                file_id=file_id,
                field_name=field_name,
                approved_value=value,
                approval_origin=ApprovalOrigin.PROPOSAL_ACCEPTED,
                approved_at=utc_now_iso(),
                locked=False,
                provider_attribution={
                    "provider": candidate.provider,
                    "entity_id": candidate.provider_entity_id,
                    "group_propagation": True,
                },
            )
            changes.append(self._changes_value(existing, approved))
            self.repo.upsert_approved_field(approved, respect_existing_lock=True)
        return changes

    def _refresh_file_review_status(self, file_id: str, *, values_changed: bool = False) -> None:
        """Recompute ReviewStatus for a file that holds a proposal or an approved field.

        A saved file keeps its status until an approved value changes.
        """
        asset = self.repo.get_file_by_id(file_id)
        if asset is None:
            return
        if asset.review_status == ReviewStatus.WRITTEN and not values_changed:
            return
        approved_map = self.repo.get_approved_fields_map(file_id)
        new_status = approved_review_status(approved_map) if approved_map else ReviewStatus.PROPOSED
        self.repo.update_file_status(file_id, review_status=new_status)
