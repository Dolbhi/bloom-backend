"""
Moderation decisions (UF6, UF7) and reputation (F8).

Each decision is ONE database transaction: status change + review row + reputation,
all or nothing. A stale transition returns 422; a concurrent race returns 409 rather
than double-counting reputation.

Used by the API views AND the Django Admin actions, so both follow the same rules.
"""
from dataclasses import dataclass, field

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from core.choices import DECISION_TO_STATUS, Decision, ModerationStatus, SubmissionStatus
from core.exceptions import Conflict, UnprocessableEntity
from notifications.services import notify_submission_reviewed
from plants.models import EDITABLE_PLANT_FIELDS, Plant, PlantEdit
from submissions.models import Submission, SubmissionReport

from .models import ModerationLog, ReputationEvent, Review

Reason = ReputationEvent.Reason


@dataclass
class DecisionResult:
    review: Review
    status: str
    reputation_changes: list = field(default_factory=list)


def add_reputation(user_id, delta, reason, review=None, submission=None):
    """Log the event and update the cached total. Call inside a transaction."""
    if not delta:
        return None
    event = ReputationEvent.objects.create(
        user_id=user_id, delta=delta, reason=reason, review=review, submission=submission
    )
    get_user_model().objects.filter(pk=user_id).update(reputation=F("reputation") + delta)
    return {"user_id": user_id, "delta": delta, "reason": reason}


def log_moderation_action(
    *,
    actor,
    action,
    target_type,
    target_id,
    target_user_id=None,
    submission=None,
    plant_edit=None,
    report=None,
    review=None,
    decision="",
    comment="",
    reason="",
    details=None,
):
    """Append one row to the moderation audit log. Call inside the action's transaction."""
    return ModerationLog.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_user_id=target_user_id,
        submission=submission,
        plant_edit=plant_edit,
        report=report,
        review=review,
        decision=decision or "",
        comment=comment or "",
        reason=reason or "",
        details=details or {},
    )


def rebuild_reputation():
    """Recalculate every user's score from reputation_event rows. Returns number of users changed."""
    User = get_user_model()
    totals = dict(ReputationEvent.objects.values_list("user").annotate(total=Sum("delta")))
    changed = 0
    with transaction.atomic():
        for user in User.objects.only("id", "reputation"):
            correct = totals.get(user.id, 0)
            if user.reputation != correct:
                User.objects.filter(pk=user.id).update(reputation=correct)
                changed += 1
    return changed


def _check(decision, comment, reviewer, author_id):
    if decision not in Decision.values:
        raise ValidationError({"decision": [f"Must be one of: {', '.join(Decision.values)}."]})
    if decision == Decision.REQUEST_CHANGES and not (comment or "").strip():
        raise ValidationError({"comment": ["A comment is required when requesting changes."]})
    if not reviewer.can_moderate:
        raise PermissionDenied("Only moderators can do this.")
    if author_id == reviewer.id:
        raise PermissionDenied("You cannot review your own submission.")


def decide_submission(submission_id, reviewer, decision, comment=""):
    submission = Submission.objects.select_related("plant").get(pk=submission_id)
    if decision not in (Decision.APPROVE, Decision.REMOVE):
        raise ValidationError({"decision": ["Hidden submissions can only be restored or taken down."]})
    _check(decision, comment, reviewer, submission.user_id)
    previous_status = submission.status
    rules = settings.BLOOM

    if decision == Decision.APPROVE:
        if submission.status != SubmissionStatus.HIDDEN:
            raise UnprocessableEntity("Only hidden submissions can be restored.")
        new_status = SubmissionStatus.APPROVED
    else:
        if submission.status not in (SubmissionStatus.APPROVED, SubmissionStatus.HIDDEN):
            raise UnprocessableEntity("Only public or hidden submissions can be taken down.")
        new_status = SubmissionStatus.REMOVED

    with transaction.atomic():
        updated = Submission.objects.filter(pk=submission.pk, status=submission.status).update(
            status=new_status, updated_at=timezone.now()
        )
        if not updated:
            raise Conflict("This submission has already been decided or taken down.")

        review = Review.objects.create(
            reviewer=reviewer,
            submission=submission,
            submission_revision=submission.revision,
            decision=decision,
            comment=(comment or "").strip(),
        )
        notify_submission_reviewed(submission, review)

        changes = []
        resolved_at = timezone.now()

        if decision == Decision.REMOVE:
            plant = Plant.objects.select_for_update().get(pk=submission.plant_id)
            if plant.hero_submission_id == submission.pk:
                replacement = (
                    Submission.objects.filter(plant=plant, status=SubmissionStatus.APPROVED)
                    .exclude(pk=submission.pk)
                    .order_by("created_at")
                    .first()
                )
                plant.hero_submission = replacement
                plant.save(update_fields=["hero_submission", "updated_at"])

            approved_delta = (
                ReputationEvent.objects.filter(
                    Q(submission=submission) | Q(review__submission=submission),
                    reason=Reason.SUBMISSION_APPROVED,
                    user_id=submission.user_id,
                )
                .aggregate(total=Sum("delta"))["total"]
                or 0
            )
            changes.append(
                add_reputation(
                    submission.user_id,
                    -approved_delta,
                    Reason.SUBMISSION_REMOVED,
                    review=review,
                    submission=submission,
                )
            )
            report_status = SubmissionReport.Status.REMOVED
        else:
            # Restoring a hidden submission means the moderator found the reports unfounded.
            report_status = SubmissionReport.Status.DISMISSED

        SubmissionReport.objects.filter(
            submission=submission, status=SubmissionReport.Status.OPEN
        ).update(
            status=report_status,
            resolved_by=reviewer,
            resolved_at=resolved_at,
        )
        changes.append(
            add_reputation(
                reviewer.id, rules["REP_REVIEW_COMPLETED"], Reason.REVIEW_COMPLETED, review
            )
        )
        reputation_changes = [c for c in changes if c]
        log_moderation_action(
            actor=reviewer,
            action=(
                ModerationLog.Action.SUBMISSION_RESTORED
                if decision == Decision.APPROVE
                else ModerationLog.Action.SUBMISSION_REMOVED
            ),
            target_type=ModerationLog.TargetType.SUBMISSION,
            target_id=submission.id,
            target_user_id=submission.user_id,
            submission=submission,
            review=review,
            decision=decision,
            comment=review.comment,
            details={
                "decision": decision,
                "previous_status": previous_status,
                "new_status": new_status,
                "submission_revision": submission.revision,
                "plant_id": str(submission.plant_id),
                "reputation_changes": [
                    {**change, "user_id": str(change["user_id"])} for change in reputation_changes
                ],
            },
        )

    return DecisionResult(review=review, status=new_status, reputation_changes=reputation_changes)


def decide_plant_edit(edit_id, reviewer, decision, comment=""):
    edit = PlantEdit.objects.get(pk=edit_id)
    _check(decision, comment, reviewer, edit.user_id)
    if decision == Decision.REMOVE:
        raise ValidationError({"decision": ["Plant edits cannot be taken down."]})
    previous_status = edit.status
    new_status = DECISION_TO_STATUS[decision]
    rules = settings.BLOOM
    applied_changes = {}

    with transaction.atomic():
        updated = PlantEdit.objects.filter(pk=edit.pk, status=ModerationStatus.PENDING).update(
            status=new_status, updated_at=timezone.now()
        )
        if not updated:
            raise UnprocessableEntity("This plant edit has already been decided.")

        if decision == Decision.APPROVE:
            plant = Plant.objects.select_for_update().get(pk=edit.plant_id)
            applied_changes = {k: v for k, v in edit.proposed_changes.items() if k in EDITABLE_PLANT_FIELDS}
            new_sci = applied_changes.get("scientific_name")
            if new_sci and Plant.objects.filter(scientific_name__iexact=new_sci.strip()).exclude(pk=plant.pk).exists():
                raise Conflict("Another plant already uses this scientific name.")
            for key, value in applied_changes.items():
                setattr(plant, key, value)
            plant.save()

        review = Review.objects.create(
            reviewer=reviewer, plant_edit=edit, decision=decision, comment=(comment or "").strip()
        )

        author_delta = {
            Decision.APPROVE: (rules["REP_EDIT_APPROVED"], Reason.EDIT_APPROVED),
            Decision.REJECT: (rules["REP_EDIT_REJECTED"], Reason.EDIT_REJECTED),
        }.get(decision)

        rep = []
        if author_delta:
            rep.append(add_reputation(edit.user_id, *author_delta, review=review))
        rep.append(add_reputation(reviewer.id, rules["REP_REVIEW_COMPLETED"], Reason.REVIEW_COMPLETED, review))
        reputation_changes = [c for c in rep if c]
        action = {
            Decision.APPROVE: ModerationLog.Action.PLANT_EDIT_APPROVED,
            Decision.REQUEST_CHANGES: ModerationLog.Action.PLANT_EDIT_CHANGES_REQUESTED,
            Decision.REJECT: ModerationLog.Action.PLANT_EDIT_REJECTED,
        }[decision]
        log_moderation_action(
            actor=reviewer,
            action=action,
            target_type=ModerationLog.TargetType.PLANT_EDIT,
            target_id=edit.id,
            target_user_id=edit.user_id,
            plant_edit=edit,
            review=review,
            decision=decision,
            comment=review.comment,
            reason=edit.reason,
            details={
                "decision": decision,
                "previous_status": previous_status,
                "new_status": new_status,
                "plant_id": str(edit.plant_id),
                "proposed_changes": edit.proposed_changes,
                "applied_changes": applied_changes,
                "reason": edit.reason,
                "reputation_changes": [
                    {**change, "user_id": str(change["user_id"])} for change in reputation_changes
                ],
            },
        )

    return DecisionResult(review=review, status=new_status, reputation_changes=reputation_changes)


def dismiss_submission_report(report_id, reviewer):
    with transaction.atomic():
        report = SubmissionReport.objects.select_related("submission").get(pk=report_id)
        if report.submission.user_id == reviewer.id:
            raise PermissionDenied("You cannot review a report on your own submission.")
        resolved_at = timezone.now()
        updated = SubmissionReport.objects.filter(
            pk=report.pk, status=SubmissionReport.Status.OPEN
        ).update(
            status=SubmissionReport.Status.DISMISSED,
            resolved_by=reviewer,
            resolved_at=resolved_at,
        )
        if not updated:
            raise Conflict("This report has already been resolved.")
        report.status = SubmissionReport.Status.DISMISSED
        report.resolved_by = reviewer
        report.resolved_at = resolved_at
        log_moderation_action(
            actor=reviewer,
            action=ModerationLog.Action.REPORT_DISMISSED,
            target_type=ModerationLog.TargetType.SUBMISSION_REPORT,
            target_id=report.id,
            target_user_id=report.reporter_id,
            submission=report.submission,
            report=report,
            reason=report.reason,
            details={
                "reason": report.reason,
                "previous_status": SubmissionReport.Status.OPEN,
                "new_status": SubmissionReport.Status.DISMISSED,
                "submission_id": str(report.submission_id),
                "resolved_at": resolved_at.isoformat(),
            },
        )
    return report


def set_reviewer_disabled(user_id, actor, disabled):
    """Enable/disable a user's review access and record who changed it."""
    User = get_user_model()
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user_id)
        previous = user.reviewer_disabled
        if previous != disabled:
            user.reviewer_disabled = disabled
            user.save(update_fields=["reviewer_disabled"])
            log_moderation_action(
                actor=actor,
                action=ModerationLog.Action.REVIEWER_DISABLED if disabled else ModerationLog.Action.REVIEWER_ENABLED,
                target_type=ModerationLog.TargetType.USER,
                target_id=user.id,
                target_user_id=user.id,
                details={
                    "previous": previous,
                    "new": disabled,
                    "role": user.role,
                },
            )
    return user
