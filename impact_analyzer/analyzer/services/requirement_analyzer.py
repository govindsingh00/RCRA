"""
Generic requirement-change analysis.

The engine normalises and tokenises both requirements, removes stop words,
detects technology names with a maintainable alias dictionary, recognises
functional concepts, classifies the change (replacement, addition, removal,
modification) and produces search terms for the impact analyser.

The alias dictionary cannot know every technology. Unknown words that match a
dependency declared or imported by the scanned repository are promoted to
technologies automatically ("dependency matching").
"""
import re
from dataclasses import dataclass, field

# key, display name, category, aliases (lower case), package names, ambiguous?
# Ambiguous aliases are common English words; they only count in a requirement
# when written with a capital letter (e.g. "React", "Express").
_TECH_ROWS = [
    # Payments
    ("razorpay", "Razorpay", "payment", ["razorpay"], ["razorpay", "razorpay-php", "django-razorpay", "react-razorpay"], False),
    ("stripe", "Stripe", "payment", ["stripe"], ["stripe", "@stripe/stripe-js", "@stripe/react-stripe-js", "stripe-php", "com.stripe", "dj-stripe", "djstripe"], False),
    ("paypal", "PayPal", "payment", ["paypal"], ["paypalrestsdk", "paypal-checkout-serversdk", "@paypal/checkout-server-sdk", "@paypal/react-paypal-js", "paypal-rest-sdk", "com.paypal"], False),
    ("paytm", "Paytm", "payment", ["paytm"], ["paytmchecksum", "paytm-pg"], False),
    ("braintree", "Braintree", "payment", ["braintree"], ["braintree", "braintree-web"], False),
    ("square", "Square", "payment", ["square"], ["squareup", "square"], True),
    ("cashfree", "Cashfree", "payment", ["cashfree"], ["cashfree-pg", "cashfree-sdk"], False),
    ("phonepe", "PhonePe", "payment", ["phonepe"], ["phonepe-pg-sdk-python"], False),
    # Databases
    ("mysql", "MySQL", "database", ["mysql"], ["mysqlclient", "pymysql", "mysql-connector-python", "mysql", "mysql2", "mysql-connector-java", "com.mysql"], False),
    ("postgresql", "PostgreSQL", "database", ["postgresql", "postgres", "psql"], ["psycopg2", "psycopg2-binary", "psycopg", "asyncpg", "pg", "postgresql", "org.postgresql"], False),
    ("sqlite", "SQLite", "database", ["sqlite", "sqlite3"], ["sqlite3", "better-sqlite3", "org.xerial"], False),
    ("mongodb", "MongoDB", "database", ["mongodb", "mongo"], ["pymongo", "mongodb", "motor", "mongoengine", "djongo", "org.mongodb"], False),
    ("mariadb", "MariaDB", "database", ["mariadb"], ["mariadb"], False),
    ("oracle", "Oracle DB", "database", ["oracle"], ["cx-oracle", "oracledb", "com.oracle"], True),
    ("mssql", "SQL Server", "database", ["mssql", "sql server", "sqlserver"], ["pyodbc", "mssql", "tedious", "com.microsoft.sqlserver"], False),
    ("firebase", "Firebase", "database", ["firebase", "firestore"], ["firebase", "firebase-admin", "pyrebase", "@firebase/app"], False),
    ("dynamodb", "DynamoDB", "database", ["dynamodb"], ["@aws-sdk/client-dynamodb"], False),
    ("cassandra", "Cassandra", "database", ["cassandra"], ["cassandra-driver"], False),
    ("supabase", "Supabase", "database", ["supabase"], ["supabase", "@supabase/supabase-js"], False),
    ("redis", "Redis", "cache", ["redis"], ["redis", "django-redis", "ioredis", "aioredis"], False),
    ("memcached", "Memcached", "cache", ["memcached", "memcache"], ["pymemcache", "python-memcached", "memcached"], False),
    ("elasticsearch", "Elasticsearch", "search", ["elasticsearch", "elastic search"], ["elasticsearch", "@elastic/elasticsearch", "elasticsearch-dsl"], False),
    # ORMs
    ("sqlalchemy", "SQLAlchemy", "orm", ["sqlalchemy"], ["sqlalchemy", "flask-sqlalchemy"], False),
    ("sequelize", "Sequelize", "orm", ["sequelize"], ["sequelize"], False),
    ("mongoose", "Mongoose", "orm", ["mongoose"], ["mongoose"], False),
    ("prisma", "Prisma", "orm", ["prisma"], ["prisma", "@prisma/client"], False),
    ("typeorm", "TypeORM", "orm", ["typeorm"], ["typeorm"], False),
    ("hibernate", "Hibernate", "orm", ["hibernate"], ["org.hibernate"], False),
    ("peewee", "Peewee", "orm", ["peewee"], ["peewee"], False),
    # CSS frameworks / styling
    ("bootstrap", "Bootstrap", "css", ["bootstrap"], ["bootstrap", "react-bootstrap", "django-bootstrap4", "django-bootstrap5", "crispy-bootstrap5"], False),
    ("tailwind", "Tailwind CSS", "css", ["tailwind", "tailwindcss", "tailwind css"], ["tailwindcss", "django-tailwind", "@tailwindcss/forms"], False),
    ("bulma", "Bulma", "css", ["bulma"], ["bulma"], False),
    ("materialize", "Materialize", "css", ["materialize", "materializecss"], ["materialize-css"], False),
    ("foundation", "Foundation", "css", ["foundation"], ["foundation-sites"], True),
    ("material_ui", "Material UI", "css", ["material ui", "material-ui", "mui"], ["@mui/material", "@material-ui/core"], False),
    ("chakra", "Chakra UI", "css", ["chakra", "chakra ui"], ["@chakra-ui/react"], False),
    ("sass", "Sass", "css", ["sass", "scss"], ["sass", "node-sass"], False),
    ("styled_components", "styled-components", "css", ["styled-components", "styled components"], ["styled-components"], False),
    # Frontend frameworks
    ("react", "React", "frontend", ["react", "reactjs", "react.js"], ["react", "react-dom"], True),
    ("vue", "Vue.js", "frontend", ["vue", "vuejs", "vue.js"], ["vue", "nuxt"], True),
    ("angular", "Angular", "frontend", ["angular", "angularjs"], ["@angular/core", "angular"], True),
    ("svelte", "Svelte", "frontend", ["svelte", "sveltekit"], ["svelte", "@sveltejs/kit"], False),
    ("jquery", "jQuery", "frontend", ["jquery"], ["jquery"], False),
    ("nextjs", "Next.js", "frontend", ["nextjs", "next.js"], ["next"], False),
    ("nuxt", "Nuxt", "frontend", ["nuxt", "nuxtjs", "nuxt.js"], ["nuxt"], False),
    # Backend frameworks
    ("flask", "Flask", "backend", ["flask"], ["flask", "flask-cors", "flask-login", "flask-wtf", "flask-restful", "flask-sqlalchemy", "flask-migrate"], True),
    ("django", "Django", "backend", ["django"], ["django", "djangorestframework"], False),
    ("fastapi", "FastAPI", "backend", ["fastapi"], ["fastapi", "uvicorn", "starlette"], False),
    ("express", "Express", "backend", ["express", "expressjs", "express.js"], ["express"], True),
    ("nestjs", "NestJS", "backend", ["nestjs", "nest.js"], ["@nestjs/core"], False),
    ("koa", "Koa", "backend", ["koa"], ["koa"], False),
    ("spring", "Spring Boot", "backend", ["spring", "spring boot", "springboot"], ["org.springframework", "org.springframework.boot"], True),
    ("laravel", "Laravel", "backend", ["laravel"], ["laravel", "illuminate", "laravel/framework"], False),
    ("rails", "Ruby on Rails", "backend", ["rails", "ruby on rails"], ["rails"], True),
    ("node", "Node.js", "backend", ["nodejs", "node.js"], [], False),
    # Authentication
    ("jwt", "JWT", "auth", ["jwt", "json web token"], ["pyjwt", "jsonwebtoken", "djangorestframework-simplejwt", "jose", "python-jose"], False),
    ("oauth", "OAuth", "auth", ["oauth", "oauth2"], ["authlib", "oauthlib", "requests-oauthlib", "passport-oauth2", "django-oauth-toolkit"], False),
    ("auth0", "Auth0", "auth", ["auth0"], ["auth0-python", "@auth0/auth0-react", "auth0"], False),
    ("passport", "Passport.js", "auth", ["passport", "passport.js"], ["passport", "passport-local", "passport-jwt"], True),
    ("keycloak", "Keycloak", "auth", ["keycloak"], ["python-keycloak", "keycloak-js"], False),
    ("allauth", "django-allauth", "auth", ["allauth", "django-allauth"], ["django-allauth"], False),
    ("firebase_auth", "Firebase Auth", "auth", ["firebase auth", "firebase authentication"], ["firebase-admin", "firebase"], False),
    ("session_auth", "Session authentication", "auth", ["session authentication", "session-based authentication"], [], False),
    # Email / SMS
    ("sendgrid", "SendGrid", "email", ["sendgrid"], ["sendgrid", "@sendgrid/mail", "django-sendgrid-v5"], False),
    ("mailgun", "Mailgun", "email", ["mailgun"], ["mailgun", "mailgun-js", "django-anymail"], False),
    ("smtp", "SMTP", "email", ["smtp", "smtplib"], ["smtplib"], False),
    ("ses", "Amazon SES", "email", ["amazon ses", "aws ses"], ["django-ses"], False),
    ("nodemailer", "Nodemailer", "email", ["nodemailer"], ["nodemailer"], False),
    ("twilio", "Twilio", "sms", ["twilio"], ["twilio"], False),
    ("msg91", "MSG91", "sms", ["msg91"], ["msg91"], False),
    # Cloud / storage
    ("aws_s3", "AWS S3", "storage", ["s3", "aws s3", "amazon s3"], ["boto3", "django-storages", "@aws-sdk/client-s3", "aws-sdk"], False),
    ("cloudinary", "Cloudinary", "storage", ["cloudinary"], ["cloudinary", "django-cloudinary-storage"], False),
    ("azure_blob", "Azure Blob Storage", "storage", ["azure blob", "azure storage"], ["azure-storage-blob", "@azure/storage-blob"], False),
    ("gcs", "Google Cloud Storage", "storage", ["google cloud storage", "gcs"], ["google-cloud-storage", "@google-cloud/storage"], False),
    ("local_storage", "Local file storage", "storage", ["local storage", "filesystem storage"], [], False),
    ("aws", "AWS", "cloud", ["aws", "amazon web services"], ["boto3", "botocore", "aws-sdk"], False),
    ("azure", "Azure", "cloud", ["azure"], ["azure-identity", "@azure/identity"], False),
    ("gcp", "Google Cloud", "cloud", ["gcp", "google cloud"], ["google-cloud-core"], False),
    ("heroku", "Heroku", "cloud", ["heroku"], ["django-heroku", "gunicorn"], False),
    # Messaging / tasks
    ("celery", "Celery", "queue", ["celery"], ["celery", "django-celery-beat", "django-celery-results"], False),
    ("rabbitmq", "RabbitMQ", "queue", ["rabbitmq"], ["pika", "amqplib", "kombu"], False),
    ("kafka", "Kafka", "queue", ["kafka"], ["kafka-python", "confluent-kafka", "kafkajs"], False),
    ("rq", "RQ", "queue", ["python-rq"], ["rq", "django-rq"], False),
    ("bull", "Bull", "queue", ["bullmq"], ["bull", "bullmq"], False),
    ("socketio", "Socket.IO", "realtime", ["socket.io", "socketio"], ["socket.io", "socket.io-client", "python-socketio", "flask-socketio"], False),
    ("websocket", "WebSockets", "realtime", ["websocket", "websockets"], ["websockets", "ws", "channels"], False),
    ("channels", "Django Channels", "realtime", ["django channels"], ["channels", "channels-redis"], False),
    ("pusher", "Pusher", "realtime", ["pusher"], ["pusher", "pusher-js"], False),
    # HTTP / API styles
    ("axios", "Axios", "http", ["axios"], ["axios"], False),
    ("requests", "Requests", "http", ["requests library", "python requests"], ["requests"], False),
    ("httpx", "HTTPX", "http", ["httpx"], ["httpx"], False),
    ("graphql", "GraphQL", "http", ["graphql"], ["graphene", "graphene-django", "graphql", "apollo-server", "@apollo/client", "strawberry-graphql"], False),
    ("drf", "Django REST Framework", "backend", ["django rest framework", "drf"], ["djangorestframework"], False),
    # AI services
    ("openai", "OpenAI", "ai", ["openai", "chatgpt", "gpt-4", "gpt-3.5"], ["openai"], False),
    ("ollama", "Ollama", "ai", ["ollama"], ["ollama"], False),
    ("gemini", "Google Gemini", "ai", ["gemini"], ["google-generativeai", "@google/generative-ai"], False),
    ("langchain", "LangChain", "ai", ["langchain"], ["langchain", "langchain-core"], False),
    # Maps / analytics / logging
    ("google_maps", "Google Maps", "maps", ["google maps"], ["googlemaps", "@react-google-maps/api"], False),
    ("mapbox", "Mapbox", "maps", ["mapbox"], ["mapbox-gl", "mapbox"], False),
    ("leaflet", "Leaflet", "maps", ["leaflet"], ["leaflet", "react-leaflet"], False),
    ("google_analytics", "Google Analytics", "analytics", ["google analytics"], ["react-ga", "react-ga4"], False),
    ("sentry", "Sentry", "logging", ["sentry"], ["sentry-sdk", "@sentry/react", "@sentry/node"], False),
    # Testing
    ("pytest", "pytest", "testing", ["pytest"], ["pytest", "pytest-django"], False),
    ("jest", "Jest", "testing", ["jest"], ["jest"], False),
    ("mocha", "Mocha", "testing", ["mocha"], ["mocha"], False),
    ("selenium", "Selenium", "testing", ["selenium"], ["selenium"], False),
    ("cypress", "Cypress", "testing", ["cypress"], ["cypress"], False),
    # Misc frontend libs
    ("chartjs", "Chart.js", "frontend", ["chart.js", "chartjs"], ["chart.js", "react-chartjs-2"], False),
    ("redux", "Redux", "frontend", ["redux"], ["redux", "@reduxjs/toolkit", "react-redux"], False),
]

TECHNOLOGIES = {
    key: {"key": key, "name": name, "category": cat, "aliases": aliases, "packages": packages, "ambiguous": amb}
    for key, name, cat, aliases, packages, amb in _TECH_ROWS
}

# Related terminology per category, used for contextual (secondary) matching.
CATEGORY_TERMS = {
    "payment": ["payment", "pay", "checkout", "order", "invoice", "refund", "transaction", "billing", "webhook",
                "subscription", "gateway", "charge", "signature", "amount", "currency"],
    "database": ["database", "db", "model", "migration", "query", "orm", "schema", "connection", "cursor", "sql", "engine"],
    "orm": ["model", "migration", "query", "orm", "schema", "session", "repository", "entity"],
    "css": ["css", "style", "stylesheet", "theme", "layout", "navbar", "container", "grid", "btn", "template"],
    "frontend": ["component", "render", "state", "props", "hook", "template", "view", "jsx"],
    "backend": ["route", "view", "endpoint", "controller", "middleware", "blueprint", "server", "urls", "handler"],
    "auth": ["login", "logout", "auth", "authentication", "token", "session", "user", "password", "signup",
             "register", "permission"],
    "email": ["email", "mail", "smtp", "notification", "newsletter"],
    "sms": ["sms", "otp", "phone", "notification"],
    "storage": ["upload", "storage", "bucket", "media", "file"],
    "cloud": ["deploy", "bucket", "lambda", "region", "credentials"],
    "cache": ["cache", "ttl"],
    "queue": ["task", "queue", "worker", "job", "broker", "schedule"],
    "search": ["search", "index", "query"],
    "http": ["api", "http", "client", "endpoint", "fetch"],
    "ai": ["prompt", "completion", "llm", "embedding", "chat"],
    "testing": ["test", "fixture", "mock", "assert"],
    "realtime": ["socket", "websocket", "channel", "emit"],
    "maps": ["map", "location", "geocode", "marker"],
    "analytics": ["track", "analytics"],
    "logging": ["log", "logger", "logging", "monitoring"],
}

# Requirement words that reveal a functional concept (category).
CONCEPT_KEYWORDS = {
    "payment": "payment", "payments": "payment", "checkout": "payment", "billing": "payment", "invoice": "payment",
    "refund": "payment", "subscription": "payment", "gateway": "payment",
    "database": "database", "db": "database", "storage engine": "database", "sql": "database",
    "styling": "css", "style": "css", "styles": "css", "css": "css", "theme": "css", "design": "css",
    "frontend": "frontend", "ui": "frontend", "interface": "frontend",
    "backend": "backend", "server": "backend", "api": "http", "rest": "http", "endpoint": "http",
    "login": "auth", "authentication": "auth", "authorization": "auth", "auth": "auth", "signup": "auth",
    "password": "auth", "otp": "sms",
    "email": "email", "mail": "email", "notification": "email", "notifications": "email",
    "sms": "sms", "upload": "storage", "uploads": "storage", "files": "storage", "media": "storage",
    "cache": "cache", "caching": "cache", "queue": "queue", "background": "queue", "tasks": "queue",
    "search": "search", "logging": "logging", "monitoring": "logging", "realtime": "realtime", "chat": "realtime",
    "maps": "maps", "location": "maps", "analytics": "analytics", "testing": "testing",
}

EXTERNAL_SERVICE_CATEGORIES = {"payment", "email", "sms", "storage", "cloud", "ai", "maps", "analytics", "logging", "auth"}

STOP_WORDS = set("""
a an the and or but if then else of to in on at by for from with without as is are was were be been being it its
this that these those we our you your they their i me my he she his her them use using used uses should must shall
will would can could may might need needs needed do does did done have has had having into onto over under via per
than so such also all any each every some no not only just very more most less least new old current existing
instead please make made let lets get got currently now later etc eg ie based within across between up down out
""".split())

GENERIC_WORDS = set("""
replace replacing replaced replacement migrate migrating migration migrated switch switching swap move moving
change changing changed add adding added introduce integrate integrating integration support supporting implement
implementing implementation remove removing removed drop dropping delete deleting deprecate disable enable update
upgrade upgrading convert converting system application app project service services feature features module modules
code processing process handling handle handler functionality layer existing version entire whole part provider
framework library package tool tools platform option options solution approach logic flow based full
""".split())

CHANGE_PATTERNS = [
    ("replacement", r"\b(replace|replacing|replaced|swap|swapping|switch(?:ing)?\s+(?:from|to)|migrat\w*|move\w*\s+(?:from|to)|instead\s+of|convert\w*\s+(?:from|to)|port\w*\s+to|transition\w*)\b"),
    ("removal", r"\b(remove|removing|drop|dropping|delete|deleting|deprecat\w*|disable|disabling|get rid of|eliminat\w*)\b"),
    ("addition", r"\b(add|adding|introduce|introducing|integrate|integrating|support|supporting|enable|enabling|implement|implementing|include|including|alongside|in addition)\b"),
    ("upgrade", r"\b(upgrade|upgrading|update|updating|bump)\b"),
]


@dataclass
class RequirementAnalysis:
    old_text: str
    new_text: str
    change_type: str = "modification"
    keywords_old: list = field(default_factory=list)
    keywords_new: list = field(default_factory=list)
    technologies: list = field(default_factory=list)  # dicts incl. role: removed | added | retained
    concepts: list = field(default_factory=list)
    primary_terms: list = field(default_factory=list)
    secondary_terms: list = field(default_factory=list)
    target_packages: list = field(default_factory=list)
    new_packages: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def removed(self):
        return [t for t in self.technologies if t["role"] == "removed"]

    @property
    def added(self):
        return [t for t in self.technologies if t["role"] == "added"]

    @property
    def retained(self):
        return [t for t in self.technologies if t["role"] == "retained"]

    @property
    def target_technologies(self):
        return [t for t in self.technologies if t.get("target")]

    @property
    def categories(self):
        cats = {t["category"] for t in self.technologies}
        cats |= set(self.concepts)
        return sorted(cats)

    def to_dict(self):
        return {
            "change_type": self.change_type,
            "keywords_old": self.keywords_old,
            "keywords_new": self.keywords_new,
            "technologies": self.technologies,
            "concepts": self.concepts,
            "primary_terms": self.primary_terms,
            "secondary_terms": self.secondary_terms,
            "target_packages": self.target_packages,
            "new_packages": self.new_packages,
            "notes": self.notes,
        }


def normalize_text(text):
    text = (text or "").replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", text).strip()


def tokenize(text):
    return re.findall(r"[a-z0-9][a-z0-9.+#-]*[a-z0-9+#]|[a-z0-9]", text.lower())


def extract_keywords(text):
    seen = []
    for tok in tokenize(text):
        tok = tok.strip(".-")
        if len(tok) < 2 or tok in STOP_WORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.append(tok)
    return seen


def _alias_spans(alias, original_text, ambiguous):
    pattern = r"(?<![a-z0-9])" + r"[\s_-]*".join(re.escape(p) for p in alias.split()) + r"(?![a-z0-9])"
    spans = []
    for m in re.finditer(pattern, original_text, re.I):
        if ambiguous:
            found = original_text[m.start():m.end()]
            following = original_text[m.end():m.end() + 4].lower()
            if not (found[:1].isupper() or following.startswith((".js", "js"))):
                continue
        spans.append((m.start(), m.end()))
    return spans


def _alias_in_text(alias, original_text, ambiguous):
    return bool(_alias_spans(alias, original_text, ambiguous))


def detect_technologies(text, extra_technologies=None):
    """Return (technology keys mentioned in ``text`` in order of appearance, catalogue)."""
    catalogue = dict(TECHNOLOGIES)
    catalogue.update(extra_technologies or {})
    spans = {}
    for key, tech in catalogue.items():
        found = []
        for alias in tech["aliases"]:
            found += _alias_spans(alias, text, tech["ambiguous"])
        if found:
            spans[key] = found
    # Drop a technology whose every mention lies inside a longer mention of another
    # (e.g. "Firebase" inside "Firebase Auth").
    result = []
    for key, own in spans.items():
        others = [sp for k, v in spans.items() if k != key for sp in v]
        shadowed = all(any(o[0] <= s[0] and s[1] <= o[1] and (o[1] - o[0]) > (s[1] - s[0]) for o in others) for s in own)
        if not shadowed:
            result.append((min(s[0] for s in own), key))
    return [k for _, k in sorted(result)], catalogue


def _explicit_roles(new_text, catalogue, keys):
    """Find 'replace X with Y', 'from X to Y', 'X instead of Y', 'remove X' patterns."""
    removed, added = set(), set()
    low = new_text.lower()

    def keys_in(fragment):
        return [k for k in keys if any(_alias_in_text(a, fragment, False) for a in catalogue[k]["aliases"])]

    for m in re.finditer(r"\b(?:replace|replacing|swap|swapping|switch|switching|migrate|migrating|move|moving|convert|converting|port|porting|transition)\b(.*?)\b(?:with|by|to|for|into)\b(.*?)(?:[.;,]|$)", low):
        before, after = m.group(1), m.group(2)
        removed.update(keys_in(before.replace("from", " ")))
        added.update(keys_in(after))
    for m in re.finditer(r"\bfrom\b(.*?)\bto\b(.*?)(?:[.;,]|$)", low):
        removed.update(keys_in(m.group(1)))
        added.update(keys_in(m.group(2)))
    for m in re.finditer(r"(.*?)\binstead of\b(.*?)(?:[.;,]|$)", low):
        added.update(keys_in(m.group(1)))
        removed.update(keys_in(m.group(2)))
    for m in re.finditer(r"\b(?:remove|removing|drop|dropping|delete|deprecate|get rid of|eliminate)\b(.*?)(?:[.;,]|\band\b|$)", low):
        removed.update(keys_in(m.group(1)))
    return removed - added, added


def analyze_requirements(old_text, new_text, repository_packages=None):
    """Analyse an old/new requirement pair.

    ``repository_packages`` is an optional iterable of dependency names found in
    the repository; requirement words matching them become technologies.
    """
    old_text = normalize_text(old_text)
    new_text = normalize_text(new_text)
    result = RequirementAnalysis(old_text=old_text, new_text=new_text)
    result.keywords_old = extract_keywords(old_text)
    result.keywords_new = extract_keywords(new_text)

    # Repository-aware technology detection for names not in the dictionary.
    extra = {}
    known_aliases = {a for t in TECHNOLOGIES.values() for a in t["aliases"]}
    repo_packages = {p.lower(): p for p in (repository_packages or [])}
    for word in set(result.keywords_old + result.keywords_new):
        if len(word) < 3 or word in GENERIC_WORDS or word in known_aliases or word in CONCEPT_KEYWORDS:
            continue
        matches = [orig for low, orig in repo_packages.items() if low == word or re.split(r"[-/:@._]+", low).count(word)]
        if matches:
            extra[f"dep:{word}"] = {
                "key": f"dep:{word}", "name": word, "category": "dependency", "aliases": [word],
                "packages": sorted(set(matches))[:10], "ambiguous": False,
            }

    old_keys, catalogue = detect_technologies(old_text, extra)
    new_keys, _ = detect_technologies(new_text, extra)
    all_keys = list(dict.fromkeys(old_keys + new_keys))

    combined = f"{old_text} || {new_text}".lower()
    change_type = "modification"
    for name, pattern in CHANGE_PATTERNS:
        if re.search(pattern, new_text.lower()):
            change_type = name
            break

    explicit_removed, explicit_added = _explicit_roles(new_text, catalogue, all_keys)
    roles = {}
    for k in all_keys:
        in_old, in_new = k in old_keys, k in new_keys
        if k in explicit_removed:
            roles[k] = "removed"
        elif k in explicit_added:
            roles[k] = "added"
        elif in_old and not in_new:
            roles[k] = "removed" if change_type in ("replacement", "removal") or new_keys else "retained"
        elif in_new and not in_old:
            roles[k] = "added"
        else:
            roles[k] = "retained"
    if change_type == "modification" and any(r == "removed" for r in roles.values()) and any(r == "added" for r in roles.values()):
        change_type = "replacement"

    removed_keys = [k for k in all_keys if roles[k] == "removed"]
    retained_keys = [k for k in all_keys if roles[k] == "retained"]
    if removed_keys:
        targets = set(removed_keys)
        if change_type in ("modification", "upgrade"):
            targets |= set(retained_keys)
    else:
        targets = set(retained_keys)

    for k in all_keys:
        t = catalogue[k]
        result.technologies.append(
            {"key": k, "name": t["name"], "category": t["category"], "role": roles[k], "target": k in targets,
             "aliases": t["aliases"], "packages": t["packages"]}
        )

    # Functional concepts
    concepts = []
    for word in result.keywords_old + result.keywords_new:
        cat = CONCEPT_KEYWORDS.get(word)
        if cat and cat not in concepts:
            concepts.append(cat)
    for t in result.technologies:
        if t["category"] in CATEGORY_TERMS and t["category"] not in concepts:
            concepts.append(t["category"])
    result.concepts = concepts

    # Search terms
    primary = []
    for t in result.technologies:
        if t["target"]:
            primary += [a for a in t["aliases"] if len(a) >= 2]
            result.target_packages += t["packages"] or []
        elif t["role"] == "added":
            result.new_packages += t["packages"] or []
    meaningful = [
        w for w in dict.fromkeys(result.keywords_old + result.keywords_new)
        if w not in GENERIC_WORDS and len(w) >= 3 and not any(w in t["aliases"] for t in result.technologies)
    ]
    secondary = []
    if not primary:
        # No target technology: the requirement's own meaningful words become primary terms.
        added_aliases = {a for t in result.added for a in t["aliases"]}
        primary = [w for w in meaningful if w not in CONCEPT_KEYWORDS and w not in added_aliases][:8]
        if not primary:
            primary = [w for w in meaningful if w not in added_aliases][:6]
    else:
        secondary += [w for w in meaningful if w in CONCEPT_KEYWORDS or w in {x for v in CATEGORY_TERMS.values() for x in v}]
    for cat in concepts:
        secondary += CATEGORY_TERMS.get(cat, [])
    result.primary_terms = list(dict.fromkeys(primary))
    result.secondary_terms = [s for s in dict.fromkeys(secondary) if s not in result.primary_terms][:30]
    result.target_packages = list(dict.fromkeys(result.target_packages))
    result.new_packages = list(dict.fromkeys(result.new_packages))
    result.change_type = change_type

    if not result.technologies:
        result.notes.append(
            "No known technology names were recognised; the analysis relies on requirement keywords and functional concepts."
        )
    if extra:
        result.notes.append(
            "Recognised from repository dependencies: " + ", ".join(sorted(e["name"] for e in extra.values())) + "."
        )
    if combined.count("||") and old_text.lower() == new_text.lower():
        result.notes.append("Old and new requirements are identical.")
    return result


def build_term_pattern(term):
    """Regex matching ``term`` as a whole identifier part (snake_case/camelCase aware), plural tolerant."""
    words = [p for p in re.split(r"[\s]+", term.lower()) if p]
    if not words:
        return re.compile(r"(?!x)x")
    last = words[-1]
    suffix = r"(?:s|es)?"
    if len(last) > 4 and last.endswith("ies"):
        last, suffix = last[:-3], r"(?:y|ies)"
    elif len(last) > 3 and last.endswith("s") and not last.endswith(("ss", "us", "is")):
        last = last[:-1]
    parts = [re.escape(p) for p in words[:-1]] + [re.escape(last)]
    body = r"[\s_\-.]*".join(parts)
    return re.compile(r"(?<![a-z0-9])" + body + suffix + r"(?![a-z0-9])")


def identifier_text(content):
    """Lower-case text where camelCase boundaries become underscores (``processPayment`` -> ``process_payment``)."""
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", content).lower()
