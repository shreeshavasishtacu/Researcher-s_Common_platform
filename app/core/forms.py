import re

from django import forms
from django.db import connection

from .models import User

ROLE_CHOICES = [("student", "Student"), ("faculty", "Faculty"),
                ("researcher", "Researcher")]


def department_choices():
    with connection.cursor() as cur:
        cur.execute("SELECT id, name FROM departments ORDER BY name")
        return [(str(i), n) for i, n in cur.fetchall()]


class RegisterForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    full_name = forms.CharField(max_length=120)
    password = forms.CharField(widget=forms.PasswordInput, min_length=8)
    password2 = forms.CharField(widget=forms.PasswordInput,
                                label="Confirm password")
    role = forms.ChoiceField(choices=ROLE_CHOICES)
    department = forms.ChoiceField(choices=[])
    interests_text = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}), required=False,
        label="Research interests")
    interest_tags = forms.CharField(
        required=False, label="Interest tags",
        help_text="Comma separated, for example: 6g, beamforming")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].choices = department_choices()

    def clean_username(self):
        u = self.cleaned_data["username"].strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]+", u):
            raise forms.ValidationError(
                "Use lowercase letters, numbers, dots, dashes and underscores only.")
        if User.objects.filter(username=u).exists():
            raise forms.ValidationError("This username is taken.")
        return u

    def clean_email(self):
        e = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=e).exists():
            raise forms.ValidationError("This email is already registered.")
        return e

    def clean(self):
        data = super().clean()
        if data.get("password") and data["password"] != data.get("password2"):
            self.add_error("password2", "Passwords do not match.")
        return data

class ProfileForm(forms.Form):
    full_name = forms.CharField(max_length=120)
    department = forms.ChoiceField(choices=[])
    interests_text = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}), required=False,
        label="Research interests")
    interest_tags = forms.CharField(
        required=False, label="Interest tags",
        help_text="Comma separated, for example: 6g, beamforming")
    links = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}), required=False,
        label="Publication or personal page links",
        help_text="One link per line, starting with http:// or https://")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].choices = department_choices()

    def clean_links(self):
        out = []
        for line in self.cleaned_data["links"].splitlines():
            line = line.strip()
            if not line:
                continue
            if not re.match(r"https?://\S+$", line):
                raise forms.ValidationError(f"Not a valid link: {line}")
            out.append(line)
        return out[:5]

class PostForm(forms.Form):
    title = forms.CharField(max_length=200)
    body = forms.CharField(widget=forms.Textarea(attrs={"rows": 6}),
                           max_length=5000)
    tags = forms.CharField(required=False,
                           help_text="Comma separated, up to 10")
    paper = forms.ChoiceField(required=False, choices=[],
                              label="Attach a paper from the library")

    def __init__(self, *args, paper_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["paper"].choices = [("", "None")] + (paper_choices or [])