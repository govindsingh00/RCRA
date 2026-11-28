import re

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User

from .models import AppSettings, ContactMessage
from .services.errors import RepositoryError
from .services.github_service import parse_repository_url

INPUT = "input"


class AnalysisForm(forms.Form):
    repository_url = forms.CharField(
        label="GitHub Repository URL", max_length=300,
        widget=forms.TextInput(attrs={"class": INPUT, "placeholder": "https://github.com/owner/repository", "autocomplete": "off"}),
    )
    old_requirement = forms.CharField(
        label="Old Requirement", max_length=2000,
        widget=forms.Textarea(attrs={"class": INPUT, "rows": 4, "placeholder": "e.g. Use Razorpay for payment processing."}),
    )
    new_requirement = forms.CharField(
        label="New Requirement", max_length=2000,
        widget=forms.Textarea(attrs={"class": INPUT, "rows": 4, "placeholder": "e.g. Replace Razorpay with Stripe."}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.error_messages["required"] = f"{f.label} is required."

    def clean_repository_url(self):
        url = self.cleaned_data["repository_url"].strip()
        try:
            self.repository_ref = parse_repository_url(url)
        except RepositoryError as exc:
            raise forms.ValidationError(exc.message, code=exc.code)
        return self.repository_ref.canonical_url

    def _clean_requirement(self, name):
        value = re.sub(r"\s+", " ", self.cleaned_data.get(name, "")).strip()
        if not value:
            raise forms.ValidationError(f"{self.fields[name].label} cannot be empty.", code="empty_requirements")
        if len(re.findall(r"[A-Za-z]{2,}", value)) < 2:
            raise forms.ValidationError("Please describe the requirement in at least a few words.", code="empty_requirements")
        return value

    def clean_old_requirement(self):
        return self._clean_requirement("old_requirement")

    def clean_new_requirement(self):
        return self._clean_requirement("new_requirement")

    def clean(self):
        data = super().clean()
        old, new = data.get("old_requirement"), data.get("new_requirement")
        if old and new and re.sub(r"\W+", "", old.lower()) == re.sub(r"\W+", "", new.lower()):
            raise forms.ValidationError("The old and new requirements are identical, so there is no change to analyse.")
        return data


class SettingsForm(forms.ModelForm):
    class Meta:
        model = AppSettings
        fields = ["ollama_enabled", "ollama_url", "ollama_model"]
        labels = {"ollama_enabled": "Enable optional AI assistance (Ollama)", "ollama_url": "Ollama URL", "ollama_model": "Model name"}
        widgets = {
            "ollama_url": forms.URLInput(attrs={"class": INPUT, "placeholder": "http://localhost:11434"}),
            "ollama_model": forms.TextInput(attrs={"class": INPUT, "placeholder": "llama3.2:3b"}),
            "ollama_enabled": forms.CheckboxInput(attrs={"class": "h-5 w-5 accent-indigo-500"}),
        }

    def clean_ollama_url(self):
        url = self.cleaned_data["ollama_url"].strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise forms.ValidationError("Use an http(s) URL, e.g. http://localhost:11434")
        return url

    def clean_ollama_model(self):
        model = self.cleaned_data["ollama_model"].strip()
        if not re.match(r"^[A-Za-z0-9._:/-]{1,100}$", model):
            raise forms.ValidationError("Model names may only contain letters, numbers and . _ : / -")
        return model


class StyledFormMixin:
    def _style(self):
        for f in self.fields.values():
            f.widget.attrs.setdefault("class", INPUT)


class LoginForm(StyledFormMixin, AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()
        self.fields["username"].widget.attrs["placeholder"] = "Your username"
        self.fields["password"].widget.attrs["placeholder"] = "Your password"


class SignupForm(StyledFormMixin, UserCreationForm):
    email = forms.EmailField(label="Email", max_length=254)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()
        self.fields["username"].widget.attrs["placeholder"] = "Choose a username"
        self.fields["email"].widget.attrs["placeholder"] = "you@example.com"

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user


class ContactForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ("name", "email", "subject", "message")
        widgets = {"message": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()
        placeholders = {"name": "Your name", "email": "you@example.com", "subject": "What is it about?",
                        "message": "Write your message…"}
        for k, v in placeholders.items():
            self.fields[k].widget.attrs["placeholder"] = v

    def clean_message(self):
        msg = self.cleaned_data["message"].strip()
        if len(msg) < 10:
            raise forms.ValidationError("Please write at least 10 characters.")
        return msg
