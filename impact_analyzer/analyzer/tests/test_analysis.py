"""Scenarios 1, 3, 13-17, 20, 21, 23: end-to-end analysis, scoring, risk, cleanup, history, limits."""
import io
import os
import tempfile
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from analyzer.models import Analysis
from analyzer.services import github_service
from analyzer.services.errors import RepositoryError
from analyzer.services.impact_analyzer import FileImpact, analyze_impact, classify_score
from analyzer.services.repository_scanner import scan_repository
from analyzer.services.requirement_analyzer import analyze_requirements
from analyzer.services.risk_analyzer import assess_risk

from .helpers import DEMO, RepoTestCase, analyse_tree, analyzer_settings

PAYMENT_REPO = {
    "requirements.txt": "flask==3.0\nrazorpay==1.4\n",
    "app/__init__.py": "",
    "app/payment.py": "import razorpay\nclient = razorpay.Client()\ndef create_order():\n    return client.order.create({})\n",
    "app/orders.py": "from .payment import create_order\ndef checkout():\n    return create_order()\n",
    "app/webhook.py": "def razorpay_webhook(request):\n    return 'ok'\n",
    "app/utils.py": "def slugify(x):\n    return x\n",
}


def run_impact(root, old, new):
    scan, infos, graph = analyse_tree(root)
    req = analyze_requirements(old, new, [r.name for r in graph.dependencies.values()])
    impact = analyze_impact(scan, infos, graph, req)
    return scan, graph, req, impact


class ScoringTests(SimpleTestCase):
    def test_classification_bands(self):
        for score, level in [(100, "Very High"), (80, "Very High"), (79, "High"), (60, "High"), (59, "Medium"),
                             (40, "Medium"), (39, "Low"), (20, "Low"), (19, "Minimal"), (0, "Minimal")]:
            self.assertEqual(classify_score(score), level)

    def test_duplicate_evidence_counted_once_and_capped(self):
        fi = FileImpact(path="a.py", language="Python")
        self.assertTrue(fi.add("keyword", "first"))
        self.assertFalse(fi.add("keyword", "second"))
        self.assertEqual(fi.score, 15)
        for s in ("dependency", "filename", "imports_affected", "api"):
            fi.add(s, s)
        self.assertEqual(fi.score, 100)


class ImpactAndRiskTests(RepoTestCase):
    def test_direct_and_indirect_detection(self):
        root = self.repo(PAYMENT_REPO)
        scan, graph, req, impact = run_impact(root, "Use Razorpay for payment processing.", "Replace Razorpay with Stripe.")
        files = {f.path: f for f in impact.files}
        self.assertIn("dependency", files["app/payment.py"].evidence)
        self.assertEqual(files["app/payment.py"].match_type, "direct")
        self.assertIn("imports_affected", files["app/orders.py"].evidence)
        self.assertIn("requirements.txt", files)
        self.assertNotIn("app/utils.py", files)
        self.assertEqual(files["app/payment.py"], impact.files[0])
        self.assertTrue(all(0 <= f.score <= 100 for f in impact.files))
        self.assertTrue(0 < impact.overall_score <= 100)
        self.assertIn("razorpay", [r.name for r in impact.target_dependencies])
        self.assertEqual({t["name"] for t in req.removed}, {"Razorpay"})
        self.assertEqual({t["name"] for t in req.added}, {"Stripe"})

        risk = assess_risk(impact, req, scan, graph)
        self.assertTrue(0 <= risk.risk_score <= 100)
        self.assertEqual(risk.risk_level, classify_score(risk.risk_score))
        self.assertTrue(risk.flags["external_service"])
        self.assertTrue(risk.flags["webhook"])
        self.assertFalse(risk.flags["has_tests"])
        self.assertTrue(risk.testing_requirements)
        self.assertEqual(sum(f["points"] for f in risk.factors) <= 110, True)

    def test_no_relevant_matches(self):
        root = self.repo(PAYMENT_REPO)
        scan, graph, req, impact = run_impact(root, "Use Kafka for event streaming.", "Replace Kafka with RabbitMQ.")
        self.assertEqual(impact.files, [])
        self.assertEqual(impact.overall_score, 0)
        risk = assess_risk(impact, req, scan, graph)
        self.assertEqual(risk.risk_level, "Minimal")
        self.assertIn("No files", risk.summary)

    def test_unknown_technology_uses_keywords(self):
        root = self.repo({"billing/invoice_generator.py": "def generate_invoice():\n    pass\n"})
        _, _, req, impact = run_impact(root, "Invoices are generated monthly.", "Invoices must be generated weekly.")
        self.assertTrue(any("technology" in n.lower() for n in req.notes))
        self.assertIn("billing/invoice_generator.py", [f.path for f in impact.files])


@analyzer_settings()
class PipelineTests(RepoTestCase):
    def create(self, url=DEMO, old="Use Razorpay for payment processing.", new="Replace Razorpay with Stripe."):
        return self.client.post(reverse("analyzer:new_analysis"), {"repository_url": url, "old_requirement": old, "new_requirement": new})

    def test_full_demo_analysis_persists_results(self):
        resp = self.create()
        analysis = Analysis.objects.get()
        self.assertRedirects(resp, reverse("analyzer:progress", args=[analysis.pk]), target_status_code=302)
        self.assertEqual(analysis.status, "completed", analysis.error_message)
        paths = set(analysis.files.values_list("file_path", flat=True))
        self.assertTrue({"app/payment.py", "app/orders.py", "app/webhook.py", "frontend/src/components/checkout.jsx",
                         "requirements.txt"} <= paths)
        self.assertTrue(analysis.dependencies.filter(name="razorpay", relevance="direct").exists())
        self.assertTrue(analysis.relationships.filter(source="app/orders.py", target="app/payment.py").exists())
        self.assertTrue(analysis.recommendations.filter(source_type="rule").exists())
        self.assertFalse(analysis.recommendations.filter(source_type="ai").exists())
        self.assertIn(analysis.risk.risk_level, ["High", "Very High"])
        self.assertEqual(analysis.analysis_metadata["ai"]["status"], "disabled")

        page = self.client.get(reverse("analyzer:result", args=[analysis.pk]))
        self.assertContains(page, "app/payment.py")
        self.assertContains(page, "Rule-Based")
        self.assertContains(page, 'id="graph-data"')
        self.assertContains(self.client.get(reverse("analyzer:repository", args=[analysis.pk])), "requirements.txt")
        status = self.client.get(reverse("analyzer:status", args=[analysis.pk])).json()
        self.assertEqual(status["percent"], 100)

    def test_history_persistence_compare_and_delete(self):
        self.create()
        self.create(old="Use SQLAlchemy with SQLite.", new="Replace SQLite with PostgreSQL.")
        a, b = Analysis.objects.order_by("pk")
        history = self.client.get(reverse("analyzer:history"))
        self.assertContains(history, "Replace SQLite with PostgreSQL.")
        self.assertContains(self.client.get(reverse("analyzer:history"), {"q": "PostgreSQL"}), "PostgreSQL")
        cmp_page = self.client.get(reverse("analyzer:compare"), {"ids": [a.pk, b.pk]})
        self.assertContains(cmp_page, "Compare analyses")
        self.assertEqual(self.client.get(reverse("analyzer:delete", args=[a.pk])).status_code, 405)
        self.client.post(reverse("analyzer:delete", args=[a.pk]))
        self.assertFalse(Analysis.objects.filter(pk=a.pk).exists())
        self.assertEqual(self.client.get(reverse("analyzer:result", args=[a.pk])).status_code, 404)

    def test_inaccessible_repository_shows_friendly_error(self):
        err = urllib.error.HTTPError("https://api.github.com/repos/x/y", 404, "Not Found", {}, None)
        with mock.patch.object(github_service, "_http_get", side_effect=err):
            self.create(url="https://github.com/someone/does-not-exist-xyz")
        analysis = Analysis.objects.get()
        self.assertEqual(analysis.status, "failed")
        self.assertEqual(analysis.error_code, "inaccessible")
        page = self.client.get(reverse("analyzer:result", args=[analysis.pk]))
        self.assertContains(page, "Repository not accessible")
        self.assertNotContains(page, "Traceback")

    def test_temporary_directory_cleaned_after_success_and_failure(self):
        tmp = tempfile.mkdtemp(prefix="rcia_parent_")
        with analyzer_settings(TEMP_DIR=tmp):
            self.create()
            with mock.patch("analyzer.services.pipeline.scan_repository", side_effect=RuntimeError("boom")):
                self.create(old="Use Flask.", new="Migrate the backend from Flask to Django.")
        self.assertEqual(os.listdir(tmp), [])
        failed = Analysis.objects.order_by("pk").last()
        self.assertEqual(failed.status, "failed")
        self.assertNotIn("boom", failed.error_message)
        os.rmdir(tmp)

    def test_working_directory_removed_on_exception(self):
        with self.assertRaises(ValueError):
            with github_service.working_directory() as wd:
                (wd / "f.txt").write_text("x")
                path = wd
                raise ValueError
        self.assertFalse(path.exists())


class LimitTests(RepoTestCase):
    def test_oversized_repository_rejected_from_metadata(self):
        ref = github_service.parse_repository_url("https://github.com/big/repo")
        with mock.patch.object(github_service, "fetch_repository_metadata", return_value={"size": 10 * 1024 * 1024, "private": False}):
            with self.assertRaises(RepositoryError) as ctx:
                github_service.check_repository(ref)
        self.assertEqual(ctx.exception.code, "too_large")

    def _zip(self, entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in entries.items():
                z.writestr(name, data)
        buf.seek(0)
        return buf

    def test_archive_path_traversal_rejected(self):
        target = Path(self.repo({})) / "out"
        for bad in ("repo-main/../../evil.txt", "/abs/evil.txt", "C:/evil.txt"):
            with self.subTest(bad=bad), self.assertRaises(RepositoryError):
                github_service.safe_extract_zip(self._zip({bad: "x"}), target)

    def test_archive_extracts_safely_and_skips_oversized(self):
        target = Path(self.repo({})) / "out"
        with analyzer_settings(MAX_FILE_SIZE_KB=1):
            github_service.safe_extract_zip(self._zip({"repo-main/a.py": "print(1)\n", "repo-main/big.txt": "x" * 4096}), target)
        self.assertTrue((target / "a.py").exists())
        self.assertFalse((target / "big.txt").exists())

    def test_archive_file_count_and_bomb_limits(self):
        target = Path(self.repo({})) / "out"
        with analyzer_settings(MAX_FILE_COUNT=2), self.assertRaises(RepositoryError) as ctx:
            github_service.safe_extract_zip(self._zip({f"r/{i}.txt": "x" for i in range(10)}), target)
        self.assertEqual(ctx.exception.code, "too_large")
        with self.assertRaises(RepositoryError):
            github_service.safe_extract_zip(self._zip({"r/bomb.txt": "0" * 400_000}), Path(self.repo({})) / "o2")

    def test_scanner_skips_binary_sensitive_large_and_ignored(self):
        root = self.repo({
            "app.py": "import os\n", ".env": "SECRET=1\n", "id_rsa": "-----BEGIN PRIVATE KEY-----",
            "logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00", "node_modules/lib/index.js": "x", "big.py": "#" * 5000,
        })
        with analyzer_settings(MAX_FILE_SIZE_KB=2):
            scan = scan_repository(root)
        by = scan.by_path()
        self.assertIsNotNone(by["app.py"].content)
        self.assertIsNone(by[".env"].content)
        self.assertIsNone(by["id_rsa"].content)
        self.assertIsNone(by["logo.png"].content)
        self.assertIsNone(by["big.py"].content)
        self.assertNotIn("node_modules/lib/index.js", by)
        self.assertIn("node_modules", scan.ignored_directories)

    def test_too_many_files_rejected(self):
        root = self.repo({f"f{i}.py": "" for i in range(6)})
        with analyzer_settings(MAX_FILE_COUNT=3), self.assertRaises(RepositoryError) as ctx:
            scan_repository(root)
        self.assertEqual(ctx.exception.code, "too_large")
