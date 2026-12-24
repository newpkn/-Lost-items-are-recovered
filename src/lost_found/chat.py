"""Members ask the admins; level 1 and 2 staff share one inbox (main feature 6)."""
from datetime import timedelta

from django.core.paginator import Paginator
from django.db.models import Count, Max, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from .access import access, lock_submitter, page
from .forms import ChatForm
from .models import Account, ChatMessage

SHOWN = 200


def conversation(request, user, template_title, section, here):
    """Show one member's conversation, or add a message to it. Callers check who may see it."""
    thread = ChatMessage.objects.filter(user=user)
    form = ChatForm(request.POST or None)
    form.fields["body"].widget.attrs["placeholder"] = "พิมพ์คำตอบ" if request.staff else "พิมพ์ข้อความถึงแอดมิน"
    if request.method == "POST" and form.is_valid():
        lock_submitter(request)
        body = form.cleaned_data["body"]
        last = thread.order_by("-pk").first()
        staff_id = request.staff.pk if request.staff else None
        # A repeated click, not a second message (NFR-4.2).
        repeated = (last and last.staff_id == staff_id and last.body == body
                    and timezone.now() - last.sent_at < timedelta(seconds=10))
        if not repeated:
            ChatMessage.objects.create(user=user, staff=request.staff, body=body)
        return redirect(here)
    rows = list(thread.order_by("-pk")[:SHOWN])[::-1]
    if request.method == "GET" and rows:
        # A message newer than this page stays unread. Older ones beyond SHOWN also become
        # read: no page lists them, so their unread mark could never be cleared.
        thread.filter(pk__lte=rows[-1].pk, read_at__isnull=True,
                      staff__isnull=bool(request.staff)).update(read_at=timezone.now())
    return page(request, "chat", template_title, section, rows=rows, form=form, other=user,
                clipped=len(rows) == SHOWN, shown=SHOWN)


@access("user")
def my_chat(request):
    return conversation(request, request.member, "ติดต่อแอดมิน", "chat", "chat")


@access("staff", 2, methods=("GET",))
def inbox(request):
    latest = ChatMessage.objects.filter(user=OuterRef("pk")).order_by("-pk")
    people = Account.objects.annotate(
        last_at=Max("chat_messages__sent_at"),
        waiting=Count("chat_messages", filter=Q(chat_messages__staff__isnull=True,
                                                chat_messages__read_at__isnull=True)),
        last_body=Subquery(latest.values("body")[:1]),
        last_staff=Subquery(latest.values("staff_id")[:1]),
    ).filter(last_at__isnull=False).order_by("-last_at")
    return page(request, "chats", "แชตของผู้ใช้", "chats",
                people=Paginator(people, 20).get_page(request.GET.get("page")))


@access("staff", 2)
def reply(request, pk):
    # Staff answer existing conversations; members start them.
    members = Account.objects.filter(chat_messages__isnull=False).distinct()
    user = get_object_or_404(members, pk=pk)
    return conversation(request, user, f"{user.first_name} {user.last_name}", "chats", request.path)
