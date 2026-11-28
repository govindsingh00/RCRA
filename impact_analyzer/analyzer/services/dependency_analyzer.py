"""
Dependency detection (manifests + imports) and relationship building.

* Declared dependencies come from manifest files (requirements.txt, package.json, ...).
* Imported dependencies come from the import statements found by ``code_extractor``.
* Internal file-to-file relationships come from resolving imports (``detected``).
* Frontend-to-backend API relationships are matched by URL pattern (``inferred``).
"""
import json
import posixpath
import re
import sys
from dataclasses import dataclass, field

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    tomllib = None

PY_STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
NODE_BUILTINS = {
    "fs", "path", "os", "http", "https", "crypto", "url", "util", "events", "stream", "child_process", "buffer",
    "querystring", "zlib", "net", "tls", "dns", "assert", "readline", "cluster", "worker_threads", "timers",
    "process", "module", "vm", "perf_hooks", "string_decoder",
}
# Python import name -> distribution name, where they differ.
PY_IMPORT_TO_PACKAGE = {
    "pil": "pillow", "yaml": "pyyaml", "bs4": "beautifulsoup4", "sklearn": "scikit-learn", "cv2": "opencv-python",
    "dotenv": "python-dotenv", "jwt": "pyjwt", "mysqldb": "mysqlclient", "dateutil": "python-dateutil",
    "rest-framework": "djangorestframework", "corsheaders": "django-cors-headers", "crypto": "pycryptodome",
    "telegram": "python-telegram-bot", "socketio": "python-socketio", "jose": "python-jose",
    "multipart": "python-multipart", "magic": "python-magic", "serial": "pyserial", "attr": "attrs",
    "djstripe": "dj-stripe", "google": "google-api-python-client", "firebase-admin": "firebase-admin",
}
JS_EXTENSIONS = ["", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".json", ".css", ".scss"]
JS_INDEX_FILES = ["index.js", "index.jsx", "index.ts", "index.tsx", "index.vue"]
PHP_INTERNAL_ROOTS = {"app", "tests", "database", "config", "routes"}


def normalize_name(name):
    return re.sub(r"[-_.]+", "-", (name or "").strip().lower())


@dataclass
class DependencyRecord:
    name: str
    ecosystem: str  # python | npm | maven | composer | java | php
    version: str = ""
    manifests: list = field(default_factory=list)
    declared: bool = False
    imported: bool = False
    used_in: set = field(default_factory=set)
    dev: bool = False

    @property
    def key(self):
        return (self.ecosystem, normalize_name(self.name))

    @property
    def match_names(self):
        """Normalised names used when comparing with technology package lists."""
        n = normalize_name(self.name)
        names = {n}
        if "/" in n:  # @scope/pkg, vendor/pkg
            scope, _, pkg = n.partition("/")
            names |= {scope.lstrip("@"), pkg}
        if ":" in n:  # maven group:artifact
            names |= set(n.split(":"))
        if self.ecosystem in ("java", "maven"):
            names |= set(re.split(r"[.:]", n)) - {"com", "org", "io", "net"}
        for suffix in ("-binary", "-python", "-sdk", "-js", "-php", "-node"):
            if n.endswith(suffix):
                names.add(n[: -len(suffix)])
        for prefix in ("python-", "py", "node-"):
            if n.startswith(prefix) and len(n) > len(prefix) + 2:
                names.add(n[len(prefix):])
        return names

    @property
    def tokens(self):
        return set(re.split(r"[-/:@.]+", normalize_name(self.name))) - {""}


@dataclass
class Edge:
    source: str
    target: str
    relationship_type: str  # imports | includes | calls-api | declares | uses-package
    detection_type: str  # detected | inferred
    detail: str = ""


@dataclass
class DependencyGraph:
    dependencies: dict = field(default_factory=dict)  # key -> DependencyRecord
    internal_edges: list = field(default_factory=list)  # file -> file
    package_edges: list = field(default_factory=list)  # file -> package (detected)
    file_packages: dict = field(default_factory=dict)  # file -> set(dependency keys)
    manifests_parsed: list = field(default_factory=list)

    def imports_of(self, path):
        return [e for e in self.internal_edges if e.source == path]

    def importers_of(self, path):
        return [e for e in self.internal_edges if e.target == path]


# ---------------------------------------------------------------------------
# Manifest parsing
# ---------------------------------------------------------------------------
REQ_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*([<>=!~^][^;#]*)?")


def parse_requirements_txt(content):
    deps = []
    for raw in content.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http:", "https:", "file:")):
            continue
        m = REQ_LINE.match(line)
        if m:
            deps.append((m.group(1), (m.group(3) or "").strip(), False))
    return deps


def _pep508_name(spec):
    m = REQ_LINE.match(spec or "")
    return (m.group(1), (m.group(3) or "").strip()) if m else (None, "")


def parse_pyproject(content):
    deps = []
    data = None
    if tomllib is not None:
        try:
            data = tomllib.loads(content)
        except Exception:
            data = None
    if data is not None:
        for spec in data.get("project", {}).get("dependencies", []) or []:
            name, ver = _pep508_name(spec)
            if name:
                deps.append((name, ver, False))
        for group in (data.get("project", {}).get("optional-dependencies", {}) or {}).values():
            for spec in group:
                name, ver = _pep508_name(spec)
                if name:
                    deps.append((name, ver, True))
        poetry = data.get("tool", {}).get("poetry", {})
        for section, dev in (("dependencies", False), ("dev-dependencies", True)):
            for name, ver in (poetry.get(section, {}) or {}).items():
                if name.lower() != "python":
                    deps.append((name, ver if isinstance(ver, str) else "", dev))
        return deps
    # Python 3.10 fallback: lightweight pattern parsing.
    block = re.search(r"^dependencies\s*=\s*\[(.*?)\]", content, re.S | re.M)
    if block:
        for spec in re.findall(r"['\"]([^'\"]+)['\"]", block.group(1)):
            name, ver = _pep508_name(spec)
            if name:
                deps.append((name, ver, False))
    for section in re.finditer(r"^\[tool\.poetry\.(dev-)?dependencies\]\s*$(.*?)(?=^\[|\Z)", content, re.S | re.M):
        for m in re.finditer(r"^([A-Za-z0-9._-]+)\s*=\s*['\"]?([^'\"\n]*)", section.group(2), re.M):
            if m.group(1).lower() != "python":
                deps.append((m.group(1), m.group(2), bool(section.group(1))))
    return deps


def parse_pipfile(content):
    deps = []
    for section in re.finditer(r"^\[(dev-)?packages\]\s*$(.*?)(?=^\[|\Z)", content, re.S | re.M):
        for m in re.finditer(r"^\"?([A-Za-z0-9._-]+)\"?\s*=\s*['\"]?([^'\"\n]*)", section.group(2), re.M):
            deps.append((m.group(1), m.group(2), bool(section.group(1))))
    return deps


def parse_setup_py(content):
    deps = []
    block = re.search(r"install_requires\s*=\s*\[(.*?)\]", content, re.S)
    if block:
        for spec in re.findall(r"['\"]([^'\"]+)['\"]", block.group(1)):
            name, ver = _pep508_name(spec)
            if name:
                deps.append((name, ver, False))
    return deps


def parse_package_json(content):
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    deps = []
    for section, dev in (("dependencies", False), ("devDependencies", True), ("peerDependencies", False), ("optionalDependencies", False)):
        values = data.get(section) or {}
        if isinstance(values, dict):
            deps += [(n, str(v), dev) for n, v in values.items()]
    return deps


def parse_package_lock(content):
    """Only the project's root dependencies are taken from a lockfile (not the full tree)."""
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return []
    root = (data.get("packages") or {}).get("") if isinstance(data, dict) else None
    if isinstance(root, dict):
        deps = [(n, str(v), False) for n, v in (root.get("dependencies") or {}).items()]
        deps += [(n, str(v), True) for n, v in (root.get("devDependencies") or {}).items()]
        return deps
    return []


def parse_pom_xml(content):
    deps = []
    for block in re.findall(r"<dependency>(.*?)</dependency>", content, re.S):
        group = re.search(r"<groupId>\s*([^<\s]+)\s*</groupId>", block)
        artifact = re.search(r"<artifactId>\s*([^<\s]+)\s*</artifactId>", block)
        version = re.search(r"<version>\s*([^<\s]+)\s*</version>", block)
        scope = re.search(r"<scope>\s*test\s*</scope>", block)
        if group and artifact:
            deps.append((f"{group.group(1)}:{artifact.group(1)}", version.group(1) if version else "", bool(scope)))
    return deps


def parse_composer_json(content):
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return []
    deps = []
    for section, dev in (("require", False), ("require-dev", True)):
        for name, ver in (data.get(section) or {}).items():
            if name != "php" and not name.startswith("ext-"):
                deps.append((name, str(ver), dev))
    return deps


def manifest_parser(filename):
    lower = filename.lower()
    if re.match(r"^requirements[\w.-]*\.txt$", lower):
        return parse_requirements_txt, "python"
    return {
        "pyproject.toml": (parse_pyproject, "python"),
        "pipfile": (parse_pipfile, "python"),
        "setup.py": (parse_setup_py, "python"),
        "package.json": (parse_package_json, "npm"),
        "package-lock.json": (parse_package_lock, "npm"),
        "pom.xml": (parse_pom_xml, "maven"),
        "composer.json": (parse_composer_json, "composer"),
    }.get(lower, (None, None))


# ---------------------------------------------------------------------------
# Import resolution
# ---------------------------------------------------------------------------
class _Resolver:
    def __init__(self, scan):
        self.paths = {f.path for f in scan.files}
        self.lower_paths = {p.lower(): p for p in self.paths}
        self.py_index = {}
        self.py_internal_names = set()
        for f in scan.files:
            if f.language != "Python":
                continue
            parts = f.path[:-3].split("/")
            self.py_internal_names.update(parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if parts:
                self.py_index[".".join(parts)] = f.path

    # Python ---------------------------------------------------------------
    def _py_lookup(self, importer, dotted):
        if not dotted:
            return None
        if dotted in self.py_index:
            return self.py_index[dotted]
        importer_pkg = importer[:-3].split("/")[:-1]
        sibling = ".".join(importer_pkg + [dotted])
        if sibling in self.py_index:
            return self.py_index[sibling]
        suffix = "." + dotted
        matches = [k for k in self.py_index if k.endswith(suffix)]
        if not matches:
            return None
        importer_dotted = ".".join(importer_pkg)
        matches.sort(key=lambda k: (-len(posixpath.commonprefix([k, importer_dotted])), len(k)))
        return self.py_index[matches[0]]

    def resolve_python(self, importer, ref):
        """Return (internal_paths, external_top_level_or_None)."""
        resolved = []
        if ref.level:
            base = importer[:-3].split("/")[:-1]
            if ref.level > 1:
                base = base[: len(base) - (ref.level - 1)]
            prefix = ".".join(base + ([ref.module] if ref.module else []))
            for name in ref.names or []:
                p = self.py_index.get(f"{prefix}.{name}" if prefix else name)
                if p:
                    resolved.append(p)
            if not resolved and prefix in self.py_index:
                resolved.append(self.py_index[prefix])
            return resolved, None
        if ref.kind == "from-import":
            for name in ref.names or []:
                p = self._py_lookup(importer, f"{ref.module}.{name}")
                if p and p != importer:
                    resolved.append(p)
        if not resolved:
            p = self._py_lookup(importer, ref.module)
            if p and p != importer:
                resolved.append(p)
        if resolved:
            return resolved, None
        top = ref.module.split(".")[0]
        if not top or top in PY_STDLIB or top in self.py_internal_names:
            return [], None
        return [], top

    # JavaScript / CSS / HTML ---------------------------------------------
    def _try_file(self, candidate):
        candidate = posixpath.normpath(candidate)
        if candidate.startswith("../") or candidate == "..":
            return None
        for ext in JS_EXTENSIONS:
            if candidate + ext in self.paths:
                return candidate + ext
        for idx in JS_INDEX_FILES:
            if f"{candidate}/{idx}" in self.paths:
                return f"{candidate}/{idx}"
        head, tail = posixpath.split(candidate)
        for ext in (".scss", ".css"):  # SCSS partials
            partial = posixpath.join(head, "_" + tail)
            if partial + ext in self.paths:
                return partial + ext
        return None

    def resolve_path_like(self, importer, spec):
        """Resolve relative/alias specifiers. Returns (internal_path, external_package)."""
        spec = spec.split("?")[0].split("#")[0]
        if not spec or "{" in spec or spec.startswith(("http:", "https:", "//", "data:")):
            return None, None
        importer_dir = posixpath.dirname(importer)
        if spec.startswith("."):
            return self._try_file(posixpath.join(importer_dir, spec)), None
        if spec.startswith(("@/", "~/")):
            rest = spec[2:]
            return self._try_file("src/" + rest) or self._try_file(rest), None
        if spec.startswith("/"):
            rest = spec.lstrip("/")
            hit = self._try_file(rest)
            if not hit:
                matches = [p for p in self.paths if p.endswith("/" + rest)]
                hit = matches[0] if len(matches) == 1 else None
            return hit, None
        return None, spec

    def resolve_js(self, importer, spec):
        internal, bare = self.resolve_path_like(importer, spec)
        if internal or not bare:
            return internal, None
        if bare.startswith("node:"):
            return None, None
        for prefix in ("src/",):
            if bare.startswith(prefix):
                hit = self._try_file(bare)
                if hit:
                    return hit, None
        parts = bare.split("/")
        package = "/".join(parts[:2]) if bare.startswith("@") and len(parts) > 1 else parts[0]
        if package in NODE_BUILTINS:
            return None, None
        hit = self._try_file(bare)
        if hit:
            return hit, None
        return None, package

    # Java / PHP -----------------------------------------------------------
    def resolve_java(self, module):
        suffix = module.replace(".", "/") + ".java"
        for p in self.paths:
            if p.endswith(suffix):
                return p, None
        if module.startswith(("java.", "javax.")):
            return None, None
        parts = module.split(".")
        # Treat the project's own packages (any matching directory) as internal.
        dir_prefix = "/".join(parts[:3])
        if any(dir_prefix in p for p in self.paths if p.endswith(".java")):
            return None, None
        return None, ".".join(parts[:2])

    def resolve_php(self, importer, ref):
        if ref.kind == "include":
            internal, _ = self.resolve_path_like(importer, ref.module if ref.module.startswith((".", "/")) else "./" + ref.module)
            return internal, None
        parts = [p for p in ref.module.split("\\") if p]
        for start in range(len(parts)):
            candidate = "/".join(parts[start:]).lower() + ".php"
            for lp, real in self.lower_paths.items():
                if lp.endswith(candidate):
                    return real, None
        if not parts or parts[0].lower() in PHP_INTERNAL_ROOTS:
            return None, None
        return None, parts[0].lower()


def _python_package_name(top):
    n = normalize_name(top)
    return PY_IMPORT_TO_PACKAGE.get(n, n)


def analyze_dependencies(scan, code_infos):
    """Build the dependency list and the internal relationship graph."""
    graph = DependencyGraph()
    resolver = _Resolver(scan)

    def add_dependency(name, ecosystem, **kwargs):
        rec = DependencyRecord(name=name, ecosystem=ecosystem)
        existing = graph.dependencies.get(rec.key)
        if existing is None:
            graph.dependencies[rec.key] = rec
            existing = rec
        for attr, value in kwargs.items():
            if attr == "manifest" and value and value not in existing.manifests:
                existing.manifests.append(value)
            elif attr == "used_in" and value:
                existing.used_in.add(value)
            elif attr == "version" and value and not existing.version:
                existing.version = value[:100]
            elif attr in ("declared", "imported", "dev") and value:
                setattr(existing, attr, True)
        return existing

    # 1. Manifests
    for f in scan.files:
        if not f.is_dependency_file or f.content is None:
            continue
        parser, ecosystem = manifest_parser(f.name)
        if not parser:
            continue
        entries = parser(f.content)
        graph.manifests_parsed.append({"file": f.path, "ecosystem": ecosystem, "count": len(entries)})
        for name, version, dev in entries[:500]:
            rec = add_dependency(name, ecosystem, manifest=f.path, version=version, declared=True, dev=dev)
            graph.package_edges.append(Edge(f.path, rec.name, "declares", "detected", f"declared in {f.name}"))

    declared_python = {normalize_name(r.name): r for r in graph.dependencies.values() if r.ecosystem == "python"}
    declared_npm = {normalize_name(r.name): r for r in graph.dependencies.values() if r.ecosystem == "npm"}
    declared_composer = {}
    for r in graph.dependencies.values():
        if r.ecosystem == "composer":
            declared_composer.setdefault(normalize_name(r.name).split("/")[0], r)
    declared_maven = {}
    for r in graph.dependencies.values():
        if r.ecosystem == "maven":
            declared_maven.setdefault(normalize_name(r.name).split(":")[0], r)

    seen_edges = set()

    def add_internal(src, dst, rel, detection, detail):
        key = (src, dst, rel)
        if src != dst and key not in seen_edges:
            seen_edges.add(key)
            graph.internal_edges.append(Edge(src, dst, rel, detection, detail))

    def use_package(path, rec, line):
        rec.imported = True
        rec.used_in.add(path)
        graph.file_packages.setdefault(path, set()).add(rec.key)
        k = (path, rec.name, "uses-package")
        if k not in seen_edges:
            seen_edges.add(k)
            graph.package_edges.append(Edge(path, rec.name, "uses-package", "detected", f"imported at line {line}"))

    # 2. Imports
    for path, info in code_infos.items():
        for ref in info.imports:
            if info.language == "Python":
                internal, top = resolver.resolve_python(path, ref)
                for target in internal:
                    add_internal(path, target, "imports", "detected", f"{ref.kind} '{ref.module or '.'}' (line {ref.line})")
                if top:
                    pkg = _python_package_name(top)
                    rec = None
                    for cand in (pkg, normalize_name(top), pkg + "-binary", "python-" + pkg):
                        rec = declared_python.get(cand)
                        if rec:
                            break
                    rec = rec or add_dependency(top, "python")
                    use_package(path, rec, ref.line)
            elif info.language in ("JavaScript", "TypeScript", "Vue"):
                internal, package = resolver.resolve_js(path, ref.module)
                if internal:
                    add_internal(path, internal, "imports", "detected", f"{ref.kind} '{ref.module}' (line {ref.line})")
                elif package:
                    rec = declared_npm.get(normalize_name(package)) or add_dependency(package, "npm")
                    use_package(path, rec, ref.line)
            elif info.language == "Java":
                internal, package = resolver.resolve_java(ref.module)
                if internal:
                    add_internal(path, internal, "imports", "detected", f"import {ref.module} (line {ref.line})")
                elif package:
                    rec = declared_maven.get(normalize_name(package)) or add_dependency(package, "java")
                    use_package(path, rec, ref.line)
            elif info.language == "PHP":
                internal, vendor = resolver.resolve_php(path, ref)
                if internal:
                    add_internal(path, internal, "imports" if ref.kind == "use" else "includes", "detected",
                                 f"{ref.kind} {ref.module} (line {ref.line})")
                elif vendor:
                    rec = declared_composer.get(normalize_name(vendor)) or add_dependency(vendor, "php")
                    use_package(path, rec, ref.line)
            else:  # HTML / CSS
                internal, _ = resolver.resolve_path_like(path, ref.module)
                if internal:
                    add_internal(path, internal, "includes", "detected", f"{ref.kind} '{ref.module}' (line {ref.line})")

    # 3. API relationships (inferred by matching endpoint URLs with route definitions)
    routes = []
    for path, info in code_infos.items():
        for route in info.routes:
            segs = endpoint_segments(route)
            if segs:
                routes.append((segs, path, route))
    for path, info in code_infos.items():
        for call in info.api_calls:
            if re.match(r"^https?://", call.url) and not re.match(r"^https?://(localhost|127\.0\.0\.1)", call.url):
                continue
            call_segs = endpoint_segments(call.url)
            if not call_segs:
                continue
            best = None
            for segs, route_file, route in routes:
                if route_file == path:
                    continue
                if _segments_match(call_segs, segs):
                    quality = 2 if len(segs) == len(call_segs) else 1
                    if best is None or quality > best[0]:
                        best = (quality, route_file, route)
            if best:
                add_internal(path, best[1], "calls-api", "inferred",
                             f"{call.client} '{call.url}' (line {call.line}) matches route '{best[2]}'")
    return graph


def endpoint_segments(url):
    url = re.sub(r"^https?://[^/]+", "", url.strip())
    url = url.split("?")[0].split("#")[0]
    url = url.strip("^$")
    url = re.sub(r"\$\{[^}]*\}|<[^>]*>|\{[^}]*\}|\(\?P<[^>]+>[^)]*\)|\([^)]*\)", "*", url)
    segs = []
    for s in url.split("/"):
        s = s.strip()
        if not s:
            continue
        if s.startswith(":") or "*" in s or "+" in s or "\\" in s:
            s = "*"
        segs.append(s.lower())
    return segs


def _segments_match(call, route):
    if not route or len(route) > len(call):
        return False
    tail = call[len(call) - len(route):]
    if all(r == "*" for r in route):
        return False
    return all(r == "*" or c == "*" or r == c for c, r in zip(tail, route))
