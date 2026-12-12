import pytest


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace
