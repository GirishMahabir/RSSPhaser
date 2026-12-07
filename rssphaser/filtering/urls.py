from django.urls import path

from . import views

urlpatterns = [
    path("", views.wordlist_list, name="wordlist_list"),
    path("<int:pk>/", views.wordlist_detail, name="wordlist_detail"),
    path("<int:pk>/rename/", views.wordlist_rename, name="wordlist_rename"),
    path("<int:pk>/delete/", views.wordlist_delete, name="wordlist_delete"),
    path("<int:pk>/test/", views.wordlist_test, name="wordlist_test"),
    path("<int:pk>/terms/", views.wordlist_term_add, name="wordlist_term_add"),
    path("<int:pk>/terms/bulk/", views.wordlist_term_bulk, name="wordlist_term_bulk"),
    path("<int:pk>/terms/<int:term_pk>/", views.wordlist_term, name="wordlist_term"),
]
