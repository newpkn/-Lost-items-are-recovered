from django.urls import include, path

from . import views

urlpatterns = [
    path("status/", views.home, name="status"),
    path("", include("lost_found.urls")),
    path("health/", views.health, name="health"),
]
