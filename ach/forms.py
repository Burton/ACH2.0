from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm

from .models import Comment, Evidence, Hypothesis, Project


class SignupForm(UserCreationForm):
    email = forms.EmailField(required=True, help_text="Used only for password resets.")

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ["username", "first_name", "last_name", "email"]


class ProfileForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ["first_name", "last_name", "email"]


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["title", "description", "keywords", "public", "open_membership"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}


class TransferOwnershipForm(forms.Form):
    new_owner = forms.ModelChoiceField(queryset=get_user_model().objects.none(), label="New owner")

    def __init__(self, *args, project, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_owner"].queryset = project.members().exclude(pk=project.owner_id)


class InviteViewerForm(forms.Form):
    username = forms.CharField(max_length=150, help_text="The person needs an account first.")

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        try:
            return get_user_model().objects.get(username__iexact=username)
        except get_user_model().DoesNotExist:
            raise forms.ValidationError("No account with that username.")


class HypothesisForm(forms.ModelForm):
    class Meta:
        model = Hypothesis
        fields = ["label", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}


class MultipleHypothesesForm(forms.Form):
    lines = forms.CharField(
        label="Hypotheses",
        widget=forms.Textarea(attrs={"rows": 8}),
        help_text="One per line. Separate the label from an optional description with a tab.",
    )


class EvidenceForm(forms.ModelForm):
    class Meta:
        model = Evidence
        fields = ["name", "notes", "type", "serial_number", "date_of_source", "code", "flag"]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 5}),
            "date_of_source": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }


class MultipleEvidenceForm(forms.Form):
    lines = forms.CharField(
        label="Evidence",
        widget=forms.Textarea(attrs={"rows": 10}),
        help_text=(
            "One item per line. Paste two columns from a spreadsheet: the name, then a tab, then the notes. "
            "Type, date and other details can be added later by editing each item."
        ),
    )


class CommentForm(forms.ModelForm):
    parent = forms.IntegerField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Comment
        fields = ["body"]
        labels = {"body": ""}
        widgets = {"body": forms.Textarea(attrs={"rows": 3, "placeholder": "Add to the discussion…"})}


def parse_tab_lines(text):
    """Split pasted spreadsheet rows into (first column, rest) pairs, skipping blank lines."""
    for line in text.splitlines():
        if not line.strip():
            continue
        first, _, rest = line.partition("\t")
        yield first.strip()[:255], rest.strip()
