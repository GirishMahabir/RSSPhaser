from django.urls import path

from . import views

urlpatterns = [
    path("f/<str:token>/rss.xml", views.feed_rss, name="feed_rss"),
    path("feed.xml", views.legacy_feed, name="legacy_feed"),
]
