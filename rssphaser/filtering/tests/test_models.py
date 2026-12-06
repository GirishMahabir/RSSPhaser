import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from rssphaser.accounts.models import User
from rssphaser.filtering.models import Keyword, KeywordList


def test_personal_workspace_has_general_list(db):
    workspace = User.objects.create_user("alice").personal_workspace
    assert workspace.general_list is not None
    assert workspace.general_list.name == "General"
    assert workspace.general_list.workspace == workspace


def test_list_names_unique_per_workspace_ignoring_case(db):
    workspace = User.objects.create_user("alice").personal_workspace
    KeywordList.objects.create(workspace=workspace, name="Linux")
    with pytest.raises(IntegrityError), transaction.atomic():
        KeywordList.objects.create(workspace=workspace, name="linux ")


def test_same_name_in_two_workspaces_allowed(db):
    first = User.objects.create_user("alice").personal_workspace
    second = User.objects.create_user("bob").personal_workspace
    KeywordList.objects.create(workspace=first, name="Linux")
    KeywordList.objects.create(workspace=second, name="Linux")


@pytest.mark.parametrize("term", ["  ", "!!!", "--"])
def test_term_without_letters_or_digits_is_rejected(db, term):
    general = User.objects.create_user("alice").personal_workspace.general_list
    with pytest.raises(ValidationError) as excinfo:
        Keyword(keyword_list=general, term=term).full_clean()
    assert "term" in excinfo.value.message_dict


@pytest.mark.parametrize("term", ["C++", "CVE-"])
def test_term_with_letters_is_accepted(db, term):
    general = User.objects.create_user("alice").personal_workspace.general_list
    Keyword(keyword_list=general, term=term).full_clean()


def test_deleting_user_and_workspace_with_lists(db):
    user = User.objects.create_user("alice")
    KeywordList.objects.create(workspace=user.personal_workspace, name="Linux")
    user.delete()
    assert KeywordList.objects.count() == 0
