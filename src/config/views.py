from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe


def database_ready():
    """Confirm that Django can issue a real query using the app's MySQL account."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            return cursor.fetchone() == (1,)
    except DatabaseError:
        return False


@require_safe
def home(request):
    return render(request, "home.html", {"db_ready": database_ready()})


@require_safe
def health(request):
    ready = database_ready()
    return JsonResponse(
        {"web": "ok", "db": "ok" if ready else "unavailable"},
        status=200 if ready else 503,
    )
