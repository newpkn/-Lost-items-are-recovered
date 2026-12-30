"""Addresses while on the staff side (see access.TwoSignIns).

The pages both sides use get a second address under /admin/. Django prefers the last entry with a name,
so {% url %} and redirect() stay on the staff side by themselves.
"""
from django.urls import path

from config.urls import urlpatterns as site

from . import accounts as a, posts as p, reports as r

urlpatterns = site + [
    path("admin/logout/", a.logout, {"employee": True}, name="logout"),
    path("admin/profile/", a.profile, name="profile"),
    path("admin/posts/new/", p.edit, name="new"),
    path("admin/posts/mine/", p.own, name="own"),
    path("admin/posts/<int:pk>/", p.detail, name="detail"),
    path("admin/posts/<int:pk>/edit/", p.edit, name="edit"),
    path("admin/posts/<int:pk>/picture/", p.picture, name="picture"),
    path("admin/posts/<int:pk>/report/", r.report_new, name="report_new"),
]
