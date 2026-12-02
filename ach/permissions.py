"""Look up a project and enforce who may do what with it.

Views never fetch a Project for its data directly; they call one of these so
that a missing check fails closed. Any signed-in user can see a project's
title and description (so they can ask to join), but its hypotheses, evidence
and ratings need the checks below.
"""

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import Project


def viewable_project(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if not project.can_view(request.user):
        raise PermissionDenied("This project is private. Join it to see its analysis.")
    return project


def member_project(request, pk):
    project = viewable_project(request, pk)
    if not project.is_member(request.user):
        raise PermissionDenied("Join this project to do that.")
    return project


def owned_project(request, pk):
    project = viewable_project(request, pk)
    if not project.is_owner(request.user):
        raise PermissionDenied("Only the project owner can do that.")
    return project
