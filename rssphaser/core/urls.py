from django.urls import path

from . import metrics, views

urlpatterns = [
    path("", views.home, name="home"),
    path("healthz", views.healthz, name="healthz"),
    path("readyz", views.readyz, name="readyz"),
    path("metrics", metrics.metrics, name="metrics"),
    path("robots.txt", views.robots_txt, name="robots_txt"),
    path("w/<slug:slug>/", views.workspace_dashboard, name="workspace_dashboard"),
    path("w/<slug:slug>/starter-pack/", views.starter_pack_apply, name="starter_pack_apply"),
]
