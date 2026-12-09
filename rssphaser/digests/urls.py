from django.urls import path

from . import views, views_contacts, views_runs

urlpatterns = [
    path("", views.digest_list, name="digest_list"),
    path("new/", views.digest_new, name="digest_new"),
    path("<int:pk>/", views.digest_edit, name="digest_edit"),
    path("<int:pk>/delete/", views.digest_delete, name="digest_delete"),
    path("<int:pk>/preview/", views.digest_preview, name="digest_preview"),
    path("<int:pk>/preview/body/", views.digest_preview_body, name="digest_preview_body"),
    path("<int:pk>/test/", views.digest_test_send, name="digest_test_send"),
    path("<int:pk>/toggle/", views.digest_toggle, name="digest_toggle"),
    path("<int:pk>/send/", views_runs.digest_send_now, name="digest_send_now"),
    path("<int:pk>/runs/", views_runs.digest_runs, name="digest_runs"),
    path("runs/<int:run_pk>/", views_runs.run_review, name="run_review"),
    path("runs/<int:run_pk>/preview/body/", views_runs.run_preview_body, name="run_preview_body"),
    path("runs/<int:run_pk>/test/", views_runs.run_test_send, name="run_test_send"),
    path("runs/<int:run_pk>/intro/", views_runs.run_intro, name="run_intro"),
    path("runs/<int:run_pk>/approve/", views_runs.run_approve, name="run_approve"),
    path("runs/<int:run_pk>/skip/", views_runs.run_skip, name="run_skip"),
    path(
        "runs/<int:run_pk>/items/<int:item_pk>/included/",
        views_runs.run_item_included,
        name="run_item_included",
    ),
    path("runs/<int:run_pk>/items/<int:item_pk>/up/", views_runs.run_item_up, name="run_item_up"),
    path(
        "runs/<int:run_pk>/items/<int:item_pk>/down/",
        views_runs.run_item_down,
        name="run_item_down",
    ),
    path("contacts/", views_contacts.contact_list, name="contact_list"),
    path("contacts/new/", views_contacts.contact_new, name="contact_new"),
    path("contacts/<int:pk>/edit/", views_contacts.contact_edit, name="contact_edit"),
    path("contacts/<int:pk>/delete/", views_contacts.contact_delete, name="contact_delete"),
]
