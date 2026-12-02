from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import matrix, scoring
from .models import Comment, Credibility, Evidence, FirstPass, Hypothesis, JoinRequest, Membership, Project, Rating

User = get_user_model()


class ScoringTests(TestCase):
    def test_inconsistency_score_counts_only_inconsistent_ratings(self):
        ratings = {(1, 10, 100): "II", (1, 11, 100): "I", (1, 12, 100): "CC", (1, 10, 101): "C"}
        scores = scoring.hypothesis_scores(ratings, {}, [1], [10, 11, 12], [100, 101])
        self.assertEqual(scores, {100: 3, 101: 0})

    def test_credibility_weight_scales_score(self):
        ratings = {(1, 10, 100): "II", (1, 11, 100): "I"}
        weights = {(1, 10): 2.0, (1, 11): 0.5}
        scores = scoring.hypothesis_scores(ratings, weights, [1], [10, 11], [100])
        self.assertEqual(scores[100], 4.5)

    def test_group_score_sums_analysts(self):
        ratings = {(1, 10, 100): "I", (2, 10, 100): "II"}
        self.assertEqual(scoring.hypothesis_scores(ratings, {}, [1, 2], [10], [100])[100], 3)

    def test_evidence_inconsistent_with_everything_is_not_diagnostic(self):
        ratings = {(1, 10, 100): "II", (1, 10, 101): "II", (1, 10, 102): "II"}
        self.assertEqual(scoring.diagnosticity(ratings, {}, [1], 10, [100, 101, 102]), 0)

    def test_evidence_that_separates_hypotheses_is_diagnostic(self):
        ratings = {(1, 10, 100): "II", (1, 10, 101): "C", (1, 11, 100): "I", (1, 11, 101): "C"}
        self.assertEqual(scoring.diagnosticity(ratings, {}, [1], 10, [100, 101]), 2)
        self.assertEqual(scoring.diagnosticity(ratings, {}, [1], 11, [100, 101]), 1)

    def test_group_cell_levels(self):
        self.assertIsNone(scoring.group_cell(["", ""]).level)
        unanimous = scoring.group_cell(["I", "II"])  # positions -1.5, -2: stdev 0.25
        self.assertEqual((unanimous.level, unanimous.consensus_value), (scoring.CONSENSUS, "I"))
        self.assertEqual(scoring.group_cell(["N", "NA"]).consensus_value, "N")
        self.assertEqual(scoring.group_cell(["C", "N"]).level, scoring.MILD)  # stdev 0.75
        self.assertEqual(scoring.group_cell(["CC", "I"]).level, scoring.EXTREME)  # stdev 1.75
        self.assertEqual(scoring.group_cell(["C", "I"]).level, scoring.LARGE)  # stdev 1.5
        self.assertEqual(scoring.group_cell(["CC"]).level, scoring.CONSENSUS)


class ProjectFixture(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="pw-owner-123")
        self.member = User.objects.create_user("member", password="pw-member-123")
        self.outsider = User.objects.create_user("outsider", password="pw-outsider-123")
        self.project = Project.objects.create(title="Who did it?", owner=self.owner, open_membership=False)
        Membership.objects.create(project=self.project, user=self.member)
        self.h1 = Hypothesis.objects.create(project=self.project, label="The butler")
        self.h2 = Hypothesis.objects.create(project=self.project, label="The gardener")
        self.e1 = Evidence.objects.create(project=self.project, name="Butler has an alibi", serial_number="DOC-1")
        self.e2 = Evidence.objects.create(project=self.project, name="Muddy boots")
        # Most tests exercise analysts who have finished rating; FirstPassTests covers the locked state.
        for user in (self.owner, self.member):
            FirstPass.objects.create(project=self.project, user=user)

    def url(self, name, *args):
        return reverse(name, args=[self.project.pk, *args])


class AccessTests(ProjectFixture):
    def test_anonymous_users_are_sent_to_login(self):
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")
        self.assertEqual(self.client.get(reverse("help")).status_code, 200)

    def test_outsider_cannot_see_private_project_data(self):
        self.client.force_login(self.outsider)
        self.assertContains(self.client.get(self.url("project")), "Request to join")
        self.assertEqual(self.client.get(self.url("matrix_group")).status_code, 403)
        self.assertEqual(self.client.get(self.url("evidence", self.e1.pk)).status_code, 403)
        response = self.client.post(self.url("rate"), {"evidence": self.e1.pk, "hypothesis": self.h1.pk, "value": "I"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Rating.objects.exists())

    def test_public_project_is_viewable_but_not_rateable(self):
        self.project.public = True
        self.project.save()
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url("matrix_group")).status_code, 200)
        self.assertEqual(self.client.get(self.url("matrix_personal")).status_code, 403)

    def test_only_owner_manages_hypotheses(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url("hypothesis_new")).status_code, 403)
        self.assertEqual(self.client.post(self.url("hypothesis_delete", self.h1.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url("evidence_delete", self.e1.pk)).status_code, 403)
        self.client.force_login(self.owner)
        self.client.post(self.url("hypothesis_new"), {"mode": "single", "label": "The cook", "description": ""})
        self.assertTrue(self.project.hypotheses.filter(label="The cook").exists())

    def test_cannot_touch_another_projects_evidence(self):
        other = Project.objects.create(title="Other", owner=self.member)
        foreign = Evidence.objects.create(project=other, name="Elsewhere")
        self.client.force_login(self.member)
        response = self.client.post(self.url("rate"), {"evidence": foreign.pk, "hypothesis": self.h1.pk, "value": "I"})
        self.assertEqual(response.status_code, 404)

    def test_html_is_escaped(self):
        self.e2.name = "<script>alert(1)</script>"
        self.e2.save()
        self.client.force_login(self.member)
        response = self.client.get(self.url("matrix_personal"))
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;")


class RatingTests(ProjectFixture):
    def test_rating_saves_and_returns_cell(self):
        self.client.force_login(self.member)
        response = self.client.post(self.url("rate"), {"evidence": self.e1.pk, "hypothesis": self.h1.pk, "value": "II"})
        self.assertContains(response, 'class="rating r-II saved"')
        self.assertEqual(Rating.objects.get(user=self.member).value, "II")
        self.client.post(self.url("rate"), {"evidence": self.e1.pk, "hypothesis": self.h1.pk, "value": ""})
        self.assertFalse(Rating.objects.exists())

    def test_bad_rating_rejected(self):
        self.client.force_login(self.member)
        response = self.client.post(self.url("rate"), {"evidence": self.e1.pk, "hypothesis": self.h1.pk, "value": "X"})
        self.assertEqual(response.status_code, 400)

    def test_weight(self):
        self.client.force_login(self.member)
        self.client.post(self.url("set_weight"), {"evidence": self.e1.pk, "weight": "2"})
        self.assertEqual(Credibility.objects.get(user=self.member).weight, "2")

    def test_csrf_is_enforced(self):
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.member)
        response = client.post(self.url("rate"), {"evidence": self.e1.pk, "hypothesis": self.h1.pk, "value": "I"})
        self.assertEqual(response.status_code, 403)

    def test_matrices_render_scores_and_disagreement(self):
        Rating.objects.create(user=self.owner, evidence=self.e1, hypothesis=self.h1, value="II")
        Rating.objects.create(user=self.member, evidence=self.e1, hypothesis=self.h1, value="CC")
        Rating.objects.create(user=self.member, evidence=self.e2, hypothesis=self.h2, value="I")
        self.client.force_login(self.member)
        personal = self.client.get(self.url("matrix_personal"))
        self.assertEqual(personal.context["matrix"].scores, {self.h1.pk: 0, self.h2.pk: 1})
        group = self.client.get(self.url("matrix_group"))
        self.assertContains(group, "Extreme dispute")
        self.assertEqual(group.context["matrix"].scores, {self.h1.pk: 2, self.h2.pk: 1})
        compare = self.client.get(self.url("matrix_compare") + "?a=owner&b=member")
        self.assertEqual(compare.status_code, 200)
        self.assertEqual(self.client.get(self.url("matrix_user", "owner")).status_code, 200)
        self.assertEqual(self.client.get(self.url("cell", self.e1.pk, self.h1.pk)).status_code, 200)

    def test_sorting_options(self):
        Rating.objects.create(user=self.member, evidence=self.e2, hypothesis=self.h1, value="II")
        Rating.objects.create(user=self.member, evidence=self.e2, hypothesis=self.h2, value="C")
        self.client.force_login(self.member)
        response = self.client.get(self.url("matrix_personal") + "?hsort=least_likely&esort1=diag&cols=diag&cols=code")
        m = response.context["matrix"]
        self.assertEqual(m.rows[0].evidence, self.e2)
        self.assertEqual(m.hypotheses[0], self.h1)
        self.assertEqual(m.columns, {"diag", "code"})
        # Junk parameters fall back to defaults rather than erroring.
        self.assertEqual(self.client.get(self.url("matrix_personal") + "?hsort=x&esort1=y&cols=z").status_code, 200)

    def test_scores_are_hidden_while_rating(self):
        Rating.objects.create(user=self.member, evidence=self.e1, hypothesis=self.h2, value="II")
        self.client.force_login(self.member)
        done = self.client.get(self.url("matrix_personal"))
        self.assertContains(done, 'class="score"')
        rating = self.client.get(
            self.url("matrix_personal") + "?edit=1&hsort=least_likely&esort1=diag&cols=diag&cols=number"
        )
        self.assertNotContains(rating, 'class="score"')
        self.assertNotContains(rating, "Diag.")
        self.assertNotContains(rating, "Most likely first")
        m = rating.context["matrix"]
        self.assertEqual(m.hypotheses, [self.h1, self.h2])  # order added, not by score
        self.assertEqual(m.evidence_sort, [("number", False)])
        self.assertNotIn("diag", m.columns)

    def test_parse_options_defaults(self):
        from django.http import QueryDict

        hsort, esort, cols = matrix.parse_options(QueryDict(""))
        self.assertEqual((hsort, esort, cols), ("added", [("number", False)], matrix.DEFAULT_COLUMNS))


class MembershipTests(ProjectFixture):
    def test_join_by_request_and_approval(self):
        self.client.force_login(self.outsider)
        self.client.post(self.url("project_join"))
        self.assertFalse(self.project.is_member(self.outsider))
        request = JoinRequest.objects.get()
        self.client.force_login(self.owner)
        self.client.post(self.url("project_people"), {"action": "approve", "request": request.pk})
        self.assertTrue(self.project.is_member(self.outsider))
        self.assertFalse(JoinRequest.objects.exists())

    def test_open_membership_joins_immediately(self):
        self.project.open_membership = True
        self.project.save()
        self.client.force_login(self.outsider)
        self.client.post(self.url("project_join"))
        self.assertTrue(self.project.is_member(self.outsider))

    def test_viewer_can_view_but_not_rate(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("project_people"), {"action": "invite", "username": "outsider"})
        self.assertEqual(self.project.role_of(self.outsider), "viewer")
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url("matrix_group")).status_code, 200)
        self.assertEqual(self.client.get(self.url("matrix_personal")).status_code, 403)
        self.assertNotIn(self.outsider, self.project.members())

    def test_leaving_keeps_ratings_but_drops_from_group(self):
        Rating.objects.create(user=self.member, evidence=self.e1, hypothesis=self.h1, value="I")
        self.client.force_login(self.member)
        self.client.post(self.url("project_leave"))
        self.assertFalse(self.project.is_member(self.member))
        self.assertTrue(Rating.objects.filter(user=self.member).exists())
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url("matrix_group")).context["matrix"].scores[self.h1.pk], 0)

    def test_owner_cannot_leave(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("project_leave"))
        self.assertTrue(self.project.is_member(self.owner))

    def test_transfer_ownership(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("project_people"), {"action": "transfer", "new_owner": self.member.pk})
        self.project.refresh_from_db()
        self.assertEqual(self.project.owner, self.member)
        self.assertEqual(self.project.role_of(self.owner), "member")
        self.assertEqual(self.project.role_of(self.member), "owner")
        self.assertEqual(Membership.objects.filter(project=self.project, user=self.member).count(), 0)

    def test_delete_requires_typed_title(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("project_delete"), {"confirm_title": "wrong"})
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        self.client.post(self.url("project_delete"), {"confirm_title": "Who did it?"})
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())


class ContentTests(ProjectFixture):
    def test_evidence_numbers_are_sequential(self):
        self.assertEqual([self.e1.number, self.e2.number], [1, 2])

    def test_paste_multiple_evidence(self):
        self.client.force_login(self.member)
        self.client.post(self.url("evidence_new"), {"mode": "multiple", "lines": "One\tfirst notes\n\nTwo\n"})
        added = list(self.project.evidence.filter(number__gt=2).values_list("name", "notes", "number"))
        self.assertEqual(added, [("One", "first notes", 3), ("Two", "", 4)])

    def test_paste_multiple_hypotheses(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("hypothesis_new"), {"mode": "multiple", "lines": "The cook\tWith a knife\nThe maid"})
        self.assertEqual(self.project.hypotheses.count(), 4)

    def test_threaded_comments(self):
        self.client.force_login(self.member)
        self.client.post(self.url("evidence", self.e1.pk), {"body": "Is the alibi verified?"})
        parent = Comment.objects.get()
        self.client.post(self.url("evidence", self.e1.pk), {"body": "Yes, by two people.", "parent": parent.pk})
        response = self.client.get(self.url("evidence", self.e1.pk))
        self.assertEqual(response.context["comments"][0].children[0].body, "Yes, by two people.")

    def test_outsider_cannot_comment_on_public_project(self):
        self.project.public = True
        self.project.save()
        self.client.force_login(self.outsider)
        response = self.client.post(self.url("evidence", self.e1.pk), {"body": "hi"})
        self.assertEqual(response.status_code, 403)

    def test_same_source_only_lists_visible_projects(self):
        visible = Project.objects.create(title="Visible", owner=self.outsider, public=True)
        hidden = Project.objects.create(title="Hidden", owner=self.outsider)
        Evidence.objects.create(project=visible, name="Seen", serial_number="DOC-1")
        Evidence.objects.create(project=hidden, name="Unseen", serial_number="DOC-1")
        self.client.force_login(self.member)
        response = self.client.get(self.url("same_source", self.e1.pk))
        self.assertContains(response, "Seen")
        self.assertNotContains(response, "Unseen")

    def test_duplicate_copies_own_ratings_only(self):
        Rating.objects.create(user=self.member, evidence=self.e1, hypothesis=self.h1, value="I")
        Rating.objects.create(user=self.owner, evidence=self.e1, hypothesis=self.h2, value="C")
        Credibility.objects.create(user=self.member, evidence=self.e1, weight="0.5")
        self.client.force_login(self.member)
        self.client.post(self.url("project_duplicate"))
        copy = Project.objects.get(title="Who did it? (copy)")
        self.assertEqual(copy.owner, self.member)
        self.assertEqual(copy.hypotheses.count(), 2)
        self.assertEqual(copy.evidence.count(), 2)
        self.assertEqual(list(Rating.objects.filter(evidence__project=copy).values_list("value", flat=True)), ["I"])
        self.assertEqual(Credibility.objects.get(evidence__project=copy).weight, "0.5")


class PageSmokeTests(ProjectFixture):
    def test_every_page_renders(self):
        self.client.force_login(self.owner)
        for name, args in [
            ("home", []),
            ("project_new", []),
            ("account", []),
            ("password_change", []),
        ]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        for name, args in [
            ("matrix_personal", []),
            ("project_edit", []),
            ("project_people", []),
            ("project_delete", []),
            ("hypothesis_new", []),
            ("evidence_new", []),
            ("hypothesis", [self.h1.pk]),
            ("hypothesis_edit", [self.h1.pk]),
            ("hypothesis_delete", [self.h1.pk]),
            ("evidence", [self.e1.pk]),
            ("evidence_edit", [self.e1.pk]),
            ("evidence_delete", [self.e1.pk]),
        ]:
            self.assertEqual(self.client.get(self.url(name, *args)).status_code, 200, name)
        self.assertEqual(self.client.get(self.url("matrix_personal") + "?edit=1&cols=weight").status_code, 200)

    def test_help_pages_render(self):
        from .views import HELP_TITLES

        for slug in HELP_TITLES:
            self.assertEqual(self.client.get(reverse("help_page", args=[slug])).status_code, 200, slug)

    def test_signup(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "newbie",
                "email": "n@example.org",
                "password1": "a-long-passphrase-42",
                "password2": "a-long-passphrase-42",
            },
        )
        self.assertRedirects(response, reverse("home"))
        self.assertTrue(User.objects.get(username="newbie").password.startswith(("pbkdf2_", "argon2", "scrypt")))


class FirstPassTests(ProjectFixture):
    def setUp(self):
        super().setUp()
        FirstPass.objects.filter(user=self.member).delete()
        Rating.objects.create(user=self.owner, evidence=self.e1, hypothesis=self.h1, value="II")

    def test_shared_views_locked_until_first_pass(self):
        self.client.force_login(self.member)
        personal = self.url("matrix_personal")
        for url in [
            self.url("matrix_group"),
            self.url("matrix_user", "owner"),
            self.url("matrix_compare") + "?a=owner&b=member",
            self.url("cell", self.e1.pk, self.h1.pk),
        ]:
            self.assertRedirects(self.client.get(url), personal, msg_prefix=url)

    def test_own_scores_hidden_until_first_pass(self):
        Rating.objects.create(user=self.member, evidence=self.e1, hypothesis=self.h1, value="I")
        self.client.force_login(self.member)
        response = self.client.get(self.url("matrix_personal") + "?hsort=most_likely")
        self.assertNotContains(response, 'class="score"')
        self.assertContains(response, "Your first pass")
        self.assertEqual(response.context["matrix"].hypothesis_sort, "added")

    def test_viewers_are_not_locked(self):
        Membership.objects.create(project=self.project, user=self.outsider, role=Membership.VIEWER)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url("matrix_group")).status_code, 200)

    def test_rate_one_item_at_a_time(self):
        self.client.force_login(self.member)
        self.assertRedirects(self.client.get(self.url("assess")), self.url("assess_item", self.e1.pk))
        page = self.client.get(self.url("assess_item", self.e1.pk))
        self.assertContains(page, "The butler")
        self.assertNotContains(page, 'class="score"')
        response = self.client.post(
            self.url("assess_item", self.e1.pk),
            {f"h{self.h1.pk}": "II", f"h{self.h2.pk}": "C", "weight": "2", "go": "next"},
        )
        self.assertRedirects(response, self.url("assess_item", self.e2.pk))
        self.assertEqual(
            dict(Rating.objects.filter(user=self.member).values_list("hypothesis_id", "value")),
            {self.h1.pk: "II", self.h2.pk: "C"},
        )
        self.assertEqual(Credibility.objects.get(user=self.member).weight, "2")
        # Resuming goes to the first item that still has gaps.
        self.assertRedirects(self.client.get(self.url("assess")), self.url("assess_item", self.e2.pk))
        # Clearing a rating removes it; finishing the last item goes to review.
        response = self.client.post(
            self.url("assess_item", self.e2.pk), {f"h{self.h1.pk}": "", f"h{self.h2.pk}": "I", "go": "next"}
        )
        self.assertRedirects(response, self.url("assess_finish"))
        review = self.client.get(self.url("assess_finish"))
        self.assertEqual([e.pk for e in review.context["incomplete"]], [self.e2.pk])

    def test_jump_and_previous(self):
        self.client.force_login(self.member)
        response = self.client.post(self.url("assess_item", self.e2.pk), {"go": "prev"})
        self.assertRedirects(response, self.url("assess_item", self.e1.pk))
        response = self.client.post(self.url("assess_item", self.e1.pk), {"go": str(self.e2.pk)})
        self.assertRedirects(response, self.url("assess_item", self.e2.pk))
        # A jump to evidence in another project is ignored.
        other = Evidence.objects.create(project=Project.objects.create(title="X", owner=self.outsider), name="x")
        response = self.client.post(self.url("assess_item", self.e1.pk), {"go": str(other.pk)})
        self.assertRedirects(response, self.url("assess_finish"))

    def test_finishing_unlocks(self):
        self.client.force_login(self.member)
        self.client.post(self.url("assess_finish"))
        self.assertTrue(self.project.first_pass_done(self.member))
        self.assertEqual(self.client.get(self.url("matrix_group")).status_code, 200)
        self.assertContains(self.client.get(self.url("matrix_personal")), 'class="score"')

    def test_non_members_cannot_rate(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url("assess_item", self.e1.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url("assess_finish")).status_code, 403)
