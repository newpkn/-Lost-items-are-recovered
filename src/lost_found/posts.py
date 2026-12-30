from datetime import datetime

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .access import access, lock_submitter, page
from .forms import PostForm, ReceiptForm, store_photo
from .models import Post, PostType, PostStatus, Claim


@access(methods=("GET",))
def home(request):
    items = Post.objects.published()
    filters = [
        ("category", "หมวดหมู่", "category_text"),
        ("color", "สี", "color_text"),
        ("place", "สถานที่", "place_text"),
    ]
    options = [(key, label, request.GET.get(key, ""), items.order_by(field).values_list(
        field, flat=True
    ).distinct()) for key, label, field in filters]
    keyword = request.GET.get("q", "").strip()[:200]
    kind = request.GET.get("kind", "")
    if keyword:
        items = items.filter(Q(item_name__icontains=keyword) | Q(place_text__icontains=keyword))
    if kind in PostType.values:
        items = items.filter(post_type=kind)
    selected = 0
    for key, label, field in filters:
        value = request.GET.get(key, "")
        if value:
            selected += 1
            items = items.filter(**{field: value})
    results = Paginator(items.public_details().order_by("-post_id"), 6).get_page(request.GET.get("page"))
    return page(request, "catalogue", "ค้นหาประกาศ", "home", results=results, options=options,
                keyword=keyword, kind=kind, selected=selected, types=PostType.values,
                filtered=bool(keyword or selected or kind))


@access(methods=("GET",))
def detail(request, pk):
    post = get_object_or_404(Post.objects.published(), pk=pk)
    own = request.member and post.author_user_id == request.member.pk
    return page(request, "detail", post.item_name, "home", post=post, own=own)


def owned(request):
    return Post.objects.filter(**(
        {"author_staff": request.staff} if request.staff else {"author_user": request.member}
    ))


@access("signed", methods=("GET",))
def own(request):
    return page(request, "own", "ประกาศที่ลงแทน" if request.staff else "ประกาศของฉัน",
                "own", posts=owned(request).order_by("-pk"))


def already_pending(request, post):
    """True if the same author already has this exact post waiting for review."""
    fields = [name for name in PostForm.Meta.fields if name != "picture"] + ["post_type"]
    # Compare in Python: MySQL collation treats some different Thai tone marks as equal.
    return any(
        all(getattr(row, name) == getattr(post, name) for name in fields)
        for row in owned(request).filter(post_status=PostStatus.PENDING)
    )


@access("signed")
def edit(request, pk=None):
    if pk:
        source = owned(request)
        if request.method == "POST":
            source = source.select_for_update()
        post = get_object_or_404(source, pk=pk, post_status__in=[PostStatus.PENDING, PostStatus.REVISE])
        if post.received_at and post.post_status != PostStatus.REVISE:
            raise PermissionDenied
    else:
        found = request.staff or request.GET.get("type") == "found"
        post = Post(post_type=PostType.FOUND if found else PostType.LOST,
                    author_user=request.member, author_staff=request.staff)
    form = PostForm(request.POST or None, request.FILES or None, instance=post)
    if request.method == "POST" and form.is_valid():
        post = form.save(commit=False)
        if not pk:
            lock_submitter(request)
            if already_pending(request, post):
                messages.info(request, "ส่งประกาศนี้ให้เจ้าหน้าที่ตรวจแล้ว ไม่ได้บันทึกซ้ำ")
                return redirect("own")
        if form.cleaned_data["picture"]:
            post.image_path = store_photo(form.cleaned_data["picture"], "posts")
        post.post_status = PostStatus.PENDING
        post.reviewed_at = post.reviewed_by_staff = post.review_note = None
        post.save()
        messages.success(request, "ส่งประกาศให้เจ้าหน้าที่ตรวจแล้ว")
        return redirect("own")
    title = "แก้ไขประกาศ" if pk else ("ลงประกาศแทนผู้เก็บของได้" if request.staff else "ลงประกาศ")
    return page(request, "edit", title, "own", form=form, post=post, editing=bool(pk))


@access("user")
def self_found(request, pk):
    """The owner found the lost item without the website and closes the post."""
    if request.method == "POST":
        post = get_object_or_404(owned(request).select_for_update(), pk=pk, post_type=PostType.LOST)
        if post.post_status == PostStatus.SELF_FOUND:
            messages.info(request, "ปิดประกาศนี้แล้ว")
        else:
            post.post_status = PostStatus.SELF_FOUND
            post.save()
            messages.success(request, f"ปิดประกาศ P{post.pk:03d} แล้ว ดีใจด้วยที่เจอของ")
    return redirect("own")


@access("staff", 2, methods=("GET",))
def reviews(request):
    queue = Post.objects.filter(post_status=PostStatus.PENDING).order_by("pk")
    waiting = queue.filter(post_type=PostType.FOUND, received_at__isnull=True)
    ready = queue.exclude(pk__in=waiting)
    return page(request, "reviews", "ตรวจประกาศ", "reviews", waiting=waiting, ready=ready)


def content_mark(post):
    """Changes whenever the author changes the post."""
    fields = [name for name in PostForm.Meta.fields if name != "picture"] + ["image_path"]
    return salted_hmac("review", repr([str(getattr(post, name)) for name in fields]), algorithm="sha256").hexdigest()


@access("staff", 2)
def review(request, pk):
    source = Post.objects.filter(post_status=PostStatus.PENDING)
    if request.method == "POST":
        source = source.select_for_update()
    post = get_object_or_404(source, pk=pk)
    action = request.POST.get("action") if request.method == "POST" else None
    seen = content_mark(post)
    # The author may edit while a reviewer has the page open: never accept unseen content (BR-2.9).
    if action in ("approve", "receive") and request.POST.get("seen", seen) != seen:
        raise ValidationError("ผู้ลงประกาศแก้ไขประกาศนี้ระหว่างที่คุณเปิดดู กรุณาตรวจข้อมูลล่าสุดอีกครั้ง")
    receipt_form = None
    if post.post_type == PostType.FOUND and not post.received_at:
        receipt_form = ReceiptForm(
            timezone.make_aware(datetime.combine(post.event_date, post.event_time)),
            "ได้รับของจริงและตรวจแล้วว่าตรงกับประกาศ", request.staff.return_point,
            request.POST if action == "receive" else None,
        )
    if action == "receive":
        if receipt_form is None:
            raise ValidationError("ตรวจสอบจุดรับคืนและสถานะรับฝากอีกครั้ง")
        if receipt_form.is_valid():
            post.received_at = receipt_form.cleaned_data["received_at"]
            post.return_point = receipt_form.cleaned_data["return_point"]
            post.received_by_staff = request.staff
            post.save()
            messages.success(request, "ยืนยันรับฝากแล้ว")
            return redirect("review", pk)
    elif request.method == "POST":
        note = request.POST.get("review_note", "").strip()[:3000]
        if action == "approve":
            if request.staff.permission_level != 1:
                raise PermissionDenied
            if post.post_type == PostType.FOUND and not post.received_at:
                raise ValidationError("ยืนยันการรับฝากของจริงก่อนอนุมัติ")
            post.post_status = PostStatus.PUBLISHED
        elif action == "revise" and note:
            post.post_status = PostStatus.REVISE
        else:
            raise ValidationError("ระบุรายละเอียดที่ต้องการให้แก้ไข")
        post.review_note, post.reviewed_at, post.reviewed_by_staff = note, timezone.now(), request.staff
        post.save()
        messages.success(request, f"บันทึกประกาศ P{post.pk:03d} · {post.post_status}")
        return redirect("reviews")
    return page(request, "review", "ตรวจและอนุมัติประกาศ", "reviews", post=post,
                receipt_form=receipt_form, seen=seen)


@access(methods=("GET",))
def picture(request, pk, evidence=False):
    reviewer = request.staff and request.staff.permission_level <= 2
    if evidence:
        if not reviewer:
            raise PermissionDenied
        path = get_object_or_404(Claim, pk=pk).evidence_image_path
        folder = "claims/"
    else:
        source = Post.objects.all()
        if not reviewer:
            visible = Q(post_status=PostStatus.PUBLISHED)
            if request.member:
                visible |= Q(author_user=request.member)
            if request.staff:
                visible |= Q(author_staff=request.staff)
            source = source.filter(visible)
        path = get_object_or_404(source, pk=pk).image_path
        folder = "posts/"
    if not path or not path.startswith(folder) or not default_storage.exists(path):
        raise Http404
    return FileResponse(default_storage.open(path, "rb"), content_type="image/jpeg")
