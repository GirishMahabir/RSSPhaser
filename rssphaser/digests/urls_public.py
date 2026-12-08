from django.urls import path

from . import views_public

urlpatterns = [
    path("u/<str:token>/", views_public.unsubscribe_page, name="digest_unsubscribe"),
]
