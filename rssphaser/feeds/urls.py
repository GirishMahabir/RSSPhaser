from django.urls import path

from . import views, views_settings

urlpatterns = [
    path("f/<str:token>/rss.xml", views.feed_rss, name="feed_rss"),
    path("settings/feeds/", views_settings.feed_settings, name="feed_settings"),
    path(
        "settings/feeds/<int:pk>/revoke/", views_settings.feed_link_revoke, name="feed_link_revoke"
    ),
    path("feed.xml", views.legacy_feed, name="legacy_feed"),
]
