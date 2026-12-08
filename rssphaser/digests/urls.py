from django.urls import path

from . import views, views_contacts

urlpatterns = [
    path("", views.digest_list, name="digest_list"),
    path("new/", views.digest_new, name="digest_new"),
    path("<int:pk>/", views.digest_edit, name="digest_edit"),
    path("<int:pk>/delete/", views.digest_delete, name="digest_delete"),
    path("<int:pk>/toggle/", views.digest_toggle, name="digest_toggle"),
    path("contacts/", views_contacts.contact_list, name="contact_list"),
    path("contacts/new/", views_contacts.contact_new, name="contact_new"),
    path("contacts/<int:pk>/edit/", views_contacts.contact_edit, name="contact_edit"),
    path("contacts/<int:pk>/delete/", views_contacts.contact_delete, name="contact_delete"),
]
