from django.urls import path

from . import views, views_branding

urlpatterns = [
    path("settings/", views.account_settings, name="account_settings"),
    path("settings/profile/", views.profile, name="profile"),
    path("w/<slug:slug>/branding/", views_branding.workspace_branding, name="workspace_branding"),
    # Outside w/<slug>/ and without sign-in: email clients load it.
    path("logo/<slug:slug>/<str:hash16>", views_branding.workspace_logo, name="workspace_logo"),
    path("settings/export/", views.export_data, name="export_data"),
]
