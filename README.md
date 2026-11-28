<<<<<<< HEAD
# Requirement Change Impact & Risk Analyzer

MCA capstone project. Enter a **public GitHub repository URL**, the **old requirement** and the **new requirement**.
The application downloads the repository, scans it with static analysis (code is never executed), finds affected
files, dependencies and relationships, and estimates impact and risk. Optional local AI (Ollama) adds a second opinion.

## Technology
Python 3.10+ · Django 5.2 · SQLite (Django ORM) · Django templates + Tailwind CSS (prebuilt, no Node.js) ·
vis-network (bundled) · Python `ast` + regex parsers · Git / GitHub ZIP archive · Ollama (optional).

## Quick start (Windows)
Double-click `run_windows.bat`, or in Command Prompt:
```bat
cd /d "D:\MCA\TERM 3\Capstone\rcrc"
python -m venv myenv1
myenv1\Scripts\activate
pip install -r impact_analyzer\requirements.txt
cd impact_analyzer
python manage.py migrate
python manage.py runserver
```
Open http://127.0.0.1:8000/ . Admin: `python manage.py createsuperuser`, then http://127.0.0.1:8000/admin/ .

Run checks and tests:
```bat
python manage.py check
python manage.py makemigrations --check
python manage.py test
```

## Pages and accounts
- **Public pages:** Home (animated landing page), About, Contact Us, Login / Sign up.
- **After login (developers):** New Analysis, History and Settings appear in the navbar.
- Analysis, history and settings pages need a login; visitors are sent to the login page.
- Each developer sees only their own analyses. Superusers (admin) see all analyses.
- Contact Us messages are saved in SQLite. Read them at `/admin/` under **Contact messages**.

## Optional: local AI with Ollama
1. Install from https://ollama.com/download
2. `ollama pull llama3.2:3b` (or the lighter `llama3.2:1b`)
3. Settings page → set the model → **Save & test connection**.
If Ollama is not installed or does not respond, the rule-based analysis is used and the result says so.

## Demo repository
`demo_repositories/college-payment-demo` is a small Flask + React project that uses Razorpay (with its own Git history).
Use `demo://college-payment-demo` as the URL (works offline). It goes through exactly the same pipeline as GitHub repositories.
Try: old `Use Razorpay for payment processing.` → new `Replace Razorpay with Stripe.`

## How the analysis works
1. **Validate URL** – only `github.com/owner/repo` forms (also `.git`, `/tree/<branch>`, `git@github.com:`); local paths, other hosts, credentials and ports are rejected.
2. **Retrieve** – GitHub API metadata check (size/private), shallow `git clone` (symlinks disabled), fallback to the ZIP archive with path-traversal, symlink, zip-bomb, file-count and size protection. Files live in a temporary folder that is always deleted.
3. **Scan** – languages, source/test/config/dependency files; binary, sensitive (`.env`, keys) and oversized files are not read; `node_modules`, `.git`, `venv`, `dist`, `build` … are ignored.
4. **Extract** – Python via `ast` (imports, classes, functions, routes, HTTP calls); JS/TS/JSX/TSX, Java, PHP, HTML, CSS via patterns.
5. **Dependencies** – `requirements.txt`, `pyproject.toml`, `Pipfile`, `setup.py`, `package.json`, `package-lock.json`, `pom.xml`, `composer.json`; internal import graph; frontend API calls matched to backend routes (marked *inferred*).
6. **Requirements** – tokenising, stop words, a technology catalogue (payments, databases, CSS, frameworks, auth, email, cloud …) plus the repository's own package names; detects replacement/removal/addition/upgrade.
7. **Impact score per file** (each signal once): direct dependency +40, filename +20, code keyword +15, imports/imported by affected module +15, API relationship +10 (related terms score less); capped at 100.
   Levels: 80–100 Very High, 60–79 High, 40–59 Medium, 20–39 Low, 0–19 Minimal.
   Overall impact = 0.7 × average of the top-5 file scores + breadth bonus (max 30).
8. **Risk** – transparent points for affected files, modules, direct/indirect dependencies, external services, database, webhooks, frontend, backend, missing tests and relationships (max 110 → scaled to 100), plus complexity, effort, failure points and testing needs.
9. **Optional AI** – only requirements, detected results and short redacted excerpts of the top files are sent to the local model; AI output is labelled *AI Suggested*.

Scores are heuristic estimates to support planning, not exact predictions.

## Project structure
```
rcrc/
├── run_windows.bat
├── demo_repositories/college-payment-demo/
└── impact_analyzer/
    ├── manage.py  requirements.txt  .env.example  tailwind.config.js
    ├── impact_analyzer/          settings, urls
    └── analyzer/
        ├── models.py  views.py  forms.py  urls.py  admin.py
        ├── services/             github_service, repository_scanner, code_extractor,
        │                         dependency_analyzer, requirement_analyzer, impact_analyzer,
        │                         risk_analyzer, ai_analyzer, security, pipeline
        ├── templates/analyzer/   home, analyze (progress), result, repository, history, compare, settings, error
        ├── static/analyzer/      css/app.css (built), js/app.js, js/graph.js, vendor/vis-network
        └── tests/                47 automated tests
```
Models: `Analysis`, `AnalyzedFile`, `Dependency`, `DependencyRelationship`, `RiskAnalysis`, `Recommendation`, `AppSettings`.

## Rebuilding CSS (only if you edit templates)
Download the Tailwind v3 standalone CLI (`tailwindcss-windows-x64.exe`) and run from `impact_analyzer`:
`tailwindcss -c tailwind.config.js -i analyzer/static/analyzer/src/input.css -o analyzer/static/analyzer/css/app.css --minify`

## Limitations
- Public GitHub repositories only; large repositories (>100 MB / 5000 files by default) are rejected.
- Non-Python languages use pattern matching, not full parsers; dynamic imports/reflection may be missed.
- Relationship and API matching is heuristic; inferred edges are marked as such.
- Analyses run in a background thread of the development server (no task queue).
=======
# RCRA
Requirement Change Risk Analyser is a web-based application that analyzes the impact of changes in software requirements. It identifies affected modules, estimates development time and cost, highlights potential risks, and helps developers understand how a requirement change may affect the existing project.
>>>>>>> 41ce96e6835725612df6d49149c102fd55221f27
