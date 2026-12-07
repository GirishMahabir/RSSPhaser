import pytest
from django.core.exceptions import ValidationError

from rssphaser.accounts.models import User
from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.filtering.services import (
    compile_lists,
    create_list,
    ensure_general_list,
    rename_list,
)


def test_ensure_general_list_is_idempotent(db):
    workspace = User.objects.create_user("alice").personal_workspace
    first = ensure_general_list(workspace)
    assert ensure_general_list(workspace) == first
    ensure_personal_workspace(workspace.personal_owner)
    assert KeywordList.objects.filter(workspace=workspace).count() == 1


def test_compile_skips_disabled_and_maps_kinds(db):
    workspace = User.objects.create_user("alice").personal_workspace
    keyword_list = KeywordList.objects.create(workspace=workspace, name="Linux")
    Keyword.objects.create(keyword_list=keyword_list, term="Kernel", weight=3)
    Keyword.objects.create(keyword_list=keyword_list, term="rc", mode="contains")
    Keyword.objects.create(keyword_list=keyword_list, term="Spam", kind="exclude")
    Keyword.objects.create(keyword_list=keyword_list, term="Off", enabled=False)
    rules = compile_lists(
        KeywordList.objects.prefetch_related("keywords").filter(pk=keyword_list.pk)
    )
    assert not rules.keep_all
    (rule,) = rules.lists
    assert rule.list_id == keyword_list.pk
    assert {(t.needle, t.mode, t.weight) for t in rule.include} == {
        ("kernel", "word", 3),
        ("rc", "contains", 1),
    }
    assert [t.needle for t in rule.exclude] == ["spam"]
    assert compile_lists([keyword_list], keep_all=True).keep_all


def test_compile_query_count(db, django_assert_max_num_queries):
    workspace = User.objects.create_user("alice").personal_workspace
    for n in range(3):
        keyword_list = KeywordList.objects.create(workspace=workspace, name=f"L{n}")
        Keyword.objects.bulk_create(
            Keyword(keyword_list=keyword_list, term=f"term{i}") for i in range(10)
        )
    lists = KeywordList.objects.filter(workspace=workspace).prefetch_related("keywords")
    with django_assert_max_num_queries(2):
        rules = compile_lists(lists)
    assert len(rules.lists) == 4  # three lists plus General


def test_list_services_refuse_a_name_whose_key_is_too_long(db):
    workspace = User.objects.create_user("alice").personal_workspace
    expanding_name = "ﷺ" * 6  # NFKC expands each character to eighteen
    with pytest.raises(ValidationError):
        create_list(workspace, expanding_name)
    keyword_list = create_list(workspace, "Linux")
    with pytest.raises(ValidationError):
        rename_list(keyword_list, expanding_name)
    keyword_list.refresh_from_db()
    assert keyword_list.name == "Linux"
