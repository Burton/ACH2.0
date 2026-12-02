from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models import Max
from django.urls import reverse

User = settings.AUTH_USER_MODEL


class Project(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, help_text="The question this analysis is trying to answer.")
    keywords = models.CharField(max_length=500, blank=True, help_text="Comma-separated.")
    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name="owned_projects")
    public = models.BooleanField(
        "publicly viewable",
        default=False,
        help_text="Anyone with an account can see this project's matrices without joining.",
    )
    open_membership = models.BooleanField(
        default=True,
        help_text="Anyone can join with one click. Otherwise they must request access and you approve it.",
    )
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("project", args=[self.pk])

    # --- Access control. Every view goes through these. ---

    def role_of(self, user):
        """Return "owner", "member", "viewer", or None."""
        if not user.is_authenticated:
            return None
        if user.pk == self.owner_id:
            return Membership.OWNER
        m = self.memberships.filter(user=user).first()
        return m.role if m else None

    def can_view(self, user):
        return self.public or self.role_of(user) is not None

    def is_member(self, user):
        """Members (including the owner) have a personal matrix and can add evidence."""
        return self.role_of(user) in (Membership.OWNER, Membership.MEMBER)

    def is_owner(self, user):
        return user.is_authenticated and user.pk == self.owner_id

    def first_pass_done(self, user):
        """Whether this user may see scores and other members' ratings.

        Only members rate, so viewers and public visitors are never held back.
        """
        if not self.is_member(user):
            return True
        return self.first_passes.filter(user=user).exists()

    def members(self):
        """Analysts whose ratings count toward the group matrix, owner first."""
        ids = self.memberships.filter(role=Membership.MEMBER).values("user_id")
        return (
            get_user_model()
            .objects.filter(models.Q(pk__in=ids) | models.Q(pk=self.owner_id))
            .annotate(owner_first=models.Case(models.When(pk=self.owner_id, then=0), default=1))
            .order_by("owner_first", "username")
        )

    def viewers(self):
        ids = self.memberships.filter(role=Membership.VIEWER).values("user_id")
        return get_user_model().objects.filter(pk__in=ids).order_by("username")


class Membership(models.Model):
    # The owner is recorded on Project.owner, not here; OWNER is only returned by Project.role_of.
    OWNER = "owner"
    MEMBER = "member"
    VIEWER = "viewer"
    ROLE_CHOICES = [(MEMBER, "Member"), (VIEWER, "View-only")]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=MEMBER)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "user"], name="one_membership_per_user")]

    def __str__(self):
        return f"{self.user} in {self.project} ({self.role})"


class JoinRequest(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="join_requests")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="join_requests")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "user"], name="one_join_request_per_user")]


class Hypothesis(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="hypotheses")
    label = models.CharField(max_length=255, help_text="Short label shown at the top of the matrix column.")
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "pk"]
        verbose_name_plural = "hypotheses"

    def __str__(self):
        return self.label

    def get_absolute_url(self):
        return reverse("hypothesis", args=[self.project_id, self.pk])


class Evidence(models.Model):
    TYPE_CHOICES = [
        ("Assumption", "Assumption"),
        ("Logical deduction", "Logical deduction"),
        ("Absence of evidence", "Absence of evidence"),
        ("OSINT", "OSINT (open source)"),
        ("HUMINT", "HUMINT"),
        ("IMINT", "IMINT"),
        ("SIGINT", "SIGINT"),
        ("MASINT", "MASINT"),
        ("Other", "Other"),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="evidence")
    number = models.PositiveIntegerField(editable=False, help_text="Order added; never changes.")
    name = models.CharField(max_length=255, help_text="Short description shown in the matrix.")
    notes = models.TextField(blank=True, help_text="Fuller description, source reference, links or excerpts.")
    type = models.CharField(max_length=50, choices=TYPE_CHOICES, blank=True)
    serial_number = models.CharField(
        "serial number or URL",
        max_length=500,
        blank=True,
        help_text="Lets you find other projects that use the same source document.",
    )
    date_of_source = models.DateTimeField("date/time of event", null=True, blank=True)
    code = models.CharField(max_length=255, blank=True, help_text="Free-form tag for your own sorting.")
    flag = models.BooleanField(default=False, help_text="A reminder, e.g. that this item is entered twice.")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["number"]
        verbose_name_plural = "evidence"
        constraints = [models.UniqueConstraint(fields=["project", "number"], name="evidence_number_unique")]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("evidence", args=[self.project_id, self.pk])

    def save(self, *args, **kwargs):
        if self.number is None:
            last = Evidence.objects.filter(project_id=self.project_id).aggregate(n=Max("number"))["n"]
            self.number = (last or 0) + 1
        super().save(*args, **kwargs)


class Rating(models.Model):
    VERY_CONSISTENT = "CC"
    CONSISTENT = "C"
    NEUTRAL = "N"
    NOT_APPLICABLE = "NA"
    INCONSISTENT = "I"
    VERY_INCONSISTENT = "II"
    VALUE_CHOICES = [
        (VERY_CONSISTENT, "Very Consistent"),
        (CONSISTENT, "Consistent"),
        (NEUTRAL, "Neutral"),
        (NOT_APPLICABLE, "Not Applicable"),
        (INCONSISTENT, "Inconsistent"),
        (VERY_INCONSISTENT, "Very Inconsistent"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="ratings")
    evidence = models.ForeignKey(Evidence, on_delete=models.CASCADE, related_name="ratings")
    hypothesis = models.ForeignKey(Hypothesis, on_delete=models.CASCADE, related_name="ratings")
    value = models.CharField(max_length=2, choices=VALUE_CHOICES)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "evidence", "hypothesis"], name="one_rating_per_cell"),
        ]


class Credibility(models.Model):
    """One analyst's credibility weight for one item of evidence."""

    HIGH = "2"
    MEDIUM = "1"
    LOW = "0.5"
    WEIGHT_CHOICES = [(HIGH, "High"), (MEDIUM, "Medium"), (LOW, "Low")]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="credibility")
    evidence = models.ForeignKey(Evidence, on_delete=models.CASCADE, related_name="credibility")
    weight = models.CharField(max_length=3, choices=WEIGHT_CHOICES, default=MEDIUM)

    class Meta:
        verbose_name_plural = "credibility"
        constraints = [models.UniqueConstraint(fields=["user", "evidence"], name="one_credibility_per_item")]


class Comment(models.Model):
    """A discussion post on an item of evidence, a hypothesis, or one cell of the matrix."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="comments")
    evidence = models.ForeignKey(Evidence, on_delete=models.CASCADE, null=True, blank=True, related_name="comments")
    hypothesis = models.ForeignKey(
        Hypothesis, on_delete=models.CASCADE, null=True, blank=True, related_name="comments"
    )
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="replies")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="ach_comments")
    body = models.TextField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "pk"]


class FirstPass(models.Model):
    """Marks that an analyst has finished their first, independent pass through a project's evidence.

    Until this exists, the analyst can't see any scores (their own or the group's) or other
    members' ratings, so that each rating reflects the evidence rather than its effect on a
    favored hypothesis or on agreement with colleagues.
    """

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="first_passes")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="first_passes")
    completed = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "first passes"
        constraints = [models.UniqueConstraint(fields=["project", "user"], name="one_first_pass_per_user")]
