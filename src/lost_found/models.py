"""P1–P6. Each concrete model corresponds to one relation in the normalized RDM."""

from django.contrib.auth.hashers import (
    check_password, identify_hasher, is_password_usable, make_password,
)
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Case, F, Q, When
from django.db.models.functions import Length, Now, Trim
from django.db.models.lookups import GreaterThan
from django.utils import timezone
from django.utils.crypto import salted_hmac


def present(field):
    """Require a non-NULL value with some content, including for optional inputs."""
    return Q(**{f"{field}__isnull": False}) & Q(GreaterThan(Length(Trim(F(field))), 0))


def exactly_one(left, right):
    return (
        Q(**{f"{left}__isnull": False, f"{right}__isnull": True})
        | Q(**{f"{left}__isnull": True, f"{right}__isnull": False})
    )


# P1. Credentials and verification details are independent of staff privileges.
class LoginDetails(models.Model):
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    phone_number = models.CharField(max_length=20, unique=True)
    password_hash = models.CharField(max_length=128, editable=False)

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=present("first_name") & present("last_name")
                & present("email") & present("phone_number") & present("password_hash"),
                name="%(class)s_required_login",
            )
        ]

    def save(self, *args, **kwargs):
        if is_password_usable(self.password_hash):
            try:
                identify_hasher(self.password_hash)
            except ValueError as exc:
                raise ValidationError("กำหนดรหัสผ่านด้วย set_password() ก่อนบันทึก") from exc
        super().save(*args, **kwargs)

    def set_password(self, raw_password):
        self.password_hash = make_password(raw_password)

    def check_password(self, raw_password):
        return check_password(raw_password, self.password_hash)

    def password_mark(self, purpose):
        """Changes with the password, so what was issued under the old one stops working."""
        return salted_hmac(purpose, self.password_hash, algorithm="sha256").hexdigest()


class Account(LoginDetails):
    user_id = models.AutoField(primary_key=True)
    email_verified = models.BooleanField(default=False, db_default=False)
    phone_verified = models.BooleanField(default=False, db_default=False)

    class Meta(LoginDetails.Meta):
        db_table = "ACCOUNT"
        constraints = LoginDetails.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(email_verified__in=[0, 1], phone_verified__in=[0, 1]),
                name="account_verification_flags",
            ),
        ]


class Staff(LoginDetails):
    class Level(models.IntegerChoices):
        ADMIN = 1, "ดูแลระบบและอนุมัติ"
        OFFICER = 2, "ปฏิบัติงานโดยไม่มีสิทธิ์อนุมัติ"
        POSTER = 3, "ลงประกาศแทนผู้เก็บของได้"

    staff_id = models.AutoField(primary_key=True)
    permission_level = models.PositiveSmallIntegerField(choices=Level.choices)
    return_point = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True, db_default=True)

    class Meta(LoginDetails.Meta):
        db_table = "STAFF"
        constraints = LoginDetails.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(permission_level__in=[1, 2, 3], is_active__in=[0, 1])
                & present("return_point"),
                name="staff_valid_access",
            ),
        ]


def require_staff(staff_id, *, max_level=2):
    """Check the employee's current permissions when recording an action."""
    if not Staff.objects.filter(
        pk=staff_id, is_active=True, permission_level__lte=max_level
    ).exists():
        raise ValidationError("เจ้าหน้าที่ไม่มีสิทธิ์ดำเนินการนี้")


class PostType(models.TextChoices):
    LOST = "ของหาย"
    FOUND = "เก็บของได้"


class PostStatus(models.TextChoices):
    PENDING = "รอตรวจสอบ"
    REVISE = "ขอให้แก้ไข"
    PUBLISHED = "เผยแพร่แล้ว"
    RETURNED = "คืนแล้ว"
    SELF_FOUND = "เจอของเองแล้ว"


class PostQuerySet(models.QuerySet):
    def published(self):
        return self.filter(post_status=PostStatus.PUBLISHED)

    def public_details(self):
        # Never send verification marks, identities or review notes to public pages.
        return self.published().values(
            "post_id", "post_type", "item_name", "category_text", "color_text",
            "place_text", "event_date", "event_time", "public_detail", "image_path",
        )


# P2 produces POST. P3 and the P4 ranking query reuse published rows.
class Post(models.Model):
    post_id = models.AutoField(primary_key=True)
    post_type = models.CharField(max_length=20, choices=PostType.choices)
    item_name = models.CharField(max_length=120)
    category_text = models.CharField(max_length=80)
    color_text = models.CharField(max_length=60)
    place_text = models.CharField(max_length=200)
    event_date = models.DateField()
    event_time = models.TimeField(null=True, blank=True)
    public_detail = models.TextField()
    private_detail = models.TextField(blank=True, default="")
    image_path = models.CharField(max_length=255, null=True, blank=True)
    post_status = models.CharField(
        max_length=30, choices=PostStatus.choices,
        default=PostStatus.PENDING, db_default=PostStatus.PENDING,
    )
    review_note = models.TextField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    return_point = models.CharField(max_length=120, null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    author_user = models.ForeignKey(
        Account, models.PROTECT, null=True, blank=True, related_name="posts"
    )
    author_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="authored_posts"
    )
    reviewed_by_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="reviewed_posts"
    )
    received_by_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="received_posts"
    )

    objects = PostQuerySet.as_manager()

    class Meta:
        db_table = "POST"
        indexes = [
            models.Index(fields=["post_status", "post_type", "event_date"], name="post_status_type_date"),
            models.Index(fields=["post_status", "category_text", "color_text", "place_text"], name="post_filter"),
            models.Index(fields=["post_status", "item_name"], name="post_item"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=exactly_one("author_user", "author_staff"), name="post_one_author"
            ),
            models.CheckConstraint(
                condition=Q(post_type__in=PostType.values, post_status__in=PostStatus.values)
                & present("item_name") & present("category_text")
                & present("color_text") & present("place_text") & present("public_detail"),
                name="post_valid_details",
            ),
            models.CheckConstraint(
                condition=Q(post_type=PostType.LOST)
                | (Q(event_time__isnull=False) & present("image_path")),
                name="found_post_time_image",
            ),
            models.CheckConstraint(
                condition=Q(return_point__isnull=True, received_at__isnull=True,
                            received_by_staff__isnull=True)
                | (Q(post_type=PostType.FOUND, received_at__isnull=False,
                     received_by_staff__isnull=False) & present("return_point")),
                name="post_receipt_complete",
            ),
            models.CheckConstraint(
                condition=~Q(post_type=PostType.FOUND,
                             post_status__in=[PostStatus.PUBLISHED, PostStatus.RETURNED])
                | Q(received_at__isnull=False, received_at__lte=F("reviewed_at")),
                name="post_received_before_publish",
            ),
            models.CheckConstraint(
                condition=(Q(post_status=PostStatus.PENDING, reviewed_at__isnull=True,
                             reviewed_by_staff__isnull=True)
                           | Q(reviewed_by_staff__isnull=False, reviewed_at__isnull=False))
                & (~Q(post_status=PostStatus.REVISE) | present("review_note")),
                name="post_review_complete",
            ),
            models.CheckConstraint(
                condition=~Q(post_status=PostStatus.SELF_FOUND)
                | Q(post_type=PostType.LOST, author_user__isnull=False),
                name="post_self_found_by_owner",
            ),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding and self.post_status != PostStatus.PENDING:
            raise ValidationError("ประกาศใหม่ต้องรอตรวจสอบ")
        # Recheck permissions only for new actions, not historical receipts.
        old = None if self._state.adding else Post.objects.select_for_update().get(pk=self.pk)
        if old and PostStatus.RETURNED in (old.post_status, self.post_status):
            raise ValidationError("ปิดประกาศเมื่อบันทึกการส่งมอบเท่านั้น")
        if old and old.post_status == PostStatus.SELF_FOUND:
            raise ValidationError("ประกาศนี้ปิดแล้ว")
        closing = self.post_status == PostStatus.SELF_FOUND
        if closing:
            if old.post_status != PostStatus.PUBLISHED or old.post_type != PostType.LOST or not old.author_user_id:
                raise ValidationError("แจ้งว่าเจอของเองได้เฉพาะประกาศของหายที่เผยแพร่อยู่")
            # The report could no longer be claimed, and the item would stay at the desk.
            # Receiving a report locks this post too, so none can slip in here.
            if self.found_reports.filter(report_status=ReportStatus.RECEIVED).exists():
                raise ValidationError(
                    "เจ้าหน้าที่รับฝากของที่มีผู้แจ้งพบผ่านประกาศนี้ไว้แล้ว กรุณาติดต่อแอดมินก่อนปิดประกาศ")
        if old and (old.post_type, old.author_user_id, old.author_staff_id) != (
            self.post_type, self.author_user_id, self.author_staff_id
        ):
            raise ValidationError("เปลี่ยนประเภทหรือผู้ลงประกาศไม่ได้")
        if self.author_staff_id and (not old or old.author_staff_id != self.author_staff_id):
            require_staff(self.author_staff_id, max_level=3)
        if self.received_by_staff_id and (
            not old or old.received_by_staff_id != self.received_by_staff_id
            or old.received_at != self.received_at
        ):
            require_staff(self.received_by_staff_id)
        if self.reviewed_by_staff_id and not closing and (
            not old or old.post_status != self.post_status
            or old.reviewed_by_staff_id != self.reviewed_by_staff_id
            or old.reviewed_at != self.reviewed_at
        ):
            require_staff(
                self.reviewed_by_staff_id,
                max_level=1 if self.post_status == PostStatus.PUBLISHED else 2,
            )
        super().save(*args, **kwargs)


class ReportStatus(models.TextChoices):
    PENDING = "รอยืนยันการรับฝาก"
    RECEIVED = "รับฝากแล้ว"
    RETURNED = "คืนแล้ว"


# P4. A direct report refers to a lost post, without creating a second post.
class FoundReport(models.Model):
    report_id = models.AutoField(primary_key=True)
    lost_post = models.ForeignKey(Post, models.PROTECT, related_name="found_reports")
    found_detail = models.TextField()
    found_place = models.CharField(max_length=200)
    found_at = models.DateTimeField()
    report_status = models.CharField(
        max_length=30, choices=ReportStatus.choices,
        default=ReportStatus.PENDING, db_default=ReportStatus.PENDING,
    )
    reporter_user = models.ForeignKey(
        Account, models.PROTECT, null=True, blank=True, related_name="reports"
    )
    reporter_name = models.CharField(max_length=200, null=True, blank=True)
    recorded_by_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="recorded_reports"
    )
    return_point = models.CharField(max_length=120)
    received_at = models.DateTimeField(null=True, blank=True)
    received_by_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="received_reports"
    )

    class Meta:
        db_table = "FOUND_REPORT"
        indexes = [
            models.Index(fields=["lost_post", "report_status"], name="report_post_status"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=exactly_one("reporter_user", "recorded_by_staff")
                & (Q(reporter_user__isnull=True) | Q(reporter_name__isnull=True)),
                name="report_one_reporter",
            ),
            models.CheckConstraint(
                condition=present("found_detail") & present("found_place") & present("return_point"),
                name="report_required_details",
            ),
            models.CheckConstraint(
                condition=Q(report_status=ReportStatus.PENDING,
                            received_at__isnull=True, received_by_staff__isnull=True)
                | Q(report_status__in=[ReportStatus.RECEIVED, ReportStatus.RETURNED],
                    received_at__isnull=False, received_by_staff__isnull=False,
                    received_at__gte=F("found_at")),
                name="report_receipt_complete",
            ),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding and self.report_status != ReportStatus.PENDING:
            raise ValidationError("รายการใหม่ต้องรอยืนยันการรับฝาก")
        if not self._state.adding:
            old = FoundReport.objects.select_for_update().get(pk=self.pk)
            if old.report_status != ReportStatus.PENDING or self.report_status == ReportStatus.RETURNED:
                raise ValidationError("ปิดรายการรับฝากผ่านการส่งมอบเท่านั้น")
            if (old.lost_post_id, old.reporter_user_id, old.recorded_by_staff_id) != (
                self.lost_post_id, self.reporter_user_id, self.recorded_by_staff_id
            ):
                raise ValidationError("เปลี่ยนประกาศหรือผู้บันทึกการแจ้งพบไม่ได้")
        if not Post.objects.select_for_update().published().filter(
            pk=self.lost_post_id, post_type=PostType.LOST
        ).exists():
            raise ValidationError("ต้องแจ้งพบผ่านประกาศของหายที่เผยแพร่อยู่")
        if self.recorded_by_staff_id and self._state.adding:
            require_staff(self.recorded_by_staff_id)
        if self.received_by_staff_id:
            require_staff(self.received_by_staff_id)
        super().save(*args, **kwargs)


class ClaimStatus(models.TextChoices):
    PENDING = "รอตรวจสอบ"
    APPROVED = "อนุมัติ"
    REJECTED = "ไม่ผ่าน"


def approved_once(field):
    # MySQL allows multiple NULL entries in a unique index. Only approvals
    # contribute a source ID, so pending or rejected claims may coexist.
    return models.UniqueConstraint(
        Case(When(claim_status=ClaimStatus.APPROVED, then=F(field)), output_field=models.IntegerField()),
        name=f"claim_one_approval_per_{field}",
    )


# P5. Only the claim stores the recipient and the source of the request.
class Claim(models.Model):
    claim_id = models.AutoField(primary_key=True)
    claimant = models.ForeignKey(Account, models.PROTECT, related_name="claims")
    found_post = models.ForeignKey(
        Post, models.PROTECT, null=True, blank=True, related_name="claims"
    )
    report = models.ForeignKey(
        FoundReport, models.PROTECT, null=True, blank=True, related_name="claims"
    )
    submitted_at = models.DateTimeField(default=timezone.now, db_default=Now())
    claim_status = models.CharField(
        max_length=20, choices=ClaimStatus.choices,
        default=ClaimStatus.PENDING, db_default=ClaimStatus.PENDING,
    )
    private_answer = models.TextField(null=True, blank=True)
    evidence_image_path = models.CharField(max_length=255, null=True, blank=True)
    inspection_note = models.TextField(null=True, blank=True)
    inspected_at = models.DateTimeField(null=True, blank=True)
    inspected_by_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="inspected_claims"
    )
    decided_by_staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="decided_claims"
    )
    decision_note = models.TextField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "CLAIM"
        indexes = [
            models.Index(fields=["claimant", "submitted_at"], name="claim_history"),
            models.Index(fields=["claim_status", "submitted_at"], name="claim_review_queue"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=exactly_one("found_post", "report"), name="claim_one_source"
            ),
            models.CheckConstraint(
                condition=present("private_answer") | present("evidence_image_path"),
                name="claim_requires_evidence",
            ),
            models.CheckConstraint(
                condition=Q(inspected_at__isnull=True, inspected_by_staff__isnull=True,
                            inspection_note__isnull=True)
                | (Q(inspected_at__isnull=False, inspected_by_staff__isnull=False,
                     inspected_at__gte=F("submitted_at")) & present("inspection_note")),
                name="claim_inspection_complete",
            ),
            models.CheckConstraint(
                condition=Q(claim_status=ClaimStatus.PENDING, decided_by_staff__isnull=True,
                            decided_at__isnull=True, decision_note__isnull=True)
                | (Q(claim_status__in=[ClaimStatus.APPROVED, ClaimStatus.REJECTED],
                     inspected_at__isnull=False, decided_by_staff__isnull=False,
                     decided_at__isnull=False, decided_at__gte=F("inspected_at"))
                   & present("decision_note")),
                name="claim_decision_complete",
            ),
            approved_once("found_post"),
            approved_once("report"),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding and self.claim_status != ClaimStatus.PENDING:
            raise ValidationError("คำขอใหม่ต้องรอตรวจสอบ")
        if not self._state.adding:
            old = Claim.objects.select_for_update().get(pk=self.pk)
            if old.claim_status != ClaimStatus.PENDING:
                raise ValidationError("คำขอมีผลการพิจารณาแล้ว")
            if (old.claimant_id, old.found_post_id, old.report_id) != (
                self.claimant_id, self.found_post_id, self.report_id
            ):
                raise ValidationError("เปลี่ยนผู้ยื่นหรือที่มาของคำขอไม่ได้")
        if self.found_post_id is not None:
            valid = Post.objects.select_for_update().published().filter(
                pk=self.found_post_id, post_type=PostType.FOUND,
                received_at__lte=self.submitted_at,
            ).exists()
            if not valid:
                raise ValidationError("ประกาศเก็บของได้ต้องรับฝากและเผยแพร่อยู่")
            # Only for a new claim, so staff can still reject an older one.
            if self._state.adding and self.found_post.author_user_id == self.claimant_id:
                raise ValidationError("ขอรับคืนสิ่งของที่คุณลงประกาศเองไม่ได้")
        elif self.report_id is not None:
            valid = FoundReport.objects.select_for_update().filter(
                pk=self.report_id, report_status=ReportStatus.RECEIVED,
                received_at__lte=self.submitted_at,
                lost_post__post_status=PostStatus.PUBLISHED,
                lost_post__author_user_id=self.claimant_id,
            ).exists()
            if not valid:
                raise ValidationError("รายการแจ้งพบต้องรับฝากแล้วและตรงกับประกาศของผู้ยื่น")
        if self.inspected_by_staff_id:
            require_staff(self.inspected_by_staff_id)
        if self.decided_by_staff_id:
            require_staff(self.decided_by_staff_id, max_level=1)
        super().save(*args, **kwargs)


# Main feature 6. Not in the SA document's six tables; added with the team's approval.
class ChatMessage(models.Model):
    message_id = models.AutoField(primary_key=True)
    # The member who owns the conversation. staff is empty when the member wrote the message.
    user = models.ForeignKey(Account, models.PROTECT, related_name="chat_messages")
    staff = models.ForeignKey(
        Staff, models.PROTECT, null=True, blank=True, related_name="chat_replies"
    )
    body = models.TextField()
    sent_at = models.DateTimeField(default=timezone.now, db_default=Now())
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "CHAT_MESSAGE"
        indexes = [models.Index(fields=["read_at", "staff"], name="chat_unread")]
        constraints = [models.CheckConstraint(condition=present("body"), name="chat_body")]

    def save(self, *args, **kwargs):
        if self._state.adding and self.staff_id is not None:
            require_staff(self.staff_id)
        super().save(*args, **kwargs)


# P6. claim_id is unique, but handover_id is the independent primary key.
class Handover(models.Model):
    handover_id = models.AutoField(primary_key=True)
    claim = models.OneToOneField(Claim, models.PROTECT, related_name="handover")
    handed_at = models.DateTimeField(default=timezone.now, db_default=Now())
    return_point = models.CharField(max_length=120)
    handover_staff = models.ForeignKey(Staff, models.PROTECT, related_name="handovers")
    # Only record an extra lost post for a claim made through a found post.
    # For a direct report the lost post is available through claim.report.
    lost_post = models.OneToOneField(
        Post, models.PROTECT, null=True, blank=True, related_name="matched_handover"
    )

    class Meta:
        db_table = "HANDOVER"
        constraints = [
            models.CheckConstraint(condition=present("return_point"), name="handover_point"),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self._state.adding or self.pk is not None:
            raise ValidationError("ให้ระบบสร้างเลขการส่งมอบใหม่เสมอ และคงรายการเดิมไว้เป็นประวัติ")
        require_staff(self.handover_staff_id)
        claim = Claim.objects.select_for_update().get(pk=self.claim_id)
        if claim.claim_status != ClaimStatus.APPROVED or self.handed_at < claim.decided_at:
            raise ValidationError("ต้องอนุมัติคำขอก่อนส่งมอบ")
        lost_id = self.lost_post_id
        if claim.report_id is not None:
            if lost_id is not None:
                raise ValidationError("ประกาศของหายอ้างอิงผ่านรายการแจ้งพบอยู่แล้ว")
            report = FoundReport.objects.select_for_update().get(pk=claim.report_id)
            if report.report_status != ReportStatus.RECEIVED:
                raise ValidationError("รายการแจ้งพบไม่พร้อมส่งมอบ")
            lost_id = report.lost_post_id
            FoundReport.objects.filter(pk=report.pk).update(report_status=ReportStatus.RETURNED)
        else:
            closed = Post.objects.published().filter(
                pk=claim.found_post_id, post_type=PostType.FOUND,
            ).update(post_status=PostStatus.RETURNED)
            if closed != 1:
                raise ValidationError("ประกาศเก็บของได้ไม่พร้อมส่งมอบ")
        if lost_id is not None:
            closed = Post.objects.published().filter(
                pk=lost_id, post_type=PostType.LOST, author_user_id=claim.claimant_id,
            ).update(post_status=PostStatus.RETURNED)
            if closed != 1:
                raise ValidationError("ประกาศของหายปิดแล้วหรือเป็นของผู้ใช้คนอื่น")
        super().save(*args, **kwargs)
