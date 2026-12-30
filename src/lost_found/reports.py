from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Case, F, IntegerField, Q, Value, When
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from .access import access, lock_submitter, page
from .forms import ReceiptForm, ReportForm
from .models import ChatMessage, Claim, ClaimStatus, FoundReport, Post, PostStatus, PostType, ReportStatus


TESTS = [
    ("category_text", "หมวดหมู่ตรงกัน", 40),
    ("color_text", "สีตรงกัน", 25),
    ("place_text", "สถานที่ตรงกัน", 20),
    ("event_date", "พบวันเดียวกันหรือวันถัดไป", 15),
]


def scored(lost):
    """Score all eligible found posts against one lost post in SQL."""
    points = {}
    for field, label, weight in TESTS:
        condition = Q(**{field: getattr(lost, field)})
        if field == "event_date":
            condition |= Q(event_date=lost.event_date + timedelta(days=1))
        points["pts_" + field] = Case(
            When(condition, then=Value(weight)), default=Value(0), output_field=IntegerField()
        )
    return Post.objects.published().filter(post_type=PostType.FOUND).annotate(
        **points
    ).annotate(score=sum(F(name) for name in points)).filter(score__gt=0).order_by("-score", "-pk")


def recommendations(lost):
    """Read at most three public candidates."""
    matches = list(scored(lost)[:3])
    for item in matches:
        item.reasons = [f"{label} +{weight}" for field, label, weight in TESTS
                        if getattr(item, "pts_" + field)]
    return matches


def same_item(found, owner):
    """The owner's open lost post for this found item, or None when nothing fits or two fit equally."""
    ranked = []
    for lost in Post.objects.published().filter(post_type=PostType.LOST, author_user=owner):
        row = scored(lost).filter(pk=found.pk).first()
        # 65 = category and colour. Nothing reaches it without the category.
        if row and row.score >= 65:
            ranked.append((row.score, lost.item_name == found.item_name, lost.pk, lost))
    ranked.sort(key=lambda entry: entry[:3], reverse=True)
    if not ranked or (len(ranked) > 1 and ranked[0][:2] == ranked[1][:2]):
        return None
    return ranked[0][3]


@access("user", methods=("GET",))
def matches(request):
    lost = Post.objects.published().filter(
        post_type=PostType.LOST, author_user=request.member
    ).order_by("-pk")
    selected = request.GET.get("post", "")
    item = get_object_or_404(lost, pk=int(selected)) if selected.isdecimal() and len(selected) < 11 else lost.first()
    return page(request, "matches", "คู่แนะนำ", "matches", lost=lost, post=item,
                pairs=recommendations(item) if item else [])


@access("user", methods=("GET",))
def notifications(request):
    request.session["alerts_seen"] = timezone.now().isoformat()
    lost = Post.objects.published().filter(post_type=PostType.LOST, author_user=request.member)
    pairs = [(item, choices[0]) for item in lost if (choices := recommendations(item))]
    direct = FoundReport.objects.select_related("lost_post").filter(
        lost_post__in=lost, report_status=ReportStatus.RECEIVED
    ).order_by("-received_at")
    # Receipt times are typed by staff and may be backdated, so remember what was listed.
    request.session["seen_reports"] = [report.pk for report in direct]
    decisions = Claim.objects.filter(claimant=request.member).exclude(
        claim_status=ClaimStatus.PENDING
    ).select_related("report__lost_post", "found_post", "handover").order_by("-decided_at")
    reviewed = Post.objects.filter(
        author_user=request.member, reviewed_at__isnull=False,
        post_status__in=[PostStatus.PUBLISHED, PostStatus.REVISE],
    ).order_by("-reviewed_at")
    return page(request, "notifications", "การแจ้งเตือนของฉัน", "notifications",
                pairs=pairs, reports=direct, claims=decisions, reviewed=reviewed,
                replies=ChatMessage.objects.filter(
                    user=request.member, staff__isnull=False, read_at__isnull=True).count())


@access("signed")
def report_new(request, pk=None):
    if request.staff and request.staff.permission_level > 2:
        raise PermissionDenied
    choices = Post.objects.published().filter(post_type=PostType.LOST).order_by("-pk")
    if pk is None:
        if not request.staff:
            raise PermissionDenied
        return page(request, "report_select", "บันทึกแจ้งพบแทน", "reports", posts=choices)
    # Only a closed post explains itself; one never published stays "not found" (TC-073).
    closed = {PostStatus.RETURNED: "คืนของแล้ว", PostStatus.SELF_FOUND: "ปิดแล้วเพราะเจ้าของเจอของเอง"}
    status = Post.objects.filter(pk=pk, post_type=PostType.LOST).values_list("post_status", flat=True).first()
    if status in closed:
        messages.error(request, f"ประกาศนี้{closed[status]} จึงแจ้งพบเพิ่มไม่ได้")
        return redirect("reports" if request.staff else "home")
    post = get_object_or_404(choices, pk=pk)
    if request.member and request.member.pk == post.author_user_id:
        raise PermissionDenied
    form = ReportForm(request.POST or None, initial={
        "return_point": request.staff.return_point if request.staff else ""
    })
    if request.member:
        del form.fields["reporter_name"]
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        source = dict(lost_post=post, reporter_user=request.member, recorded_by_staff=request.staff)
        lock_submitter(request)
        # Compare in Python: MySQL collation treats some different Thai tone marks as equal.
        if any(all(getattr(row, name) == value for name, value in values.items())
               for row in FoundReport.objects.filter(report_status=ReportStatus.PENDING, **source)):
            messages.info(request, "ส่งรายการแจ้งพบนี้แล้ว ไม่ได้บันทึกซ้ำ")
        else:
            FoundReport.objects.create(**source, **values)
            messages.success(request, "บันทึกแล้ว เจ้าของประกาศจะเห็นรายการเมื่อเจ้าหน้าที่ยืนยันรับฝาก")
        return redirect("reports" if request.staff else "home")
    return page(request, "report_edit", "บันทึกแจ้งพบแทน" if request.staff else "แจ้งว่าพบของ",
                "reports", post=post, form=form)


@access("staff", 2, methods=("GET",))
def reports(request):
    return page(request, "reports", "รายการแจ้งพบ", "reports",
                reports=FoundReport.objects.select_related("lost_post").order_by("received_at", "-pk"))


@access("staff", 2)
def receive(request, pk):
    query = FoundReport.objects.select_related("lost_post")
    if request.method == "POST":
        query = query.select_for_update()
    report = get_object_or_404(query, pk=pk)
    if request.method == "POST" and report.report_status != ReportStatus.PENDING:
        raise ValidationError("ตรวจสอบจุดรับคืนและสถานะการรับฝาก")
    receipt_form = None
    if report.report_status == ReportStatus.PENDING:
        receipt_form = ReceiptForm(
            report.found_at, "ตรวจว่าของจริงตรงกับรายการแจ้งพบแล้ว", report.return_point,
            request.POST if request.method == "POST" else None,
        )
    if request.method == "POST" and receipt_form.is_valid():
        report.return_point = receipt_form.cleaned_data["return_point"]
        report.received_at = receipt_form.cleaned_data["received_at"]
        report.received_by_staff = request.staff
        report.report_status = ReportStatus.RECEIVED
        report.save()
        messages.success(request, "รับฝากแล้ว รายการนี้ปรากฏในการแจ้งเตือนของเจ้าของประกาศแล้ว")
        return redirect("reports")
    person = report.reporter_user
    reporter = f"{person.first_name} {person.last_name}" if person else report.reporter_name
    return page(request, "receive", "ยืนยันรับฝากจากการแจ้งพบ", "reports",
                report=report, post=report.lost_post, receipt_form=receipt_form,
                reporter=reporter or "ไม่ทราบชื่อ")
