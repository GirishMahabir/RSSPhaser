from django.urls import path

from . import views

urlpatterns = [
    path("", views.source_list, name="source_list"),
    path("new/", views.source_new, name="source_new"),
    path("opml/", views.opml_export, name="opml_export"),
    path("opml/import/", views.opml_import, name="opml_import"),
    path("<int:pk>/", views.source_detail, name="source_detail"),
    path("<int:pk>/test/", views.source_test, name="source_test"),
    path("<int:pk>/attach/", views.source_attach, name="source_attach"),
    path("<int:pk>/detach/", views.source_detach, name="source_detach"),
    path("<int:pk>/unsubscribe/", views.source_unsubscribe, name="source_unsubscribe"),
]
