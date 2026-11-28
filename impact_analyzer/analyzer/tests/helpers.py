import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from analyzer.models import AppSettings
from analyzer.services.code_extractor import extract_code_info
from analyzer.services.dependency_analyzer import analyze_dependencies
from analyzer.services.repository_scanner import scan_repository

DEMO = "demo://college-payment-demo"


def analyzer_settings(**overrides):
    return override_settings(ANALYZER={**settings.ANALYZER, "RUN_IN_BACKGROUND": False, **overrides})


def make_repo(files):
    """Create a temporary repository from {relative_path: content}; returns its Path."""
    root = Path(tempfile.mkdtemp(prefix="rcia_test_"))
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


def analyse_tree(root):
    scan = scan_repository(root)
    infos = {sf.path: info for sf in scan.readable_files if (info := extract_code_info(sf))}
    return scan, infos, analyze_dependencies(scan, infos)


class RepoTestCase(TestCase):
    """Creates temporary repositories and disables Ollama so tests never depend on it."""

    def setUp(self):
        self._roots = []
        AppSettings.objects.all().delete()
        AppSettings.objects.create(ollama_enabled=False, ollama_url="http://127.0.0.1:9", ollama_model="none")
        self.user = User.objects.create_user("dev", "dev@example.com", "S3cure-pass-123")
        self.client.force_login(self.user)

    def tearDown(self):
        for r in self._roots:
            shutil.rmtree(r, ignore_errors=True)

    def repo(self, files):
        root = make_repo(files)
        self._roots.append(root)
        return root
