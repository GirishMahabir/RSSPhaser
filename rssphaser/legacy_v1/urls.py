from django.urls import path
from django.views.generic import RedirectView

from . import views

# v1 used these paths without a trailing slash, so they are spelled exactly so here.
# Login and logout pass the query string on so v1 links such as /login?next=... keep working.
# /logout only reaches allauth's confirmation page: signing out stays a POST.
urlpatterns = [
    path("login", RedirectView.as_view(pattern_name="account_login", query_string=True)),
    path("logout", RedirectView.as_view(pattern_name="account_logout", query_string=True)),
    path("sources", views.sources),
    path("keywords", views.keywords),
]
