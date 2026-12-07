from django.urls import path

from . import views

urlpatterns = [
    path("settings/", views.account_settings, name="account_settings"),
    path("settings/profile/", views.profile, name="profile"),
    path("settings/export/", views.export_data, name="export_data"),
]
