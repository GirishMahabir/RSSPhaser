from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.messages.utils import get_level_tags
from django.core.exceptions import ValidationError
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_POST

from rssphaser.accounts.permissions import member_workspace_or_404
from rssphaser.core.forms import error_text
from rssphaser.core.quotas import skipped_for_quota_text
from rssphaser.core.throttle import PREVIEW, throttled
from rssphaser.filtering import services
from rssphaser.filtering.forms import BulkTermsForm, KeywordForm, WordlistForm
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.sources.preview import preview_list

MAX_REJECTED_SHOWN = 10
# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "wordlists"


def _load_list(request, slug, pk) -> KeywordList:
    """The wordlist `pk` of workspace `slug`; 404 for outsiders and for other workspaces' lists."""
    workspace = member_workspace_or_404(request.user, slug)
    return get_object_or_404(
        KeywordList.objects.select_related("workspace"), pk=pk, workspace=workspace
    )


def _detail_context(keyword_list, **extra) -> dict:
    return {
        "workspace": keyword_list.workspace,
        "keyword_list": keyword_list,
        "is_general": services.is_general_list(keyword_list),
        "keywords": keyword_list.keywords.order_by("id"),
        "modes": Keyword.Mode.choices,
        "kinds": Keyword.Kind.choices,
        "subscriptions": services.subscriptions_using(keyword_list),
        "rules": services.rules_using(keyword_list),
        "nav_section": NAV_SECTION,
        **extra,
    }


def _render_detail(request, keyword_list, **extra):
    context = _detail_context(keyword_list, **extra)
    context.setdefault(
        "rename_form", WordlistForm(workspace=keyword_list.workspace, instance=keyword_list)
    )
    return render(request, "filtering/detail.html", context)


def _terms_response(request, keyword_list, level, text, *, new_term=None):
    """Show a term change's outcome: the terms partial for htmx, else redirect with a message.
    ``new_term`` holds the add row's values to show again after a refused add."""
    if request.htmx:
        context = _detail_context(
            keyword_list,
            feedback_class=get_level_tags()[level],
            feedback_text=text,
            new_term=new_term,
        )
        return render(request, "filtering/_terms.html", context)
    messages.add_message(request, level, text)
    return redirect("wordlist_detail", slug=keyword_list.workspace.slug, pk=keyword_list.pk)


@login_required
def wordlist_list(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    form = WordlistForm(request.POST or None, workspace=workspace)
    if request.method == "POST" and form.is_valid():
        try:
            keyword_list = services.create_list(workspace, form.cleaned_data["name"])
        except ValidationError as error:  # the workspace has all the wordlists it may have
            form.add_error(None, error)
        else:
            messages.success(request, _("Wordlist created."))
            return redirect("wordlist_detail", slug=slug, pk=keyword_list.pk)
    context = {
        "workspace": workspace,
        "wordlists": services.lists_with_counts(workspace),
        "form": form,
        "nav_section": NAV_SECTION,
    }
    return render(request, "filtering/list.html", context)


@login_required
@require_GET
def wordlist_detail(request, slug, pk):
    return _render_detail(request, _load_list(request, slug, pk))


@login_required
@require_POST
def wordlist_rename(request, slug, pk):
    keyword_list = _load_list(request, slug, pk)
    form = WordlistForm(request.POST, workspace=keyword_list.workspace, instance=keyword_list)
    if not form.is_valid():
        return _render_detail(request, keyword_list, rename_form=form)
    services.rename_list(keyword_list, form.cleaned_data["name"])
    messages.success(request, _("Wordlist renamed."))
    return redirect("wordlist_detail", slug=slug, pk=pk)


@login_required
def wordlist_delete(request, slug, pk):
    """Confirmation page on GET; deletes on POST."""
    keyword_list = _load_list(request, slug, pk)
    if services.is_general_list(keyword_list):
        messages.error(request, _("The general list cannot be deleted."))
        return redirect("wordlist_detail", slug=slug, pk=pk)
    if request.method == "POST":
        services.delete_list(keyword_list)
        messages.success(request, _("Wordlist deleted."))
        return redirect("wordlist_list", slug=slug)
    return render(request, "filtering/confirm_delete.html", _detail_context(keyword_list))


@login_required
@require_GET
@throttled(PREVIEW)
def wordlist_test(request, slug, pk):
    keyword_list = _load_list(request, slug, pk)
    result = preview_list(keyword_list)
    if request.htmx:
        return render(request, "filtering/_test_result.html", {"result": result})
    return _render_detail(request, keyword_list, result=result)


@login_required
@require_POST
def wordlist_term_add(request, slug, pk):
    keyword_list = _load_list(request, slug, pk)
    form = KeywordForm(request.POST)
    if not form.is_valid():
        return _terms_response(
            request, keyword_list, messages.ERROR, error_text(form), new_term=_typed_term(form)
        )
    try:
        services.add_keyword(keyword_list, form.save(commit=False))
    except ValidationError as error:  # the list has all the terms it may have
        return _terms_response(
            request,
            keyword_list,
            messages.ERROR,
            " ".join(error.messages),
            new_term=_typed_term(form),
        )
    return _terms_response(request, keyword_list, messages.SUCCESS, _("Term added."))


def _typed_term(form: KeywordForm) -> dict:
    """The term fields as the member typed them, for the add row."""
    return {name: form.data.get(name, "") for name in KeywordForm.Meta.fields}


def _describe_bulk_result(result: services.BulkResult) -> str:
    text = ngettext("Saved %(count)d term.", "Saved %(count)d terms.", result.saved) % {
        "count": result.saved
    }
    if result.skipped_for_quota:
        text = f"{text} {skipped_for_quota_text(result.skipped_for_quota)}"
    if not result.rejected:
        return text
    lines = [f"{item.line} ({item.reason})" for item in result.rejected[:MAX_REJECTED_SHOWN]]
    skipped = ngettext(
        "Skipped %(count)d line: %(lines)s",
        "Skipped %(count)d lines: %(lines)s",
        len(result.rejected),
    ) % {"count": len(result.rejected), "lines": "; ".join(lines)}
    return f"{text} {skipped}"


@login_required
@require_POST
def wordlist_term_bulk(request, slug, pk):
    keyword_list = _load_list(request, slug, pk)
    form = BulkTermsForm(request.POST)
    if not form.is_valid():
        return _terms_response(request, keyword_list, messages.ERROR, error_text(form))
    data = form.cleaned_data
    result = services.add_keywords_from_text(
        keyword_list, data["lines"], mode=data["mode"], kind=data["kind"]
    )
    is_partial = bool(result.rejected or result.skipped_for_quota)
    level = messages.WARNING if is_partial else messages.SUCCESS
    return _terms_response(request, keyword_list, level, _describe_bulk_result(result))


def _save_term(request, keyword_list, keyword):
    form = KeywordForm(request.POST, instance=keyword)
    if not form.is_valid():
        return _terms_response(request, keyword_list, messages.ERROR, error_text(form))
    form.save()
    return _terms_response(request, keyword_list, messages.SUCCESS, _("Term saved."))


def _toggle_term(request, keyword_list, keyword):
    services.toggle_keyword(keyword)
    return _terms_response(request, keyword_list, messages.SUCCESS, _("Term updated."))


def _delete_term(request, keyword_list, keyword):
    keyword.delete()
    return _terms_response(request, keyword_list, messages.SUCCESS, _("Term removed."))


TERM_ACTIONS = {"save": _save_term, "toggle": _toggle_term, "delete": _delete_term}


@login_required
@require_POST
def wordlist_term(request, slug, pk, term_pk):
    keyword_list = _load_list(request, slug, pk)
    keyword = get_object_or_404(Keyword, pk=term_pk, keyword_list=keyword_list)
    action = TERM_ACTIONS.get(request.POST.get("action"))
    if action is None:
        return HttpResponseBadRequest()
    return action(request, keyword_list, keyword)
