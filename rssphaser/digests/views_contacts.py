from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from rssphaser.digests import contacts
from rssphaser.digests.forms import ContactForm
from rssphaser.digests.permissions import contact_or_404
from rssphaser.digests.view_helpers import NAV_SECTION, load_workspace
from rssphaser.library.view_helpers import report_refused


def _render_list(request, workspace, form):
    context = {
        "workspace": workspace,
        "contacts": contacts.contacts_with_status(workspace),
        "form": form,
        "nav_section": NAV_SECTION,
    }
    return render(request, "digests/contacts.html", context)


def _render_form(request, workspace, form, contact=None):
    context = {"workspace": workspace, "form": form, "contact": contact, "nav_section": NAV_SECTION}
    return render(request, "digests/contact_form.html", context)


@login_required
def contact_list(request, slug):
    workspace = load_workspace(request, slug)
    return _render_list(request, workspace, ContactForm(workspace=workspace))


@login_required
@require_http_methods(["GET", "POST"])
def contact_new(request, slug):
    workspace = load_workspace(request, slug)
    if request.method == "GET":
        return redirect("contact_list", slug=slug)
    form = ContactForm(request.POST, workspace=workspace)
    if not form.is_valid():
        return _render_list(request, workspace, form)
    try:
        contacts.create_contact(workspace, **form.cleaned_data)
    except ValidationError as error:  # the workspace has all the contacts it may have
        report_refused(request, error)
    else:
        messages.success(request, _("Contact added."))
    return redirect("contact_list", slug=slug)


@login_required
@require_http_methods(["GET", "POST"])
def contact_edit(request, slug, pk):
    workspace = load_workspace(request, slug)
    contact = contact_or_404(workspace, pk)
    form = ContactForm(request.POST or None, workspace=workspace, instance=contact)
    if request.method == "POST" and form.is_valid():
        contacts.update_contact(contact, **form.cleaned_data)
        messages.success(request, _("Contact updated."))
        return redirect("contact_list", slug=slug)
    return _render_form(request, workspace, form, contact)


@login_required
@require_http_methods(["GET", "POST"])
def contact_delete(request, slug, pk):
    """Confirmation page on GET; deletes on POST."""
    workspace = load_workspace(request, slug)
    contact = contact_or_404(workspace, pk)
    if request.method == "POST":
        contacts.delete_contact(contact, request=request)
        messages.success(request, _("Contact deleted."))
        return redirect("contact_list", slug=slug)
    context = {"workspace": workspace, "contact": contact, "nav_section": NAV_SECTION}
    return render(request, "digests/contact_confirm_delete.html", context)
