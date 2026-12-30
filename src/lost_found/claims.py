import re
from itertools import groupby

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from .access import access, lock_submitter, page
from .forms import ClaimForm, DeliveryForm, store_photo
from .models import Claim, ClaimStatus, FoundReport, Handover, Post, PostStatus, PostType, ReportStatus
from .reports import same_item


def claims():
    return Claim.objects.select_related("found_post", "report__lost_post", "claimant", "handover")


def item(claim):
    return claim.found_post or claim.report.lost_post


def source(claim):
    return {"found_post_id": claim.found_post_id, "report_id": claim.report_id}


@access("user")
def submit(request, pk, direct=False):
    report = None
    if direct:
        reports = FoundReport.objects.filter(
            lost_post__author_user=request.member, lost_post__post_status=PostStatus.PUBLISHED,
            report_status=ReportStatus.RECEIVED,
        )
        report = get_object_or_404(reports, pk=pk)
        post = report.lost_post
        target = {"report": report}
    else:
        post = get_object_or_404(Post.objects.published(), pk=pk, post_type=PostType.FOUND)
        target = {"found_post": post}
    if post.author_user_id == request.member.pk and not direct:
        messages.error(request, "ขอรับคืนสิ่งของที่คุณลงประกาศเองไม่ได้")
        return redirect("detail", post.pk)
    if request.method == "POST":
        lock_submitter(request)  # a second click waits here, then finds the first claim
    others = Claim.objects.filter(**target)
    existing = others.filter(claimant=request.member).exclude(claim_status=ClaimStatus.REJECTED).first()
    if existing or others.filter(claim_status=ClaimStatus.APPROVED).exists():
        messages.info(request, "คุณมีคำขอสำหรับรายการนี้แล้ว" if existing else "รายการนี้อยู่ระหว่างส่งมอบ")
        return redirect("my_claims" if existing else "home")
    form = ClaimForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        photo = form.cleaned_data["evidence"]
        claim = Claim.objects.create(
            claimant=request.member, **target,
            private_answer=form.cleaned_data["private_answer"] or None,
            evidence_image_path=store_photo(photo, "claims") if photo else None,
        )
        messages.success(request, f"ส่งคำขอ C{claim.pk:03d} แล้ว กรุณารอเจ้าหน้าที่ตรวจสอบ")
        return redirect("my_claims")
    return page(request, "claim_edit", "ขอรับคืนสิ่งของ", "my_claims", form=form, post=post, report=report)


@access("user", methods=("GET",))
def my_claims(request):
    return page(request, "claims", "คำขอของฉัน", "my_claims",
                claims=claims().filter(claimant=request.member).order_by("-pk"))


@access("user", methods=("GET",))
def ticket(request, pk):
    claim = get_object_or_404(claims(), pk=pk, claimant=request.member, claim_status=ClaimStatus.APPROVED)
    return page(request, "ticket", "ข้อมูลรับคืน", "my_claims", claim=claim, post=item(claim))


@access("staff", 2, methods=("GET",))
def queue(request):
    pending = claims().filter(
        Q(found_post__post_status=PostStatus.PUBLISHED)
        | Q(report__report_status=ReportStatus.RECEIVED, report__lost_post__post_status=PostStatus.PUBLISHED),
        claim_status=ClaimStatus.PENDING,
    ).order_by(
        "found_post_id", "report_id", "submitted_at"
    )
    groups = []
    for key, records in groupby(pending, key=source):
        rows = list(records)
        groups.append((item(rows[0]), rows[0].report, rows))
    return page(request, "queue", "ตรวจคำขอรับคืน", "queue", groups=groups)


@access("staff", 2)
def inspect(request, pk):
    query = claims()
    if request.method == "POST":
        query = query.select_for_update()
    claim = get_object_or_404(query, pk=pk, claim_status=ClaimStatus.PENDING)
    others = Claim.objects.filter(**source(claim)).exclude(pk=pk)
    assigned = others.filter(claim_status=ClaimStatus.APPROVED).exists()
    if request.method == "POST":
        action = request.POST.get("action")
        deciding = action in ("approve", "reject")
        if action != "hold" and not (deciding and request.staff.permission_level == 1):
            raise PermissionDenied
        note = request.POST.get("inspection_note", "").strip()[:3000]
        reason = request.POST.get("decision_note", "").strip()[:3000]
        if not note:
            problem = "กรอกผลตรวจหลักฐานก่อนบันทึก"
        elif assigned and action == "approve":
            problem = "อนุมัติคำขออื่นสำหรับชิ้นนี้แล้ว"
        elif deciding and not reason:
            problem = "กรอกเหตุผลประกอบการพิจารณา"
        else:
            if not claim.inspected_at or note != claim.inspection_note:
                claim.inspected_by_staff, claim.inspected_at = request.staff, timezone.now()
                claim.inspection_note = note
            if deciding:
                claim.claim_status = ClaimStatus.APPROVED if action == "approve" else ClaimStatus.REJECTED
                claim.decided_at, claim.decided_by_staff = timezone.now(), request.staff
                claim.decision_note = reason
            claim.save()
            messages.success(request, f"บันทึกคำขอ C{claim.pk:03d} · {claim.claim_status}")
            return redirect("queue")
        messages.error(request, problem)  # Shown on the same page, so nothing typed is lost.
    else:
        note, reason = claim.inspection_note or "", ""
    return page(request, "inspect", "ตรวจสอบความเป็นเจ้าของ", "queue", claim=claim, post=item(claim),
                others=others, assigned=assigned, note=note, reason=reason)


def search(rows, text, history=False):
    if not text:
        return rows
    match = re.fullmatch("([CH]?)([0-9]{1,10})", text)
    # Items still waiting have no handover number yet.
    if not match or (match[1] == "H" and not history):
        return rows.none()
    number = int(match[2])
    if match[1] == "H":
        return rows.filter(pk=number)
    if match[1] == "C" or not history:
        return rows.filter(claim_id=number)
    return rows.filter(Q(pk=number) | Q(claim_id=number))


@access("staff", 2, methods=("GET",))
def handovers(request, history=False):
    term = request.GET.get("q", "").upper().strip()[:20]
    if history:
        rows = Handover.objects.select_related(
            "claim__claimant", "handover_staff", "claim__found_post", "claim__report__lost_post"
        ).order_by("-handed_at")
    else:
        rows = claims().filter(claim_status=ClaimStatus.APPROVED, handover__isnull=True).order_by("decided_at")
    return page(request, "handovers", "ประวัติการส่งมอบ" if history else "รอส่งมอบ", "handovers",
                history=history, rows=search(rows, term, history), term=term)


@access("staff", 2)
def deliver(request, pk):
    claim = get_object_or_404(claims(), pk=pk, claim_status=ClaimStatus.APPROVED, handover__isnull=True)
    form = DeliveryForm(claim, request.POST or None, initial={
        "return_point": (claim.report or claim.found_post).return_point,
        "handed_at": timezone.localtime(),
        "lost_post": claim.found_post and same_item(claim.found_post, claim.claimant),
    })
    if request.method == "POST" and form.is_valid():
        row = Handover.objects.create(
            claim=claim, handover_staff=request.staff, handed_at=form.cleaned_data["handed_at"],
            return_point=form.cleaned_data["return_point"], lost_post=form.cleaned_data.get("lost_post"),
        )
        return redirect("receipt", row.pk)
    return page(request, "deliver", "ตรวจผู้รับและส่งมอบ", "handovers",
                post=item(claim), claim=claim, form=form)


@access("staff", 2, methods=("GET",))
def receipt(request, pk):
    row = get_object_or_404(Handover, pk=pk)
    return page(request, "receipt", "บันทึกการส่งมอบแล้ว", "handovers",
                row=row, claim=row.claim, post=item(row.claim))
