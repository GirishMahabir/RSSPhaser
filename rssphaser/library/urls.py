from django.urls import path

from . import views

urlpatterns = [
    path("", views.collection_list, name="collection_list"),
    path("new/", views.collection_new, name="collection_new"),
    path("<int:pk>/", views.collection_detail, name="collection_detail"),
    path("<int:pk>/edit/", views.collection_edit, name="collection_edit"),
    path("<int:pk>/delete/", views.collection_delete, name="collection_delete"),
]
