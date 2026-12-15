"""Emails to parents, sent through the Email MCP server. Every attempt is stored and audited.

Attendance warnings: a fixed template filled with the student's real attendance figures;
the user (or the AI) may only add a short note. Admins and teachers of the class.

Custom emails: any school matter, written by an admin or by the assistant for an admin.
The recipient always comes from the parent's record, and the admin sees the exact email
before it is sent.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app.core.exceptions import AppError, ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.security import Actor, Role
from app.integrations.email import EmailSender
from app.repositories import Repositories
from app.schemas.notification import (
    AttendanceWarningDraft, BulkWarningOutcome, CustomEmailDraft, CustomEmailRequest, BulkWarningResult, EmailNotification, WarningReview,
    WarningReviewCounts, WarningReviewItem, WarningSkip, WarningSkipRequest,
)
from app.services import rules
from app.services.attendance_service import AttendanceService, summarize
from app.services.audit_service import AuditService
from app.services.class_service import ClassService, normalize_class_id

COOLDOWN = timedelta(days=3)  # at most one warning per student every 3 days
RECENT_WINDOW = 20  # school days considered "recent" for listing absences


class NotificationService:
    def __init__(self, repos: Repositories, audit: AuditService, classes: ClassService,
                 attendance: AttendanceService, sender: EmailSender, school_name: str,
                 allowed_domains: str = "*") -> None:
        self.r = repos
        self.audit = audit
        self.classes = classes
        self.attendance = attendance
        self.sender = sender
        self.school_name = school_name
        self.allowed_domains = {d.strip().lower() for d in allowed_domains.split(",") if d.strip()}

    async def history(self, student_id: str | None = None, limit: int = 50) -> list[EmailNotification]:
        rows = await self.r.notifications.list(student_id=student_id.upper() if student_id else None)
        return sorted(rows, key=lambda n: n.created_at, reverse=True)[:limit]

    async def _check_permission(self, actor: Actor, class_id: str) -> None:
        actor.require(Role.ADMIN, Role.TEACHER, action="email parents")
        if actor.role == Role.TEACHER and not await self.attendance._teaches(actor.user_id, class_id):
            raise PermissionDeniedError(f"You can only email parents of students in classes you teach "
                                        f"({class_id} is not one of them)")

    async def draft_attendance_warning(self, student_id: str, actor: Actor,
                                       note: str | None = None) -> AttendanceWarningDraft:
        student = await self.r.students.get(student_id.strip().upper())
        if not student:
            raise ValidationFailedError(f"Student {student_id} not found")
        await self._check_permission(actor, student.class_id)
        if student.status != "active":
            raise ValidationFailedError(f"{student.full_name} is not an active student")
        parent = await self.r.parents.get(student.parent_id)
        if not parent or not parent.email:
            raise ValidationFailedError(f"No parent email address on file for {student.full_name}; "
                                        "add one before sending")

        records = sorted(await self.r.attendance.list(student_id=student.student_id), key=lambda r: r.date)
        summary = await self.attendance.summary_for(student.student_id)
        threshold = rules.LOW_ATTENDANCE_THRESHOLD
        if summary.total_days == 0:
            raise ValidationFailedError(f"No attendance has been recorded for {student.full_name} yet")
        if summary.attendance_pct >= threshold:
            raise ValidationFailedError(
                f"{student.full_name}'s attendance is {summary.attendance_pct}%, not below {threshold:.0f}%: "
                "an attendance warning is not appropriate")

        last = await self._last_warning(student.student_id)
        note = _clean_note(note)
        cls = await self.classes.get_class(student.class_id)
        class_teacher = await self.r.teachers.get(cls.class_teacher_id) if cls.class_teacher_id else None
        signer = await self.r.teachers.get(actor.user_id) if actor.role == Role.TEACHER else None

        recent = records[-RECENT_WINDOW:]
        recent_absences = [r.date for r in recent if r.status == "absent"]
        attended = summary.present + summary.late
        title = {"Father": "Mr.", "Mother": "Mrs."}.get(parent.relation, "")
        dear = f"{title} {parent.last_name}".strip() if title else f"{parent.first_name} {parent.last_name}"
        class_label = cls.name

        lines = [
            f"Dear {dear},",
            "",
            f"We are writing to let you know that {student.first_name}'s attendance at {self.school_name} "
            f"has fallen below the required {threshold:.0f}%.",
            "",
            f"Student: {student.full_name} ({class_label}, roll no. {student.roll_no})",
            f"Attendance this term: {summary.attendance_pct}% "
            f"({attended} of {summary.total_days} school days attended, {records[0].date.day} "
            f"{records[0].date:%b} to {records[-1].date.day} {records[-1].date:%b %Y})",
            f"Days absent: {summary.absent}" + (f" (plus {summary.excused} excused)" if summary.excused else ""),
        ]
        if recent_absences:
            shown = ", ".join(f"{d.day} {d:%b}" for d in recent_absences[-6:])
            detail = f"most recently on {shown}" if len(recent_absences) > 6 else f"on {shown}"
            lines.append(f"Absences in the last {len(recent)} school days: {len(recent_absences)} ({detail})")
        if note:
            lines += ["", note]
        lines += [
            "",
            "Regular attendance is important for your child's progress. If there is a reason for these absences, "
            "or if the school can help in any way, please contact "
            + (f"the class teacher, {class_teacher.first_name} {class_teacher.last_name}, " if class_teacher
               else "the school office ")
            + "at your earliest convenience.",
            "",
            "Regards,",
            f"{signer.first_name} {signer.last_name}" if signer else "School Office",
            self.school_name,
        ]
        return AttendanceWarningDraft(
            student_id=student.student_id, student_name=student.full_name, class_id=student.class_id,
            parent_id=parent.parent_id, parent_name=f"{parent.first_name} {parent.last_name}", to=parent.email,
            subject=f"Attendance concern: {student.full_name} ({class_label})", body="\n".join(lines),
            attendance=summary, threshold=threshold, last_warning_at=last.created_at if last else None,
        )

    async def _last_warning(self, student_id: str) -> EmailNotification | None:
        sent = [n for n in await self.r.notifications.list(student_id=student_id, status="sent")
                if n.kind == "attendance_warning"]
        return max(sent, key=lambda n: n.created_at, default=None)

    def _check_cooldown(self, draft: AttendanceWarningDraft) -> None:
        if draft.last_warning_at and datetime.now(timezone.utc) - draft.last_warning_at < COOLDOWN:
            raise ConflictError(f"An attendance warning for {draft.student_name} was already sent on "
                                f"{draft.last_warning_at.day} {draft.last_warning_at:%b %Y}. Only one warning can be sent "
                                "every 3 days")

    async def preview_attendance_warning(self, student_id: str, actor: Actor,
                                         note: str | None = None) -> AttendanceWarningDraft:
        draft = await self.draft_attendance_warning(student_id, actor, note)
        self._check_cooldown(draft)
        return draft

    async def send_attendance_warning(self, student_id: str, actor: Actor,
                                      note: str | None = None) -> EmailNotification:
        # Rebuilt from the records at send time, so the email always reflects the current data.
        draft = await self.preview_attendance_warning(student_id, actor, note)
        notification = await self._deliver_warning(draft, actor)
        if notification.status != "sent":
            raise ValidationFailedError(f"The email could not be sent: {notification.error}")
        return notification

    async def _deliver(self, actor: Actor, *, kind: str, student_id: str, parent_id: str, to: str, subject: str,
                       body: str, category: str | None = None) -> EmailNotification:
        """Send through the Email MCP server, then store and audit the attempt (sent or failed)."""
        result = await self.sender.send(to, subject, body)
        sent = bool(result.get("sent"))
        notification = await self.r.notifications.create({
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind, "category": category, "student_id": student_id, "parent_id": parent_id,
            "recipient": to, "subject": subject, "body": body,
            "status": "sent" if sent else "failed", "message_id": result.get("message_id"),
            "error": None if sent else str(result.get("error", "unknown error"))[:500],
            "sent_by": actor.user_id, "source": actor.source.value,
        })
        await self.audit.record(actor, "email", notification.notification_id,
                                "send" if sent else "send_failed",
                                {"kind": kind, "category": category, "student_id": student_id, "to": to,
                                 "subject": subject})
        return notification

    async def _deliver_warning(self, draft: AttendanceWarningDraft, actor: Actor) -> EmailNotification:
        return await self._deliver(actor, kind="attendance_warning", student_id=draft.student_id,
                                   parent_id=draft.parent_id, to=draft.to, subject=draft.subject, body=draft.body)

    # ------------------------------------------------------------------ custom emails (admins)
    async def draft_custom_email(self, student_id: str, data: CustomEmailRequest, actor: Actor) -> CustomEmailDraft:
        """A custom email to a student's parent, written by an admin (or by the assistant for them).
        The recipient always comes from the parent's record, never from the request."""
        actor.require(Role.ADMIN, action="send custom emails to parents")
        student = await self.r.students.get(student_id.strip().upper())
        if not student:
            raise NotFoundError(f"Student {student_id} not found")
        parent = await self.r.parents.get(student.parent_id)
        if not parent or not parent.email:
            raise ValidationFailedError(f"No parent email address on file for {student.full_name}; "
                                        "add one before sending")
        if not _domain_allowed(parent.email, self.allowed_domains):
            raise ValidationFailedError(f"The parent's address ({parent.email}) is not in EMAIL_ALLOWED_DOMAINS, "
                                        "so it cannot be emailed from this installation")
        subject = " ".join(data.subject.split())
        body = _clean_body(data.body)
        for label, text in (("subject", subject), ("body", body)):
            if problem := _content_problem(text):
                raise ValidationFailedError(f"The email {label} {problem}", [{"field": label, "error": problem}])
        await self._check_duplicate(student.student_id, subject)
        sender = await self.r.users.get(actor.account_id) if actor.account_id else None
        signature = ["", "Regards,", sender.full_name if sender else "School Office", self.school_name]
        return CustomEmailDraft(
            student_id=student.student_id, student_name=student.full_name, class_id=student.class_id,
            student_status=student.status, parent_id=parent.parent_id,
            parent_name=f"{parent.first_name} {parent.last_name}", parent_relation=parent.relation,
            to=parent.email, category=data.category, subject=subject, body="\n".join([body, *signature]))

    async def _check_duplicate(self, student_id: str, subject: str) -> None:
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        for n in await self.r.notifications.list(student_id=student_id, status="sent"):
            if n.created_at >= since and n.subject.lower() == subject.lower():
                raise ConflictError(f"An email with the subject '{subject}' was already sent to this parent in the "
                                    "last 24 hours. Use a different subject if this is a new message")

    async def send_custom_email(self, student_id: str, data: CustomEmailRequest, actor: Actor) -> EmailNotification:
        draft = await self.draft_custom_email(student_id, data, actor)  # re-checked at send time
        notification = await self._deliver(actor, kind="custom", category=draft.category,
                                           student_id=draft.student_id, parent_id=draft.parent_id, to=draft.to,
                                           subject=draft.subject, body=draft.body)
        if notification.status != "sent":
            raise ValidationFailedError(f"The email could not be sent: {notification.error}")
        return notification

    # ------------------------------------------------------------------ daily review list
    async def _taught_classes(self, teacher_id: str) -> set[str]:
        own = {c.class_id for c in await self.r.classes.list(class_teacher_id=teacher_id)}
        return own | {cs.class_id for cs in await self.r.class_subjects.list(teacher_id=teacher_id)}

    async def _active_skips(self) -> dict[str, WarningSkip]:
        today = rules.today()
        active: dict[str, WarningSkip] = {}
        for k in await self.r.warning_skips.list():
            if k.skipped_until >= today and (k.student_id not in active
                                              or k.skipped_until > active[k.student_id].skipped_until):
                active[k.student_id] = k
        return active

    async def review(self, actor: Actor, class_id: str | None = None) -> WarningReview:
        """Students below the attendance threshold and whether their parent can be warned today.

        Built from the records each time it is asked for, so it is always today's list. Teachers
        see only the classes they teach. Nothing is sent from here: sending needs a person's approval.
        """
        actor.require(Role.ADMIN, Role.TEACHER, action="review parent warnings")
        scope = await self._taught_classes(actor.user_id) if actor.role == Role.TEACHER else None
        if class_id:
            class_id = normalize_class_id(class_id)
            if scope is not None and class_id not in scope:
                raise PermissionDeniedError(f"You do not teach {class_id}")
            scope = {class_id}
        students = {s.student_id: s for s in await self.r.students.list(
            status="active", class_id=sorted(scope) if scope is not None else None)}
        as_of = await self.attendance.latest_date()
        threshold = rules.LOW_ATTENDANCE_THRESHOLD
        parents = {p.parent_id: p for p in await self.r.parents.list()}
        skips = await self._active_skips()
        last_sent: dict[str, datetime] = {}
        for n in await self.r.notifications.list(status="sent", kind="attendance_warning"):
            if n.student_id not in last_sent or n.created_at > last_sent[n.student_id]:
                last_sent[n.student_id] = n.created_at
        now = datetime.now(timezone.utc)

        items = []
        for sid, recs in (await self.attendance.by_student(set(students))).items():
            summary = summarize(recs)
            if not recs or summary.attendance_pct >= threshold:
                continue
            s, p = students[sid], parents.get(students[sid].parent_id)
            before = summarize(recs[:-1])
            newly = recs[-1].date == as_of and before.total_days > 0 and before.attendance_pct >= threshold
            last = last_sent.get(sid)
            skip = skips.get(sid)
            if not p or not p.email:
                status = "no_email"
            elif skip:
                status = "skipped"
            elif last and now - last < COOLDOWN:
                status = "cooldown"
            else:
                status = "ready"
            items.append(WarningReviewItem(
                student_id=sid, student_name=s.full_name, class_id=s.class_id, roll_no=s.roll_no,
                parent_name=f"{p.first_name} {p.last_name}" if p else "—", parent_email=p.email if p else None,
                attendance_pct=summary.attendance_pct, days_attended=summary.present + summary.late,
                total_days=summary.total_days, days_absent=summary.absent,
                recent_absences=sum(r.status == "absent" for r in recs[-RECENT_WINDOW:]),
                newly_below=newly, status=status, last_warning_at=last,
                next_allowed_at=last + COOLDOWN if status == "cooldown" else None,
                skipped_until=skip.skipped_until if skip else None, skip_reason=skip.reason if skip else None))
        order = {"ready": 0, "cooldown": 1, "skipped": 2, "no_email": 3}
        items.sort(key=lambda i: (order[i.status], not i.newly_below, i.attendance_pct, i.student_id))
        count = lambda st: sum(i.status == st for i in items)  # noqa: E731
        return WarningReview(as_of=as_of, threshold=threshold, items=items, counts=WarningReviewCounts(
            ready=count("ready"), new_today=sum(i.newly_below for i in items), cooldown=count("cooldown"),
            skipped=count("skipped"), no_email=count("no_email")))

    async def send_many(self, actor: Actor, student_ids: list[str], note: str | None = None) -> BulkWarningResult:
        """Send the warnings a person has approved from the review list. Each email is rebuilt from the
        records and passes every rule a single send does; one failure does not stop the others."""
        results = []
        for sid in dict.fromkeys(i.strip().upper() for i in student_ids):
            try:
                draft = await self.preview_attendance_warning(sid, actor, note)
            except AppError as exc:
                results.append(BulkWarningOutcome(student_id=sid, status="not_sent", message=exc.message))
                continue
            n = await self._deliver_warning(draft, actor)
            results.append(BulkWarningOutcome(
                student_id=sid, status=n.status, notification_id=n.notification_id,
                message=f"Sent to {draft.parent_name} ({draft.to})" if n.status == "sent"
                else f"Could not be sent: {n.error}"))
        sent = sum(r.status == "sent" for r in results)
        return BulkWarningResult(sent=sent, not_sent=len(results) - sent, results=results)

    async def skip_warning(self, actor: Actor, student_id: str, data: WarningSkipRequest) -> WarningSkip:
        student = await self.r.students.get(student_id.strip().upper())
        if not student:
            raise NotFoundError(f"Student {student_id} not found")
        await self._check_permission(actor, student.class_id)
        skip = await self.r.warning_skips.create({
            "student_id": student.student_id, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "skipped_until": rules.today() + timedelta(days=data.days), "reason": " ".join(data.reason.split()),
            "skipped_by": actor.user_id, "source": actor.source.value,
        })
        await self.audit.record(actor, "warning_skip", skip.skip_id, "create",
                                {"student_id": student.student_id, "until": skip.skipped_until.isoformat(),
                                 "reason": skip.reason})
        return skip

    async def unskip_warning(self, actor: Actor, student_id: str) -> int:
        """Put a skipped student back on the review list."""
        student = await self.r.students.get(student_id.strip().upper())
        if not student:
            raise NotFoundError(f"Student {student_id} not found")
        await self._check_permission(actor, student.class_id)
        active = [k for k in await self.r.warning_skips.list(student_id=student.student_id)
                  if k.skipped_until >= rules.today()]
        if not active:
            raise NotFoundError(f"{student.full_name} is not skipped")
        updates = {k.skip_id: {"skipped_until": rules.today() - timedelta(days=1)} for k in active}
        await self.r.warning_skips.update_many(updates)
        await self.audit.record(actor, "warning_skip", active[0].skip_id, "cancel", {"student_id": student.student_id})
        return len(active)


_PLACEHOLDER = re.compile(r"\[[^\]\n]{1,40}\]|\{\{|\}\}|<[A-Za-z][^>\n]{0,40}>")
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)


def _clean_body(body: str) -> str:
    """Normalise line endings and spacing; keep paragraphs."""
    lines = [" ".join(line.split()) for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _content_problem(text: str) -> str | None:
    if _LINK.search(text):
        return "must not contain links"
    if m := _PLACEHOLDER.search(text):
        return f"still contains a placeholder ({m.group(0)}): replace it with the real value or remove it"
    return None


def _domain_allowed(address: str, allowed: set[str]) -> bool:
    return "*" in allowed or address.rsplit("@", 1)[-1].lower() in allowed


def _clean_note(note: str | None) -> str | None:
    if not note or not note.strip():
        return None
    note = " ".join(note.split())
    if len(note) > 600:
        raise ValidationFailedError("The personal note must be at most 600 characters")
    if "http://" in note.lower() or "https://" in note.lower() or "www." in note.lower():
        raise ValidationFailedError("Links are not allowed in the personal note")
    return note
