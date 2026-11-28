"""Scenarios 18-19: Ollama unavailable / unusable responses, plus redaction."""
import json
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from analyzer.models import AppSettings
from analyzer.services import ai_analyzer
from analyzer.services.ai_analyzer import AIUnavailable, check_status, parse_ai_response, run_ai_assessment
from analyzer.services.security import redact_secrets

from .helpers import RepoTestCase, analyse_tree
from .test_analysis import PAYMENT_REPO, run_impact
from analyzer.services.risk_analyzer import assess_risk

CLOSED = {"enabled": True, "url": "http://127.0.0.1:9", "model": "llama3.2:3b", "timeout": 2}


class OllamaUnavailableTests(SimpleTestCase):
    def test_status_when_not_running(self):
        status = check_status("http://127.0.0.1:9", "llama3.2:3b", timeout=2)
        self.assertFalse(status["available"])
        self.assertIn("not reachable", status["message"])

    def test_rejects_non_http_url(self):
        self.assertFalse(check_status("file:///etc/passwd", "x")["available"])


class AIResponseTests(SimpleTestCase):
    def test_invalid_json_raises(self):
        for text in ("", "I think it's fine", "[1, 2]", '{"unrelated": 1}'):
            with self.subTest(text=text), self.assertRaises(AIUnavailable):
                parse_ai_response(text, [])

    def test_valid_response_is_normalised_and_labelled(self):
        text = "Sure! " + json.dumps({
            "risk_explanation": "Payment flow changes.", "suggested_changes": [{"change": "Swap SDK", "priority": "urgent"}, "Update tests"],
            "additional_components": [{"name": "app/payment.py", "reason": "dup"}, {"name": "billing/refunds.py", "reason": "refunds"}],
            "potential_failures": "Webhook failures",
        })
        r = parse_ai_response(text, ["app/payment.py"])
        self.assertEqual(r["suggested_changes"][0], {"change": "Swap SDK", "priority": "medium"})
        self.assertEqual([c["name"] for c in r["additional_components"]], ["billing/refunds.py"])
        self.assertEqual(r["additional_components"][0]["label"], "AI Suggested")
        self.assertEqual(r["potential_failures"], ["Webhook failures"])


class RedactionTests(SimpleTestCase):
    def test_redacts_common_secrets(self):
        text = ('STRIPE_KEY = "sk_live_51HxxxxxxxxxxxxxxxxxxxxxxxxxXYZ"\npassword="hunter2secret"\n'
                "aws = AKIAIOSFODNN7EXAMPLE\ntoken: ghp_abcdefghijklmnopqrstuvwxyz0123456789\nkey = os.environ['KEY']\n")
        out = redact_secrets(text)
        for secret in ("sk_live_51H", "hunter2secret", "AKIAIOSFODNN7EXAMPLE", "ghp_abcdefghijkl"):
            self.assertNotIn(secret, out)
        self.assertIn("os.environ['KEY']", out)


class AIFallbackTests(RepoTestCase):
    def _inputs(self):
        root = self.repo(PAYMENT_REPO)
        scan, graph, req, impact = run_impact(root, "Use Razorpay.", "Replace Razorpay with Stripe.")
        return req, scan, scan.summary(), impact, assess_risk(impact, req, scan, graph)

    def test_unavailable_falls_back_to_rules(self):
        result = run_ai_assessment(CLOSED, *self._inputs())
        self.assertFalse(result["used"])
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("Rule-based", result["message"])

    def test_model_missing(self):
        with mock.patch.object(ai_analyzer, "check_status", return_value={"available": True, "model_available": False, "models": [], "message": "missing"}):
            self.assertEqual(run_ai_assessment(CLOSED, *self._inputs())["status"], "model_missing")

    def test_bad_ai_response_falls_back(self):
        ok = {"available": True, "model_available": True, "models": ["llama3.2:3b"], "message": "ok"}
        with mock.patch.object(ai_analyzer, "check_status", return_value=ok), \
                mock.patch.object(ai_analyzer, "_request", return_value={"response": "not json at all"}):
            result = run_ai_assessment(CLOSED, *self._inputs())
        self.assertEqual(result["status"], "invalid_response")

    def test_timeout_falls_back(self):
        ok = {"available": True, "model_available": True, "models": ["llama3.2:3b"], "message": "ok"}
        with mock.patch.object(ai_analyzer, "check_status", return_value=ok), \
                mock.patch.object(ai_analyzer, "_request", side_effect=TimeoutError):
            self.assertEqual(run_ai_assessment(CLOSED, *self._inputs())["status"], "unavailable")

    def test_successful_ai_is_limited_and_redacted(self):
        ok = {"available": True, "model_available": True, "models": ["llama3.2:3b"], "message": "ok"}
        captured = {}

        def fake_request(url, payload=None, timeout=10):
            captured["prompt"] = payload["prompt"]
            return {"response": json.dumps({"overall_impact": "High", "suggested_changes": [{"change": "Use Stripe SDK", "priority": "high"}]})}

        req, scan, summary, impact, risk = self._inputs()
        with mock.patch.object(ai_analyzer, "check_status", return_value=ok), mock.patch.object(ai_analyzer, "_request", side_effect=fake_request):
            result = run_ai_assessment(CLOSED, req, scan, summary, impact, risk)
        self.assertTrue(result["used"])
        self.assertLess(len(captured["prompt"]), 20000)
        self.assertNotIn("slugify", captured["prompt"])  # unrelated files are never sent

    def test_ai_status_endpoint_and_settings_page(self):
        resp = self.client.get(reverse("analyzer:ai_status")).json()
        self.assertFalse(resp["available"])
        AppSettings.objects.update(ollama_enabled=True)
        self.assertFalse(self.client.get(reverse("analyzer:ai_status")).json()["available"])
        page = self.client.post(reverse("analyzer:settings"), {"ollama_enabled": "on", "ollama_url": "http://127.0.0.1:9",
                                                              "ollama_model": "llama3.2:1b", "test_connection": "1"}, follow=True)
        self.assertContains(page, "not reachable")
        self.assertEqual(AppSettings.load().ollama_model, "llama3.2:1b")
