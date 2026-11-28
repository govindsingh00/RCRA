"""
Safe retrieval of public GitHub repositories (and bundled demo repositories).

Security notes
--------------
* Only ``github.com`` repositories are accepted; every outgoing URL is built by
  this module from a validated owner/name pair, so users cannot make the
  server fetch arbitrary URLs or local paths.
* Repositories are cloned with ``git clone --depth 1`` (hooks from a remote
  repository are never executed by git) or downloaded as a zip archive whose
  entries are validated before extraction.
* Nothing from the repository is ever executed; it is only read.
"""
import io
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from django.conf import settings

from .errors import RepositoryError

logger = logging.getLogger("analyzer")

OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
DEMO_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,60}$")
ALLOWED_HOSTS = {"github.com", "www.github.com"}
ALLOWED_FETCH_HOSTS = {"github.com", "api.github.com", "codeload.github.com"}
DEMO_SCHEME = "demo://"
# Directories never copied out of a demo repository.
DEMO_COPY_IGNORE = shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".venv", "venv")


def limits():
    return settings.ANALYZER


@dataclass
class RepositoryRef:
    owner: str
    name: str
    branch: str = ""
    demo: bool = False

    @property
    def full_name(self):
        return f"{self.owner}/{self.name}"

    @property
    def canonical_url(self):
        if self.demo:
            return f"{DEMO_SCHEME}{self.name}"
        return f"https://github.com/{self.owner}/{self.name}"

    @property
    def clone_url(self):
        return f"https://github.com/{self.owner}/{self.name}.git"


# ---------------------------------------------------------------------------
# URL validation
# ---------------------------------------------------------------------------
def list_demo_repositories():
    if not limits()["ENABLE_DEMO_REPOSITORIES"]:
        return []
    base = Path(limits()["DEMO_REPOSITORIES_DIR"])
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and DEMO_NAME_RE.match(p.name))


def parse_repository_url(raw_url):
    """Validate a user-supplied repository URL and return a :class:`RepositoryRef`.

    Supported: ``https://github.com/owner/repo``, with ``.git``, trailing slash,
    ``/tree/<branch>``, ``www.``, missing scheme, ``git@github.com:owner/repo.git``
    and ``demo://<name>`` for bundled demo repositories.
    """
    if not raw_url or not isinstance(raw_url, str):
        raise RepositoryError("invalid_url", "Please enter a GitHub repository URL.")
    url = raw_url.strip()
    if len(url) > 300 or any(ch.isspace() for ch in url) or "\x00" in url:
        raise RepositoryError("invalid_url", "The repository URL contains invalid characters.")

    if url.lower().startswith(DEMO_SCHEME):
        name = url[len(DEMO_SCHEME):].strip("/")
        if not DEMO_NAME_RE.match(name) or name not in list_demo_repositories():
            raise RepositoryError("invalid_url", "Unknown demo repository. Use one of the bundled demo names.")
        return RepositoryRef(owner="demo", name=name, demo=True)

    ssh = re.match(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if ssh:
        return _validated_ref(ssh.group(1), ssh.group(2), "")

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise RepositoryError("invalid_url", "Only http(s) GitHub URLs are supported.")
    try:
        port = parsed.port
    except ValueError:
        raise RepositoryError("invalid_url", "The repository URL is not valid.")
    if parsed.username or parsed.password or port:
        raise RepositoryError("invalid_url", "URLs with credentials or custom ports are not allowed.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise RepositoryError(
            "invalid_url", "Only public repositories hosted on github.com are supported (e.g. https://github.com/owner/repo)."
        )
    parts = [p for p in parsed.path.split("/") if p]
    if any(p in (".", "..") for p in parts) or "%" in parsed.path:
        raise RepositoryError("invalid_url", "The repository URL is not valid.")
    if len(parts) < 2:
        raise RepositoryError("invalid_url", "The URL must include both the repository owner and name.")
    owner, name = parts[0], parts[1]
    if name.endswith(".git"):
        name = name[:-4]
    branch = ""
    if len(parts) >= 4 and parts[2] == "tree":
        branch = "/".join(parts[3:])
    elif len(parts) > 2 and parts[2] not in ("tree", "blob", "issues", "pulls", "wiki", "actions", "releases"):
        raise RepositoryError("unsupported_format", "This GitHub URL format is not supported. Use the repository home page URL.")
    return _validated_ref(owner, name, branch)


def _validated_ref(owner, name, branch):
    if name.endswith(".git"):
        name = name[:-4]
    if not OWNER_RE.match(owner) or not REPO_RE.match(name) or name in (".", ".."):
        raise RepositoryError("invalid_url", "The repository owner or name is not valid.")
    if branch and (not BRANCH_RE.match(branch) or ".." in branch or branch.startswith(("-", "/"))):
        raise RepositoryError("invalid_url", "The branch name in the URL is not valid.")
    return RepositoryRef(owner=owner, name=name, branch=branch)


# ---------------------------------------------------------------------------
# HTTP helpers restricted to GitHub hosts
# ---------------------------------------------------------------------------
class _GitHubOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = (urlparse(newurl).hostname or "").lower()
        if urlparse(newurl).scheme != "https" or host not in ALLOWED_FETCH_HOSTS:
            raise RepositoryError("inaccessible", "GitHub redirected to an unexpected location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_GitHubOnlyRedirectHandler)


def _http_get(url, accept="application/vnd.github+json"):
    host = (urlparse(url).hostname or "").lower()
    if host not in ALLOWED_FETCH_HOSTS:
        raise RepositoryError("invalid_url", "Refusing to contact a non-GitHub host.")
    request = urllib.request.Request(url, headers={"User-Agent": "requirement-impact-analyzer", "Accept": accept})
    return _opener.open(request, timeout=limits()["HTTP_TIMEOUT_SECONDS"])


def fetch_repository_metadata(ref):
    """Return GitHub API metadata, or ``None`` when the API cannot be used (e.g. rate limit)."""
    try:
        with _http_get(f"https://api.github.com/repos/{ref.owner}/{ref.name}") as resp:
            return json.loads(resp.read(1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise RepositoryError(
                "inaccessible", f"Repository {ref.full_name} was not found. It may be private, renamed or deleted."
            )
        if exc.code in (403, 429):
            logger.warning("GitHub API rate-limited; continuing with git checks")
            return None
        raise RepositoryError("inaccessible", f"GitHub returned HTTP {exc.code} for {ref.full_name}.")
    except (urllib.error.URLError, TimeoutError, OSError):
        logger.warning("GitHub API unreachable; continuing with git checks")
        return None


def git_available():
    return shutil.which("git") is not None


def _git_env():
    env = {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_ASKPASS": "echo",
        "GCM_INTERACTIVE": "never",
    }
    for key in ("PATH", "SYSTEMROOT", "SystemRoot", "HOME", "USERPROFILE", "TEMP", "TMP", "LANG"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def check_repository(ref):
    """Verify the repository exists, is public and within the size limit."""
    if ref.demo:
        return {"default_branch": "", "size_kb": None, "description": "Bundled demo repository"}
    meta = fetch_repository_metadata(ref)
    max_kb = limits()["MAX_REPO_SIZE_MB"] * 1024
    if meta is not None:
        if meta.get("private"):
            raise RepositoryError("inaccessible", "Private repositories are not supported.")
        size_kb = int(meta.get("size") or 0)
        if size_kb > max_kb:
            raise RepositoryError(
                "too_large",
                f"Repository is about {size_kb // 1024} MB, which exceeds the {limits()['MAX_REPO_SIZE_MB']} MB limit.",
            )
        return {
            "default_branch": meta.get("default_branch", ""),
            "size_kb": size_kb,
            "description": (meta.get("description") or "")[:300],
            "stars": meta.get("stargazers_count"),
            "github_language": meta.get("language"),
        }
    # API unavailable: fall back to a lightweight git reachability check.
    if git_available():
        try:
            result = subprocess.run(
                ["git", "ls-remote", "--heads", ref.clone_url],
                capture_output=True, text=True, timeout=30, env=_git_env(), stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            raise RepositoryError("network_error", "Timed out while contacting GitHub.")
        if result.returncode != 0:
            raise RepositoryError("inaccessible", f"Repository {ref.full_name} is not accessible (private or does not exist).")
    return {"default_branch": "", "size_kb": None, "description": ""}


# ---------------------------------------------------------------------------
# Temporary working directory
# ---------------------------------------------------------------------------
def _on_rm_error(func, path, _exc_info):
    # Git marks object files read-only on Windows; make writable and retry.
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def remove_tree(path):
    if path and os.path.isdir(path):
        shutil.rmtree(path, onerror=_on_rm_error)


@contextmanager
def working_directory():
    """Create a private temporary directory and always delete it afterwards."""
    base = limits()["TEMP_DIR"]
    if base:
        os.makedirs(base, exist_ok=True)
    path = tempfile.mkdtemp(prefix="rcia_", dir=base)
    try:
        yield Path(path)
    finally:
        remove_tree(path)


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------
def directory_size(root, skip=(".git",)):
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for f in filenames:
            fp = os.path.join(dirpath, f)
            if not os.path.islink(fp):
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    return total


def retrieve_repository(ref, workdir, default_branch=""):
    """Place the repository contents into ``workdir/repo`` and return that path and the method used."""
    target = Path(workdir) / "repo"
    if ref.demo:
        source = Path(limits()["DEMO_REPOSITORIES_DIR"]) / ref.name
        shutil.copytree(source, target, symlinks=True, ignore=DEMO_COPY_IGNORE)
        method = "local demo copy"
    else:
        method = None
        if git_available():
            try:
                _git_clone(ref, target)
                method = "git clone"
            except RepositoryError as exc:
                if exc.code in ("too_large",):
                    raise
                logger.info("git clone failed (%s); falling back to archive download", exc.message)
                remove_tree(target)
        if method is None:
            download_archive(ref, target, ref.branch or default_branch)
            method = "GitHub archive download"
    remove_tree(target / ".git")
    size = directory_size(target)
    if size > limits()["MAX_REPO_SIZE_MB"] * 1024 * 1024:
        raise RepositoryError("too_large", f"Repository contents exceed the {limits()['MAX_REPO_SIZE_MB']} MB limit.")
    return target, method


def _git_clone(ref, target):
    cmd = [
        "git", "-c", "core.symlinks=false", "-c", "protocol.file.allow=never", "-c", "core.fsmonitor=false",
        "clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet",
    ]
    if ref.branch:
        cmd += ["--branch", ref.branch]
    cmd += ["--", ref.clone_url, str(target)]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=limits()["CLONE_TIMEOUT_SECONDS"],
            env=_git_env(), stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise RepositoryError("too_large", "Cloning took too long; the repository may be too large.")
    if result.returncode != 0:
        raise RepositoryError("inaccessible", "git clone failed: " + (result.stderr or "").strip()[:200])


def download_archive(ref, target, branch=""):
    ref_part = f"refs/heads/{branch}" if branch else "HEAD"
    url = f"https://codeload.github.com/{ref.owner}/{ref.name}/zip/{ref_part}"
    max_bytes = limits()["MAX_REPO_SIZE_MB"] * 1024 * 1024
    try:
        with _http_get(url, accept="application/zip") as resp:
            data = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise RepositoryError("inaccessible", f"Could not download repository archive (HTTP {exc.code}).")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RepositoryError("network_error", "Could not reach GitHub to download the repository.")
    if len(data) > max_bytes:
        raise RepositoryError("too_large", f"Repository archive exceeds the {limits()['MAX_REPO_SIZE_MB']} MB limit.")
    safe_extract_zip(io.BytesIO(data), target)


def _safe_member_path(name):
    """Return a safe relative PurePosixPath for an archive entry or ``None`` if it must be rejected."""
    normalized = name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or "\x00" in normalized:
        return None
    path = PurePosixPath(normalized)
    if any(part in ("..",) for part in path.parts):
        return None
    return path


def safe_extract_zip(fileobj, target):
    """Extract a GitHub zip archive with path-traversal, symlink, bomb and size protection.

    The single top-level folder GitHub adds (``repo-branch/``) is stripped.
    """
    cfg = limits()
    max_total = cfg["MAX_REPO_SIZE_MB"] * 1024 * 1024
    max_files = cfg["MAX_FILE_COUNT"]
    max_file = cfg["MAX_FILE_SIZE_KB"] * 1024
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    root_resolved = target.resolve()
    try:
        archive = zipfile.ZipFile(fileobj)
    except zipfile.BadZipFile:
        raise RepositoryError("unsupported_format", "The repository archive is not a valid zip file.")
    with archive:
        members = archive.infolist()
        if len(members) > max_files * 2:
            raise RepositoryError("too_large", f"Repository has more than {max_files} files.")
        total = 0
        files_written = 0
        for info in members:
            path = _safe_member_path(info.filename)
            if path is None:
                raise RepositoryError("unsupported_format", f"Unsafe path in archive rejected: {info.filename[:100]}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                continue  # never materialise symlinks
            parts = path.parts[1:]  # strip GitHub's top-level folder
            if not parts:
                continue
            dest = target.joinpath(*parts)
            if not dest.resolve().is_relative_to(root_resolved):
                raise RepositoryError("unsupported_format", "Archive entry escapes the working directory.")
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            if info.file_size > max_file:
                continue  # oversized individual files are skipped, not extracted
            if info.compress_size and info.file_size / info.compress_size > 200:
                raise RepositoryError("unsupported_format", "Archive compression ratio is suspicious (possible zip bomb).")
            total += info.file_size
            files_written += 1
            if total > max_total:
                raise RepositoryError("too_large", f"Repository contents exceed the {cfg['MAX_REPO_SIZE_MB']} MB limit.")
            if files_written > max_files:
                raise RepositoryError("too_large", f"Repository has more than {max_files} files.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, open(dest, "wb") as out:
                out.write(src.read(max_file + 1)[:max_file])
