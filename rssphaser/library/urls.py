from django.urls import path

from . import views, views_feeds, views_items, views_rules, views_sharing

urlpatterns = [
    path("", views.collection_list, name="collection_list"),
    path("new/", views.collection_new, name="collection_new"),
    path("<int:pk>/", views.collection_detail, name="collection_detail"),
    path("<int:pk>/edit/", views.collection_edit, name="collection_edit"),
    path("<int:pk>/delete/", views.collection_delete, name="collection_delete"),
    path("<int:pk>/rules/new/", views_rules.rule_new, name="rule_new"),
    path("<int:pk>/rules/<int:rule_pk>/toggle/", views_rules.rule_toggle, name="rule_toggle"),
    path("<int:pk>/rules/<int:rule_pk>/delete/", views_rules.rule_delete, name="rule_delete"),
    path("<int:pk>/rules/<int:rule_pk>/apply/", views_rules.rule_apply, name="rule_apply"),
    path("<int:pk>/share/new/", views_sharing.share_new, name="share_new"),
    path("<int:pk>/share/<int:share_pk>/role/", views_sharing.share_role, name="share_role"),
    path("<int:pk>/share/<int:share_pk>/delete/", views_sharing.share_delete, name="share_delete"),
    path("<int:pk>/feeds/new/", views_feeds.collection_feed_new, name="collection_feed_new"),
    path(
        "<int:pk>/feeds/<int:link_pk>/revoke/",
        views_feeds.collection_feed_revoke,
        name="collection_feed_revoke",
    ),
    path("<int:pk>/transfer/", views_sharing.collection_transfer, name="collection_transfer"),
    path("<int:pk>/items/add-link/", views_items.collection_add_link, name="collection_add_link"),
    path("<int:pk>/items/<int:item_pk>/note/", views_items.item_note, name="item_note"),
    path("<int:pk>/items/<int:item_pk>/up/", views_items.item_up, name="item_up"),
    path("<int:pk>/items/<int:item_pk>/down/", views_items.item_down, name="item_down"),
    path("<int:pk>/items/<int:item_pk>/remove/", views_items.item_remove, name="item_remove"),
    path("<int:pk>/items/<int:item_pk>/undo/", views_items.item_undo, name="item_undo"),
    path("<int:pk>/items/<int:item_pk>/move/", views_items.item_move, name="item_move"),
    path("<int:pk>/items/<int:item_pk>/comments/", views_items.comment_add, name="comment_add"),
    path(
        "<int:pk>/items/<int:item_pk>/comments/<int:comment_pk>/delete/",
        views_items.comment_delete,
        name="comment_delete",
    ),
]
