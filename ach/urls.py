from django.contrib.auth import views as auth_views
from django.urls import include, path

from . import views

project_urls = [
    path("", views.project, name="project"),
    path("edit/", views.project_edit, name="project_edit"),
    path("delete/", views.project_delete, name="project_delete"),
    path("people/", views.project_people, name="project_people"),
    path("join/", views.project_join, name="project_join"),
    path("leave/", views.project_leave, name="project_leave"),
    path("duplicate/", views.project_duplicate, name="project_duplicate"),
    path("matrix/", views.matrix_personal, name="matrix_personal"),
    path("matrix/group/", views.matrix_group, name="matrix_group"),
    path("matrix/compare/", views.matrix_compare, name="matrix_compare"),
    path("matrix/user/<str:username>/", views.matrix_user, name="matrix_user"),
    path("rate/", views.rate, name="rate"),
    path("assess/", views.assess, name="assess"),
    path("assess/finish/", views.assess_finish, name="assess_finish"),
    path("assess/<int:eid>/", views.assess_item, name="assess_item"),
    path("weight/", views.set_weight, name="set_weight"),
    path("hypotheses/new/", views.hypothesis_new, name="hypothesis_new"),
    path("hypotheses/<int:hid>/", views.hypothesis, name="hypothesis"),
    path("hypotheses/<int:hid>/edit/", views.hypothesis_edit, name="hypothesis_edit"),
    path("hypotheses/<int:hid>/delete/", views.hypothesis_delete, name="hypothesis_delete"),
    path("evidence/new/", views.evidence_new, name="evidence_new"),
    path("evidence/<int:eid>/", views.evidence, name="evidence"),
    path("evidence/<int:eid>/edit/", views.evidence_edit, name="evidence_edit"),
    path("evidence/<int:eid>/delete/", views.evidence_delete, name="evidence_delete"),
    path("evidence/<int:eid>/same-source/", views.same_source, name="same_source"),
    path("cell/<int:eid>/<int:hid>/", views.cell, name="cell"),
]

urlpatterns = [
    path("", views.home, name="home"),
    path("projects/new/", views.project_new, name="project_new"),
    path("projects/<int:pk>/", include(project_urls)),
    path("account/", views.account, name="account"),
    path("account/signup/", views.signup, name="signup"),
    path("account/password/", auth_views.PasswordChangeView.as_view(), name="password_change"),
    path("account/password/done/", auth_views.PasswordChangeDoneView.as_view(), name="password_change_done"),
    path("account/", include("django.contrib.auth.urls")),
    path("help/", views.help_index, name="help"),
    path("help/<slug:slug>/", views.help_page, name="help_page"),
]
