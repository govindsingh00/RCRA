"""Walk a working copy and collect structured, read-only information about its files."""
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from .errors import RepositoryError

IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env", "dist", "build", "coverage", ".next",
    ".nuxt", ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".tox", "vendor", "bower_components",
    "target", "out", ".gradle", "staticfiles", "site-packages", ".svn", ".hg",
}

LANGUAGE_BY_EXTENSION = {
    ".py": "Python",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript",
    ".vue": "Vue",
    ".java": "Java",
    ".php": "PHP",
    ".html": "HTML", ".htm": "HTML",
    ".css": "CSS", ".scss": "SCSS",
    ".json": "JSON",
    ".yml": "YAML", ".yaml": "YAML",
    ".toml": "TOML",
    ".ini": "INI", ".cfg": "INI",
    ".md": "Markdown",
    ".xml": "XML",
    ".txt": "Text",
    ".sql": "SQL",
}

SOURCE_LANGUAGES = {"Python", "JavaScript", "TypeScript", "Vue", "Java", "PHP", "HTML", "CSS", "SCSS"}
FRONTEND_LANGUAGES = {"JavaScript", "TypeScript", "Vue", "HTML", "CSS", "SCSS"}
CONFIG_LANGUAGES = {"JSON", "YAML", "TOML", "INI", "XML"}

DEPENDENCY_FILE_NAMES = {
    "requirements.txt", "pyproject.toml", "pipfile", "package.json", "package-lock.json",
    "pom.xml", "composer.json", "setup.py",
}
CONFIG_FILE_NAMES = {
    "settings.py", "config.py", ".env.example", "dockerfile", "docker-compose.yml", "docker-compose.yaml",
    "webpack.config.js", "vite.config.js", "vite.config.ts", "tsconfig.json", "babel.config.js",
    "tailwind.config.js", "postcss.config.js", "next.config.js", "application.properties", "manage.py",
    "setup.cfg", "tox.ini", ".babelrc", ".eslintrc", ".eslintrc.json",
}
SENSITIVE_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"^\.env(\..+)?$", r"\.pem$", r"\.key$", r"^id_(rsa|dsa|ecdsa|ed25519)", r"\.p12$", r"\.pfx$",
        r"^credentials(\..+)?$", r"^secrets?(\..+)?$", r"\.keystore$", r"^\.npmrc$", r"^\.pypirc$",
    )
]
TEST_DIR_NAMES = {"test", "tests", "__tests__", "spec", "specs", "testing"}
TEST_FILE_RE = re.compile(
    r"(^test_.*\.py$|.*_test\.py$|.*\.(test|spec)\.(js|jsx|ts|tsx|mjs)$|.*Tests?\.java$|.*Test\.php$|^tests?\.py$)"
)


def language_for(path):
    name = Path(path).name.lower()
    if name == "pipfile":
        return "TOML"
    if name == "dockerfile":
        return "Docker"
    return LANGUAGE_BY_EXTENSION.get(Path(path).suffix.lower(), "Other")


@dataclass
class ScannedFile:
    path: str  # repository-relative POSIX path
    extension: str
    language: str
    size: int
    is_source: bool = False
    is_test: bool = False
    is_config: bool = False
    is_dependency_file: bool = False
    is_sensitive: bool = False
    is_frontend: bool = False
    skipped_reason: str = ""
    content: str = None

    @property
    def name(self):
        return self.path.rsplit("/", 1)[-1]

    @property
    def directory(self):
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""


@dataclass
class ScanResult:
    root: Path
    files: list = field(default_factory=list)
    ignored_directories: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)

    def by_path(self):
        return {f.path: f for f in self.files}

    @property
    def readable_files(self):
        return [f for f in self.files if f.content is not None]

    @property
    def source_files(self):
        return [f for f in self.files if f.is_source]

    def language_breakdown(self):
        sizes = Counter()
        counts = Counter()
        for f in self.files:
            if f.is_source:
                sizes[f.language] += f.size
                counts[f.language] += 1
        total = sum(sizes.values()) or 1
        return [
            {"language": lang, "files": counts[lang], "bytes": size, "percent": round(size * 100 / total, 1)}
            for lang, size in sizes.most_common()
        ]

    def directory_tree(self, max_depth=4, max_entries=40):
        tree = {}
        for f in self.files:
            node = tree
            parts = f.path.split("/")
            for depth, part in enumerate(parts[:-1]):
                if depth >= max_depth:
                    break
                node = node.setdefault(part + "/", {})
            if len(parts) - 1 <= max_depth:
                node.setdefault(parts[-1], None)

        def trim(node):
            items = sorted(node.items(), key=lambda kv: (kv[1] is None, kv[0].lower()))
            out = []
            for name, child in items[:max_entries]:
                out.append({"name": name, "children": trim(child) if isinstance(child, dict) else None})
            if len(items) > max_entries:
                out.append({"name": f"… {len(items) - max_entries} more", "children": None})
            return out

        return trim(tree)

    def summary(self):
        ext = Counter(f.extension or "(none)" for f in self.files)
        return {
            "total_files": len(self.files),
            "source_files": len(self.source_files),
            "test_files": [f.path for f in self.files if f.is_test][:200],
            "test_file_count": sum(1 for f in self.files if f.is_test),
            "config_files": [f.path for f in self.files if f.is_config][:200],
            "dependency_files": [f.path for f in self.files if f.is_dependency_file][:100],
            "languages": self.language_breakdown(),
            "extensions": [{"extension": e, "count": c} for e, c in ext.most_common(25)],
            "total_bytes": sum(f.size for f in self.files),
            "directory_count": len({f.directory for f in self.files}),
            "directory_tree": self.directory_tree(),
            "ignored_directories": dict(self.ignored_directories.most_common(15)),
            "skipped": dict(self.skipped),
        }


def _is_sensitive(name):
    return any(p.search(name) for p in SENSITIVE_PATTERNS)


def _is_test(rel_path):
    parts = rel_path.split("/")
    return any(p.lower() in TEST_DIR_NAMES for p in parts[:-1]) or bool(TEST_FILE_RE.match(parts[-1]))


def _looks_binary(chunk):
    return b"\x00" in chunk


def scan_repository(root):
    """Scan ``root`` (a temporary working copy). Symlinks are ignored; contents are only read."""
    cfg = settings.ANALYZER
    max_files = cfg["MAX_FILE_COUNT"]
    max_file_size = cfg["MAX_FILE_SIZE_KB"] * 1024
    max_total_text = cfg["MAX_TOTAL_TEXT_MB"] * 1024 * 1024
    root = Path(root).resolve()
    result = ScanResult(root=root)
    text_budget = max_total_text

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept = []
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if d in IGNORED_DIRS or d.endswith(".egg-info"):
                result.ignored_directories[d] += 1
            elif os.path.islink(full):
                result.skipped["symlink"] += 1
            else:
                kept.append(d)
        dirnames[:] = sorted(kept)

        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            if full.is_symlink():
                result.skipped["symlink"] += 1
                continue
            try:
                resolved = full.resolve()
            except OSError:
                result.skipped["unreadable"] += 1
                continue
            if not resolved.is_relative_to(root):
                result.skipped["outside_repository"] += 1
                continue
            if len(result.files) >= max_files:
                raise RepositoryError(
                    "too_large", f"Repository has more than {max_files} files (limit can be changed in settings)."
                )
            rel = resolved.relative_to(root).as_posix()
            lower = filename.lower()
            language = language_for(filename)
            try:
                size = full.stat().st_size
            except OSError:
                result.skipped["unreadable"] += 1
                continue
            sf = ScannedFile(path=rel, extension=full.suffix.lower(), language=language, size=size)
            sf.is_dependency_file = lower in DEPENDENCY_FILE_NAMES or bool(re.match(r"^requirements[\w.-]*\.txt$", lower))
            sf.is_sensitive = _is_sensitive(filename)
            sf.is_source = language in SOURCE_LANGUAGES
            sf.is_frontend = language in FRONTEND_LANGUAGES
            sf.is_test = _is_test(rel)
            sf.is_config = (
                lower in CONFIG_FILE_NAMES or language in CONFIG_LANGUAGES or lower.endswith((".config.js", ".conf"))
            ) and not sf.is_dependency_file
            result.files.append(sf)

            readable = language != "Other" or sf.is_dependency_file
            if sf.is_sensitive:
                sf.skipped_reason = "sensitive file (not read)"
                result.skipped["sensitive"] += 1
                continue
            if not readable:
                continue
            if size > max_file_size:
                sf.skipped_reason = "file too large"
                result.skipped["too_large"] += 1
                continue
            if size > text_budget:
                sf.skipped_reason = "total text budget exceeded"
                result.skipped["text_budget"] += 1
                continue
            try:
                with open(full, "rb") as fh:
                    data = fh.read(max_file_size + 1)
            except OSError:
                result.skipped["unreadable"] += 1
                continue
            if _looks_binary(data[:8192]):
                sf.skipped_reason = "binary file"
                result.skipped["binary"] += 1
                continue
            sf.content = data.decode("utf-8", errors="replace")
            text_budget -= len(data)
    return result
