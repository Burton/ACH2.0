from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import matrix as matrix_builder
from .forms import (
    CommentForm,
    EvidenceForm,
    HypothesisForm,
    InviteViewerForm,
    MultipleEvidenceForm,
    MultipleHypothesesForm,
    ProfileForm,
    ProjectForm,
    SignupForm,
    TransferOwnershipForm,
    parse_tab_lines,
)
from .models import (
    Comment,
    Credibility,
    Evidence,
    FirstPass,
    Hypothesis,
    JoinRequest,
    Membership,
    Project,
    Rating,
)
from .permissions import member_project, owned_project, viewable_project

User = get_user_model()


# --- Accounts ---------------------------------------------------------------


@login_not_required
def signup(request):
    if not settings.ACH_ALLOW_SIGNUP:
        raise Http404
    if request.user.is_authenticated:
        return redirect("home")
    form = SignupForm(request.POST or None)
    if form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "Welcome! Your account is ready.")
        return redirect("home")
    return render(request, "registration/signup.html", {"form": form})


def account(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("account")
    return render(request, "ach/account.html", {"form": form})


# --- Home and projects ------------------------------------------------------


def home(request):
    user = request.user
    mine = (
        Project.objects.filter(Q(owner=user) | Q(memberships__user=user))
        .distinct()
        .select_related("owner")
    )
    others = Project.objects.exclude(pk__in=mine.values("pk")).select_related("owner")
    return render(
        request,
        "ach/home.html",
        {
            "my_projects": [(p, p.role_of(user)) for p in mine],
            "other_projects": others,
            "requests_to_me": JoinRequest.objects.filter(project__owner=user).select_related("project", "user"),
            "my_requests": JoinRequest.objects.filter(user=user).select_related("project"),
        },
    )


def project_new(request):
    form = ProjectForm(request.POST or None)
    if form.is_valid():
        project = form.save(commit=False)
        project.owner = request.user
        project.save()
        messages.success(request, "Project created. Start by entering your hypotheses.")
        return redirect("hypothesis_new", project.pk)
    return render(request, "ach/project_form.html", {"form": form})


def project(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if project.is_member(request.user):
        return redirect("matrix_personal", pk)
    if project.can_view(request.user):
        return redirect("matrix_group", pk)
    return render(
        request,
        "ach/project_join.html",
        {
            "project": project,
            "requested": project.join_requests.filter(user=request.user).exists(),
        },
    )


def project_edit(request, pk):
    project = owned_project(request, pk)
    form = ProjectForm(request.POST or None, instance=project)
    if form.is_valid():
        form.save()
        messages.success(request, "Project saved.")
        return redirect("project_people", pk)
    return render(request, "ach/project_form.html", {"form": form, "project": project})


def project_delete(request, pk):
    project = owned_project(request, pk)
    if request.method == "POST" and request.POST.get("confirm_title") == project.title:
        project.delete()
        messages.success(request, f"Deleted “{project.title}”.")
        return redirect("home")
    if request.method == "POST":
        messages.error(request, "The title you typed didn't match, so nothing was deleted.")
    return render(request, "ach/project_delete.html", {"project": project})


def project_people(request, pk):
    project = viewable_project(request, pk)
    is_owner = project.is_owner(request.user)
    invite_form = InviteViewerForm()
    transfer_form = TransferOwnershipForm(project=project)

    if request.method == "POST":
        if not is_owner:
            raise PermissionDenied
        action = request.POST.get("action")
        if action == "invite":
            invite_form = InviteViewerForm(request.POST)
            if invite_form.is_valid():
                invitee = invite_form.cleaned_data["username"]
                if project.role_of(invitee):
                    messages.info(request, f"{invitee.username} already has access.")
                else:
                    Membership.objects.create(project=project, user=invitee, role=Membership.VIEWER)
                    messages.success(request, f"{invitee.username} can now view this project.")
                return redirect("project_people", pk)
        elif action == "transfer":
            transfer_form = TransferOwnershipForm(request.POST, project=project)
            if transfer_form.is_valid():
                new_owner = transfer_form.cleaned_data["new_owner"]
                with transaction.atomic():
                    Membership.objects.filter(project=project, user=new_owner).delete()
                    Membership.objects.create(project=project, user=request.user, role=Membership.MEMBER)
                    project.owner = new_owner
                    project.save(update_fields=["owner"])
                messages.success(request, f"{new_owner.username} now owns this project.")
                return redirect("project_people", pk)
        elif action == "remove":
            Membership.objects.filter(project=project, user_id=request.POST.get("user")).delete()
            messages.success(request, "Removed. Their ratings are kept in case they rejoin.")
            return redirect("project_people", pk)
        elif action in ("approve", "deny"):
            join_request = get_object_or_404(JoinRequest, project=project, pk=request.POST.get("request"))
            with transaction.atomic():
                if action == "approve":
                    Membership.objects.update_or_create(
                        project=project, user=join_request.user, defaults={"role": Membership.MEMBER}
                    )
                join_request.delete()
            messages.success(request, f"Request from {join_request.user.username} {action}d.")
            return redirect("project_people", pk)

    return render(
        request,
        "ach/project_people.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "is_owner": is_owner,
            "members": project.members(),
            "viewers": project.viewers(),
            "join_requests": project.join_requests.select_related("user") if is_owner else [],
            "invite_form": invite_form,
            "transfer_form": transfer_form,
        },
    )


@require_POST
def project_join(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if project.is_member(request.user):
        return redirect("project", pk)
    if project.open_membership:
        Membership.objects.update_or_create(project=project, user=request.user, defaults={"role": Membership.MEMBER})
        project.join_requests.filter(user=request.user).delete()
        messages.success(request, "You've joined. Your personal matrix is ready for your ratings.")
    else:
        JoinRequest.objects.get_or_create(project=project, user=request.user)
        messages.success(request, "Request sent. The owner will see it on their home page.")
    return redirect("project", pk)


@require_POST
def project_leave(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if project.is_owner(request.user):
        messages.error(request, "Transfer ownership to another member before leaving.")
        return redirect("project_people", pk)
    Membership.objects.filter(project=project, user=request.user).delete()
    messages.success(request, f"You left “{project.title}”. Your ratings are kept in case you return.")
    return redirect("home")


@require_POST
def project_duplicate(request, pk):
    """Copy the hypotheses, evidence and your own ratings into a new solo project."""
    source = member_project(request, pk)
    with transaction.atomic():
        copy = Project.objects.create(
            title=f"{source.title} (copy)",
            description=source.description,
            keywords=source.keywords,
            owner=request.user,
        )
        h_map = {}
        for h in source.hypotheses.all():
            h_map[h.pk] = Hypothesis.objects.create(
                project=copy, label=h.label, description=h.description, created_by=request.user
            )
        e_map = {}
        for e in source.evidence.all():
            e_map[e.pk] = Evidence.objects.create(
                project=copy,
                name=e.name,
                notes=e.notes,
                type=e.type,
                serial_number=e.serial_number,
                date_of_source=e.date_of_source,
                code=e.code,
                flag=e.flag,
                created_by=request.user,
            )
        Rating.objects.bulk_create(
            Rating(user=request.user, evidence=e_map[r.evidence_id], hypothesis=h_map[r.hypothesis_id], value=r.value)
            for r in Rating.objects.filter(user=request.user, evidence__project=source)
        )
        Credibility.objects.bulk_create(
            Credibility(user=request.user, evidence=e_map[c.evidence_id], weight=c.weight)
            for c in Credibility.objects.filter(user=request.user, evidence__project=source)
        )
        if source.first_passes.filter(user=request.user).exists():
            FirstPass.objects.create(project=copy, user=request.user)
    messages.success(request, "Duplicated. This copy is private to you.")
    return redirect("project", copy.pk)


# --- Matrices ---------------------------------------------------------------


def _locked(request, project):
    """Send a member who hasn't finished their first pass back to their own work."""
    if project.first_pass_done(request.user):
        return None
    messages.info(
        request,
        "Other members' ratings and the scores unlock when you finish your first pass, "
        "so your judgments stay your own.",
    )
    return redirect("matrix_personal", project.pk)


def _progress(project, user):
    """How much of the matrix this analyst has rated."""
    h_count = project.hypotheses.count()
    e_ids = list(project.evidence.values_list("pk", flat=True))
    rated = Rating.objects.filter(user=user, evidence__project=project)
    per_item = {}
    for e_id in rated.values_list("evidence_id", flat=True):
        per_item[e_id] = per_item.get(e_id, 0) + 1
    return {
        "cells_rated": sum(per_item.values()),
        "cells_total": h_count * len(e_ids),
        "items_done": sum(1 for e in e_ids if h_count and per_item.get(e, 0) >= h_count),
        "items_total": len(e_ids),
        "per_item": per_item,
        "hypothesis_count": h_count,
    }


def _render_matrix(request, project, kind, users, extra=None):
    hsort, esort, columns = matrix_builder.parse_options(request.GET)
    editing = kind == matrix_builder.PERSONAL and request.GET.get("edit") == "1"
    first_pass_done = project.first_pass_done(request.user)
    # Hide every sign of the scores while rating, and until the first pass is finished, so analysts
    # judge each item on its own merits instead of watching how a rating moves their favored hypothesis.
    blind = kind == matrix_builder.PERSONAL and (editing or not first_pass_done)
    if blind:
        if hsort not in ("added", "alpha"):
            hsort = "added"
        esort = [(key, desc) for key, desc in esort if key != "diag"] or [("number", False)]
        columns = columns - {"diag"}
    m = matrix_builder.build(project, kind, users, hsort=hsort, esort=esort, columns=columns)
    members = list(project.members())
    context = {
        "project": project,
        "role": project.role_of(request.user),
        "matrix": m,
        "members": members,
        "compare_default_b": next((u for u in members if u != request.user), None),
        "editing": editing,
        "blind": blind,
        "first_pass_done": first_pass_done,
        "progress": _progress(project, request.user) if kind == matrix_builder.PERSONAL else None,
        "rating_choices": Rating.VALUE_CHOICES,
        "weight_choices": Credibility.WEIGHT_CHOICES,
        "hypothesis_sorts": matrix_builder.HYPOTHESIS_SORTS,
        "evidence_sorts": matrix_builder.EVIDENCE_SORTS,
        "optional_columns": matrix_builder.OPTIONAL_COLUMNS,
        "esort1": esort[0] if esort else None,
        "esort2": esort[1] if len(esort) > 1 else None,
    }
    context.update(extra or {})
    return render(request, "ach/matrix.html", context)


def matrix_personal(request, pk):
    project = member_project(request, pk)
    return _render_matrix(request, project, matrix_builder.PERSONAL, [request.user])


def matrix_group(request, pk):
    project = viewable_project(request, pk)
    if response := _locked(request, project):
        return response
    return _render_matrix(request, project, matrix_builder.GROUP, list(project.members()))


def matrix_user(request, pk, username):
    project = viewable_project(request, pk)
    analyst = get_object_or_404(project.members(), username=username)
    if analyst == request.user and project.is_member(request.user):
        return redirect("matrix_personal", pk)
    if response := _locked(request, project):
        return response
    return _render_matrix(request, project, matrix_builder.USER, [analyst], {"analyst": analyst})


def matrix_compare(request, pk):
    project = viewable_project(request, pk)
    if response := _locked(request, project):
        return response
    members = project.members()
    a = get_object_or_404(members, username=request.GET.get("a"))
    b = get_object_or_404(members, username=request.GET.get("b"))
    return _render_matrix(request, project, matrix_builder.COMPARE, [a, b], {"compare_a": a, "compare_b": b})


# --- Rating one item at a time ----------------------------------------------


def assess(request, pk):
    """Start or resume rating: go to the first item with unrated hypotheses."""
    project = member_project(request, pk)
    progress = _progress(project, request.user)
    evidence = list(project.evidence.all())
    if not evidence or not progress["hypothesis_count"]:
        messages.info(request, "There's nothing to rate until the project has hypotheses and evidence.")
        return redirect("matrix_personal", pk)
    for e in evidence:
        if progress["per_item"].get(e.pk, 0) < progress["hypothesis_count"]:
            return redirect("assess_item", pk, e.pk)
    return redirect("assess_finish", pk)


def assess_item(request, pk, eid):
    """Rate one item of evidence against every hypothesis: the "work across the matrix" rule, built in."""
    project = member_project(request, pk)
    evidence = list(project.evidence.all())
    current = get_object_or_404(Evidence, project=project, pk=eid)
    hypotheses = list(project.hypotheses.all())
    index = evidence.index(current)

    if request.method == "POST":
        valid = dict(Rating.VALUE_CHOICES)
        with transaction.atomic():
            for h in hypotheses:
                value = request.POST.get(f"h{h.pk}", "")
                if value in valid:
                    Rating.objects.update_or_create(
                        user=request.user, evidence=current, hypothesis=h, defaults={"value": value}
                    )
                else:
                    Rating.objects.filter(user=request.user, evidence=current, hypothesis=h).delete()
            weight = request.POST.get("weight")
            if weight in dict(Credibility.WEIGHT_CHOICES):
                Credibility.objects.update_or_create(user=request.user, evidence=current, defaults={"weight": weight})
        go = request.POST.get("go", "next")
        if go == "prev" and index > 0:
            return redirect("assess_item", pk, evidence[index - 1].pk)
        if go.isdigit() and Evidence.objects.filter(project=project, pk=go).exists():
            return redirect("assess_item", pk, go)
        if go == "next" and index + 1 < len(evidence):
            return redirect("assess_item", pk, evidence[index + 1].pk)
        return redirect("assess_finish", pk)

    ratings = dict(
        Rating.objects.filter(user=request.user, evidence=current).values_list("hypothesis_id", "value")
    )
    weight = Credibility.objects.filter(user=request.user, evidence=current).values_list("weight", flat=True).first()
    progress = _progress(project, request.user)
    return render(
        request,
        "ach/assess_item.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "evidence": current,
            "position": index + 1,
            "hypotheses": [(h, ratings.get(h.pk, "")) for h in hypotheses],
            "weight": weight or Credibility.MEDIUM,
            "weight_choices": Credibility.WEIGHT_CHOICES,
            "rating_choices": Rating.VALUE_CHOICES,
            "items": [(e, progress["per_item"].get(e.pk, 0) >= len(hypotheses)) for e in evidence],
            "progress": progress,
            "is_last": index + 1 == len(evidence),
            "first_pass_done": project.first_pass_done(request.user),
        },
    )


def assess_finish(request, pk):
    """Review what's unrated, then mark the first pass complete to reveal the scores."""
    project = member_project(request, pk)
    if request.method == "POST":
        FirstPass.objects.get_or_create(project=project, user=request.user)
        messages.success(
            request,
            "First pass complete. Your scores, the group matrix and other members' ratings are now visible. "
            "You can still change any rating.",
        )
        return redirect("matrix_personal", pk)
    progress = _progress(project, request.user)
    h_count = progress["hypothesis_count"]
    return render(
        request,
        "ach/assess_finish.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "progress": progress,
            "incomplete": [e for e in project.evidence.all() if progress["per_item"].get(e.pk, 0) < h_count],
            "first_pass_done": project.first_pass_done(request.user),
        },
    )


@require_POST
def rate(request, pk):
    """Save one cell of the analyst's own matrix. Called by htmx; returns the updated cell."""
    project = member_project(request, pk)
    evidence = get_object_or_404(Evidence, project=project, pk=request.POST.get("evidence"))
    hypothesis = get_object_or_404(Hypothesis, project=project, pk=request.POST.get("hypothesis"))
    value = request.POST.get("value", "")
    if value in dict(Rating.VALUE_CHOICES):
        Rating.objects.update_or_create(
            user=request.user, evidence=evidence, hypothesis=hypothesis, defaults={"value": value}
        )
    elif value == "":
        Rating.objects.filter(user=request.user, evidence=evidence, hypothesis=hypothesis).delete()
    else:
        return render(request, "ach/_error.html", {"message": "Unknown rating."}, status=400)
    return render(
        request,
        "ach/_rating_select.html",
        {
            "project": project,
            "evidence": evidence,
            "hypothesis": hypothesis,
            "value": value,
            "rating_choices": Rating.VALUE_CHOICES,
            "saved": True,
        },
    )


@require_POST
def set_weight(request, pk):
    project = member_project(request, pk)
    evidence = get_object_or_404(Evidence, project=project, pk=request.POST.get("evidence"))
    weight = request.POST.get("weight")
    if weight not in dict(Credibility.WEIGHT_CHOICES):
        return render(request, "ach/_error.html", {"message": "Unknown weight."}, status=400)
    Credibility.objects.update_or_create(user=request.user, evidence=evidence, defaults={"weight": weight})
    return render(
        request,
        "ach/_weight_select.html",
        {
            "project": project,
            "evidence": evidence,
            "weight": weight,
            "weight_choices": Credibility.WEIGHT_CHOICES,
            "saved": True,
        },
    )


# --- Hypotheses -------------------------------------------------------------


def hypothesis_new(request, pk):
    project = owned_project(request, pk)
    single = HypothesisForm(request.POST if request.POST.get("mode") == "single" else None)
    multiple = MultipleHypothesesForm(request.POST if request.POST.get("mode") == "multiple" else None)
    if single.is_valid():
        h = single.save(commit=False)
        h.project, h.created_by = project, request.user
        h.save()
        messages.success(request, f"Added “{h.label}”. Add another, or move on to evidence.")
        return redirect("hypothesis_new", pk)
    if multiple.is_valid():
        added = [
            Hypothesis(project=project, label=label, description=desc, created_by=request.user)
            for label, desc in parse_tab_lines(multiple.cleaned_data["lines"])
            if label
        ]
        Hypothesis.objects.bulk_create(added)
        messages.success(request, f"Added {len(added)} hypotheses.")
        return redirect("hypothesis_new", pk)
    return render(
        request,
        "ach/hypothesis_new.html",
        {"project": project, "role": project.role_of(request.user), "single": single, "multiple": multiple},
    )


def hypothesis(request, pk, hid):
    project = viewable_project(request, pk)
    h = get_object_or_404(Hypothesis, project=project, pk=hid)
    response = _handle_comment(request, project, hypothesis=h)
    if response:
        return response
    return render(
        request,
        "ach/hypothesis.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "hypothesis": h,
            "comments": _comment_tree(project.comments.filter(hypothesis=h, evidence=None)),
            "comment_form": CommentForm(),
        },
    )


def hypothesis_edit(request, pk, hid):
    project = owned_project(request, pk)
    h = get_object_or_404(Hypothesis, project=project, pk=hid)
    form = HypothesisForm(request.POST or None, instance=h)
    if form.is_valid():
        form.save()
        messages.success(request, "Hypothesis saved.")
        return redirect(h)
    return render(request, "ach/item_form.html", {"project": project, "form": form, "item": h, "kind": "hypothesis"})


def hypothesis_delete(request, pk, hid):
    project = owned_project(request, pk)
    h = get_object_or_404(Hypothesis, project=project, pk=hid)
    if request.method == "POST":
        h.delete()
        messages.success(request, f"Deleted hypothesis “{h.label}” and every rating against it.")
        return redirect("project", pk)
    return render(request, "ach/item_delete.html", {"project": project, "item": h, "kind": "hypothesis"})


# --- Evidence ---------------------------------------------------------------


def evidence_new(request, pk):
    project = member_project(request, pk)
    single = EvidenceForm(request.POST if request.POST.get("mode") == "single" else None)
    multiple = MultipleEvidenceForm(request.POST if request.POST.get("mode") == "multiple" else None)
    if single.is_valid():
        e = single.save(commit=False)
        e.project, e.created_by = project, request.user
        e.save()
        messages.success(request, f"Added “{e.name}”.")
        return redirect("evidence_new", pk)
    if multiple.is_valid():
        count = 0
        with transaction.atomic():
            for name, notes in parse_tab_lines(multiple.cleaned_data["lines"]):
                if name:
                    Evidence.objects.create(project=project, name=name, notes=notes, created_by=request.user)
                    count += 1
        messages.success(request, f"Added {count} items of evidence.")
        return redirect("evidence_new", pk)
    return render(
        request,
        "ach/evidence_new.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "single": single,
            "multiple": multiple,
            "show_multiple": request.POST.get("mode") == "multiple" or request.GET.get("mode") == "multiple",
        },
    )


def evidence(request, pk, eid):
    project = viewable_project(request, pk)
    e = get_object_or_404(Evidence, project=project, pk=eid)
    response = _handle_comment(request, project, evidence=e)
    if response:
        return response
    return render(
        request,
        "ach/evidence.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "evidence": e,
            "comments": _comment_tree(project.comments.filter(evidence=e, hypothesis=None)),
            "comment_form": CommentForm(),
            "same_source_count": _same_source(request.user, e).count() if e.serial_number else 0,
        },
    )


def evidence_edit(request, pk, eid):
    project = member_project(request, pk)
    e = get_object_or_404(Evidence, project=project, pk=eid)
    form = EvidenceForm(request.POST or None, instance=e)
    if form.is_valid():
        form.save()
        messages.success(request, "Evidence saved.")
        return redirect(e)
    return render(request, "ach/item_form.html", {"project": project, "form": form, "item": e, "kind": "evidence"})


def evidence_delete(request, pk, eid):
    project = owned_project(request, pk)
    e = get_object_or_404(Evidence, project=project, pk=eid)
    if request.method == "POST":
        e.delete()
        messages.success(request, f"Deleted evidence “{e.name}” and every rating of it.")
        return redirect("project", pk)
    return render(request, "ach/item_delete.html", {"project": project, "item": e, "kind": "evidence"})


def _same_source(user, evidence):
    """Other evidence, in projects this user may see, citing the same serial number or URL."""
    visible = Project.objects.filter(Q(public=True) | Q(owner=user) | Q(memberships__user=user))
    return (
        Evidence.objects.filter(serial_number=evidence.serial_number, project__in=visible)
        .exclude(pk=evidence.pk)
        .select_related("project")
        .distinct()
    )


def same_source(request, pk, eid):
    project = viewable_project(request, pk)
    e = get_object_or_404(Evidence, project=project, pk=eid)
    if not e.serial_number:
        raise Http404
    return render(
        request,
        "ach/same_source.html",
        {"project": project, "evidence": e, "matches": _same_source(request.user, e)},
    )


# --- Cells ------------------------------------------------------------------


def cell(request, pk, eid, hid):
    """One evidence/hypothesis pair: every analyst's rating and a discussion thread."""
    project = viewable_project(request, pk)
    if response := _locked(request, project):
        return response
    e = get_object_or_404(Evidence, project=project, pk=eid)
    h = get_object_or_404(Hypothesis, project=project, pk=hid)
    response = _handle_comment(request, project, evidence=e, hypothesis=h)
    if response:
        return response
    members = list(project.members())
    ratings = dict(Rating.objects.filter(evidence=e, hypothesis=h, user__in=members).values_list("user_id", "value"))
    labels = dict(Rating.VALUE_CHOICES)
    return render(
        request,
        "ach/cell.html",
        {
            "project": project,
            "role": project.role_of(request.user),
            "evidence": e,
            "hypothesis": h,
            "member_ratings": [(m, ratings.get(m.pk, ""), labels.get(ratings.get(m.pk), "Not rated")) for m in members],
            "comments": _comment_tree(project.comments.filter(evidence=e, hypothesis=h)),
            "comment_form": CommentForm(),
        },
    )


# --- Comments ---------------------------------------------------------------


def _handle_comment(request, project, evidence=None, hypothesis=None):
    """Save a posted comment and redirect back, or return None for a GET."""
    if request.method != "POST":
        return None
    if project.role_of(request.user) is None:
        raise PermissionDenied("Join this project to take part in the discussion.")
    form = CommentForm(request.POST)
    if form.is_valid():
        comment = form.save(commit=False)
        comment.project, comment.user = project, request.user
        comment.evidence, comment.hypothesis = evidence, hypothesis
        parent_id = form.cleaned_data.get("parent")
        if parent_id:
            comment.parent = get_object_or_404(
                Comment, pk=parent_id, project=project, evidence=evidence, hypothesis=hypothesis
            )
        comment.save()
    return redirect(request.path + "#discussion")


def _comment_tree(queryset):
    """Return top-level comments, each with a .children list, from a flat queryset."""
    comments = list(queryset.select_related("user"))
    by_id = {c.pk: c for c in comments}
    roots = []
    for c in comments:
        c.children = []
    for c in comments:
        if c.parent_id and c.parent_id in by_id:
            by_id[c.parent_id].children.append(c)
        else:
            roots.append(c)
    return roots


# --- Help -------------------------------------------------------------------

HELP_PAGES = [
    ("methodology", "The ACH method", [
        ("what-is-ach", "What is ACH?"),
        ("nine-steps", "ACH: a 9-step process"),
        ("collaboration", "ACH as a collaborative process"),
        ("hypotheses", "Choosing hypotheses"),
        ("evidence", "Choosing evidence"),
        ("consistency", "Rating consistency and credibility"),
    ]),
    ("software", "Using this software", [
        ("collaboration-tools", "Collaboration tools"),
        ("entering-hypotheses", "Entering and editing hypotheses"),
        ("entering-evidence", "Entering and editing evidence"),
        ("matrices", "Working with matrices"),
        ("projects", "Project management"),
    ]),
]
HELP_TITLES = {slug: title for _, _, pages in HELP_PAGES for slug, title in pages}


@login_not_required
def help_index(request):
    return render(request, "help/index.html", {"sections": HELP_PAGES})


@login_not_required
def help_page(request, slug):
    if slug not in HELP_TITLES:
        raise Http404
    flat = [s for _, _, pages in HELP_PAGES for s, _ in pages]
    i = flat.index(slug)
    return render(
        request,
        f"help/{slug}.html",
        {
            "title": HELP_TITLES[slug],
            "prev": (flat[i - 1], HELP_TITLES[flat[i - 1]]) if i > 0 else None,
            "next": (flat[i + 1], HELP_TITLES[flat[i + 1]]) if i + 1 < len(flat) else None,
        },
    )
