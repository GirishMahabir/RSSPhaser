from allauth.account.decorators import secure_admin_login
from django.contrib import admin
from django.urls import include, path

from rssphaser.core.admin import health_view

# The admin has no sign-in of its own: allauth's flow applies the failed-login limit and,
# from M3, the second factor.
admin.site.login = secure_admin_login(admin.site.login)

urlpatterns = [
    path("admin/health/", admin.site.admin_view(health_view), name="instance_health"),
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    path("w/<slug:slug>/inbox/", include("rssphaser.articles.urls")),
    path("w/<slug:slug>/wordlists/", include("rssphaser.filtering.urls")),
    path("w/<slug:slug>/collections/", include("rssphaser.library.urls")),
    path("w/<slug:slug>/digests/", include("rssphaser.digests.urls")),
    path("w/<slug:slug>/sources/", include("rssphaser.sources.urls")),
    path("", include("rssphaser.digests.urls_public")),
    path("", include("rssphaser.accounts.urls")),
    path("", include("rssphaser.feeds.urls")),
    path("", include("rssphaser.legacy_v1.urls")),
    path("", include("rssphaser.core.urls")),
]
