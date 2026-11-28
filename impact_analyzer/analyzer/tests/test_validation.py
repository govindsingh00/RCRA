"""Scenarios 2, 4, 5, 6, 22: URL and input validation."""
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from analyzer.forms import AnalysisForm, SettingsForm
from analyzer.models import Analysis
from analyzer.services.errors import RepositoryError
from analyzer.services.github_service import parse_repository_url


class UrlValidationTests(SimpleTestCase):
    def test_accepts_common_github_url_forms(self):
        cases = {
            "https://github.com/pallets/flask": ("pallets", "flask", ""),
            "github.com/pallets/flask": ("pallets", "flask", ""),
            "https://www.github.com/pallets/flask.git": ("pallets", "flask", ""),
            "https://github.com/pallets/flask/tree/main": ("pallets", "flask", "main"),
            "git@github.com:pallets/flask.git": ("pallets", "flask", ""),
            "https://github.com/pallets/flask/": ("pallets", "flask", ""),
        }
        for url, (owner, name, branch) in cases.items():
            with self.subTest(url=url):
                ref = parse_repository_url(url)
                self.assertEqual((ref.owner, ref.name, ref.branch), (owner, name, branch))
                self.assertEqual(ref.canonical_url, f"https://github.com/{owner}/{name}")

    def test_rejects_invalid_urls(self):
        bad = [
            "", "not a url", "https://gitlab.com/a/b", "http://evil.com/github.com/a/b", "file:///etc/passwd",
            "C:\\Users\\me\\repo", "/home/user/repo", "../repo", "https://github.com/onlyowner",
            "https://user:pass@github.com/a/b", "https://github.com:8443/a/b", "https://github.com/a/b/../../c",
            "https://github.com/-bad/repo", "ftp://github.com/a/b", "demo://../../etc",
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(RepositoryError) as ctx:
                    parse_repository_url(url)
                self.assertEqual(ctx.exception.code, "invalid_url")


class AnalysisFormTests(SimpleTestCase):
    def form(self, **kw):
        data = {"repository_url": "https://github.com/pallets/flask", "old_requirement": "Use Razorpay for payments.",
                "new_requirement": "Replace Razorpay with Stripe."}
        data.update(kw)
        return AnalysisForm(data)

    def test_valid(self):
        f = self.form()
        self.assertTrue(f.is_valid(), f.errors)

    def test_invalid_url(self):
        f = self.form(repository_url="https://example.com/a/b")
        self.assertFalse(f.is_valid())
        self.assertIn("repository_url", f.errors)

    def test_empty_old_requirement(self):
        f = self.form(old_requirement="   ")
        self.assertFalse(f.is_valid())
        self.assertIn("old_requirement", f.errors)

    def test_empty_new_requirement(self):
        f = self.form(new_requirement="")
        self.assertFalse(f.is_valid())
        self.assertIn("new_requirement", f.errors)

    def test_identical_requirements(self):
        f = self.form(old_requirement="Use Stripe for payments.", new_requirement="use stripe for payments")
        self.assertFalse(f.is_valid())
        self.assertIn("identical", " ".join(f.non_field_errors()))

    def test_meaningless_and_oversized_input(self):
        self.assertFalse(self.form(new_requirement="!!! ???").is_valid())
        self.assertFalse(self.form(new_requirement="word " * 500).is_valid())


class SettingsFormTests(TestCase):
    def test_rejects_bad_values(self):
        f = SettingsForm({"ollama_enabled": True, "ollama_url": "javascript:alert(1)", "ollama_model": "bad model; rm"})
        self.assertFalse(f.is_valid())
        self.assertIn("ollama_url", f.errors)
        self.assertIn("ollama_model", f.errors)


class HomeViewValidationTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User

        self.user = User.objects.create_user("dev", "dev@example.com", "S3cure-pass-123")
        self.client.force_login(self.user)

    def test_invalid_post_shows_errors_and_creates_nothing(self):
        resp = self.client.post(reverse("analyzer:new_analysis"), {"repository_url": "/etc/passwd", "old_requirement": "",
                                                           "new_requirement": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Old Requirement is required.")
        self.assertContains(resp, "github.com")
        self.assertEqual(Analysis.objects.count(), 0)

    def test_csrf_enforced(self):
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        resp = client.post(reverse("analyzer:new_analysis"), {"repository_url": "https://github.com/a/b"})
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, "Request blocked", status_code=403)
