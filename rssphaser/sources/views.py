from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from rssphaser.accounts.permissions import member_workspace_or_404
from rssphaser.core.forms import error_text
from rssphaser.filtering import services as filtering_services
from rssphaser.filtering.models import KeywordList
from rssphaser.sources import importing, opml
from rssphaser.sources.adapters import enabled_adapters
from rssphaser.sources.adapters.rss import RSS_KIND
from rssphaser.sources.discovery import check_address
from rssphaser.sources.errors import FetchError
from rssphaser.sources.forms import ListChoiceForm, OpmlUploadForm, SubscriptionSettingsForm
from rssphaser.sources.http import SafeHttpClient
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.services import AdapterDisabledError, rule_set_for, subscribe

DEFAULT_KIND = RSS_KIND
DISCOVER_ACTION = "discover"


def make_http_client() -> SafeHttpClient:
    """The client for checking an address; tests replace this function."""
    return SafeHttpClient()


def _load_subscription(request, slug, pk) -> Subscription:
    """The subscription `pk` of workspace `slug`; 404 for outsiders and other workspaces."""
    workspace = member_workspace_or_404(request.user, slug)
    return get_object_or_404(
        Subscription.objects.select_related("source", "workspace"), pk=pk, workspace=workspace
    )


def _go_to_detail(subscription):
    return redirect("source_detail", slug=subscription.workspace.slug, pk=subscription.pk)


@login_required
def source_list(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    subscriptions = Subscription.objects.filter(workspace=workspace).select_related("source")
    context = {
        "workspace": workspace,
        "subscriptions": subscriptions.order_by("label"),
        "upload_form": OpmlUploadForm(),
    }
    return render(request, "sources/list.html", context)


def _chosen_kind(request, kinds: dict) -> str:
    """The source type named by the request; 404 when it is unknown or switched off."""
    kind = request.POST.get("kind") or request.GET.get("kind") or DEFAULT_KIND
    if kind not in kinds:
        raise Http404
    return kind


def _subscribe(request, workspace, kind, form):
    """Subscribe and go to the new source; on a refused config the form gets the reason."""
    try:
        subscription = subscribe(workspace, kind, form.cleaned_data)
    except ValidationError as error:
        form.add_error(None, error)
        return None
    messages.success(request, _("Source added."))
    return _go_to_detail(subscription)


def _discover_feeds(request, workspace, kind, form):
    """Fetch the typed address once. Returns (response, feeds): a redirect when it is a feed
    already, else the feeds its page announces; the form gets the reason on failure."""
    adapter = enabled_adapters()[kind]
    try:
        address = adapter.canonical_config(form.cleaned_data)["url"]
    except ValidationError as error:
        form.add_error(None, error)
        return None, []
    try:
        check = check_address(address, make_http_client())
    except FetchError as error:
        form.add_error(None, str(error))
        return None, []
    if not check.is_page:
        return _subscribe(request, workspace, kind, form), []
    if not check.feeds:
        form.add_error(None, _("No feeds were found on that page."))
    return None, check.feeds


@login_required
@require_http_methods(["GET", "POST"])
def source_new(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    kinds = enabled_adapters()
    kind = _chosen_kind(request, kinds)
    form = kinds[kind].config_form_class()(request.POST or None)
    can_discover = kinds[kind].supports_discovery
    discovered = []
    if request.method == "POST" and form.is_valid():
        if can_discover and request.POST.get("action") == DISCOVER_ACTION:
            response, discovered = _discover_feeds(request, workspace, kind, form)
        else:
            response = _subscribe(request, workspace, kind, form)
        if response is not None:
            return response
    context = {
        "workspace": workspace,
        "kinds": kinds,
        "kind": kind,
        "form": form,
        "can_discover": can_discover,
        "discovered": discovered,
    }
    return render(request, "sources/new.html", context)


def _detail_context(subscription, **extra) -> dict:
    workspace = subscription.workspace
    attached = subscription.keyword_lists.order_by("name_key")
    attachable = KeywordList.objects.filter(workspace=workspace).exclude(
        pk__in=attached.values("pk")
    )
    return {
        "workspace": workspace,
        "subscription": subscription,
        "source": subscription.source,
        "attached_lists": attached,
        "attachable_lists": attachable.order_by("name_key"),
        **extra,
    }


def _render_detail(request, subscription, **extra):
    context = _detail_context(subscription, **extra)
    context.setdefault("settings_form", SubscriptionSettingsForm(instance=subscription))
    return render(request, "sources/detail.html", context)


@login_required
@require_http_methods(["GET", "POST"])
def source_detail(request, slug, pk):
    subscription = _load_subscription(request, slug, pk)
    if request.method == "GET":
        return _render_detail(request, subscription)
    form = SubscriptionSettingsForm(request.POST, instance=subscription)
    if not form.is_valid():
        return _render_detail(request, subscription, settings_form=form)
    form.save()
    messages.success(request, _("Source saved."))
    return _go_to_detail(subscription)


def _chosen_list(request, lists) -> KeywordList | None:
    """The wordlist picked in the request, if it is one of ``lists``; else flash and None."""
    form = ListChoiceForm(request.POST, lists=lists)
    if form.is_valid():
        return form.cleaned_data["keyword_list"]
    messages.error(request, error_text(form))
    return None


@login_required
@require_POST
def source_attach(request, slug, pk):
    subscription = _load_subscription(request, slug, pk)
    workspace_lists = KeywordList.objects.filter(workspace=subscription.workspace)
    keyword_list = _chosen_list(request, workspace_lists)
    if keyword_list is not None:
        subscription.keyword_lists.add(keyword_list)
        messages.success(request, _("Wordlist attached."))
    return _go_to_detail(subscription)


@login_required
@require_POST
def source_detach(request, slug, pk):
    subscription = _load_subscription(request, slug, pk)
    keyword_list = _chosen_list(request, subscription.keyword_lists.all())
    if keyword_list is not None:
        subscription.keyword_lists.remove(keyword_list)
        messages.success(request, _("Wordlist detached."))
    return _go_to_detail(subscription)


@login_required
@require_GET
def source_test(request, slug, pk):
    subscription = _load_subscription(request, slug, pk)
    sources = Source.objects.filter(pk=subscription.source_id)
    result = filtering_services.preview_recent_items(sources, rule_set_for(subscription))
    if request.htmx:
        return render(request, "sources/_test_result.html", {"result": result})
    return _render_detail(request, subscription, result=result)


@login_required
@require_http_methods(["GET", "POST"])
def source_unsubscribe(request, slug, pk):
    """Confirmation page on GET; on POST removes the subscription and keeps its inbox items."""
    subscription = _load_subscription(request, slug, pk)
    if request.method == "POST":
        subscription.delete()
        messages.success(request, _("Unsubscribed. Articles already in your inbox are kept."))
        return redirect("source_list", slug=slug)
    return render(request, "sources/confirm_unsubscribe.html", _detail_context(subscription))


@login_required
@require_GET
def opml_export(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    subscriptions = Subscription.objects.filter(workspace=workspace, source__kind=RSS_KIND)
    data = opml.export_opml(subscriptions.select_related("source").order_by("label"))
    response = HttpResponse(data, content_type="text/x-opml; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="rssphaser-{workspace.slug}.opml"'
    return response


def _describe_import(result: importing.ImportResult) -> str:
    text = _("%(created)d added, %(existing)d already subscribed, %(invalid)d not valid.") % {
        "created": result.created,
        "existing": result.existing,
        "invalid": result.invalid,
    }
    if result.ignored:
        limit = _("Only the first %(limit)d feeds were read.") % {
            "limit": importing.MAX_IMPORTED_OUTLINES
        }
        return f"{text} {limit}"
    return text


def _import_file(request, workspace, uploaded) -> None:
    """Import the uploaded OPML file and flash what happened."""
    try:
        feeds = opml.parse_opml(uploaded.read())
    except opml.OpmlError:
        messages.error(request, _("This file is not a valid OPML file."))
        return
    try:
        result = importing.import_feeds(workspace, feeds)
    except AdapterDisabledError:
        messages.error(request, _("RSS sources are switched off on this server."))
        return
    messages.success(request, _describe_import(result))


@login_required
@require_POST
def opml_import(request, slug):
    workspace = member_workspace_or_404(request.user, slug)
    form = OpmlUploadForm(request.POST, request.FILES)
    if form.is_valid():
        _import_file(request, workspace, form.cleaned_data["file"])
    else:
        messages.error(request, error_text(form))
    return redirect("source_list", slug=slug)
