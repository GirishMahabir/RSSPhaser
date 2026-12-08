from django.urls import path

from . import views

urlpatterns = [
    path("", views.inbox, name="inbox"),
    path("bulk/", views.inbox_bulk, name="inbox_bulk"),
    path("<int:pk>/", views.inbox_preview, name="inbox_preview"),
    path("<int:pk>/read/", views.inbox_item_action, {"action": "read"}, name="inbox_read"),
    path("<int:pk>/dismiss/", views.inbox_item_action, {"action": "dismiss"}, name="inbox_dismiss"),
    path("<int:pk>/save/", views.inbox_save, name="inbox_save"),
    path("<int:pk>/undo/", views.inbox_item_action, {"action": "undo"}, name="inbox_undo"),
]
