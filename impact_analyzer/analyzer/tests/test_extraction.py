"""Scenarios 7-12: language parsing, manifests and import relationships."""
from django.test import SimpleTestCase

from analyzer.services.code_extractor import extract_javascript, extract_python
from analyzer.services.dependency_analyzer import (
    parse_package_json, parse_pom_xml, parse_pyproject, parse_requirements_txt,
)

from .helpers import RepoTestCase, analyse_tree


class PythonExtractionTests(SimpleTestCase):
    def test_ast_extracts_imports_classes_functions_routes(self):
        code = (
            "import os\nimport razorpay as rp\nfrom .models import Order\nfrom flask import Blueprint\n"
            "bp = Blueprint('x', __name__)\n\n@bp.route('/api/pay', methods=['POST'])\ndef pay():\n    return rp.Client()\n\n"
            "class PaymentService:\n    def charge(self):\n        requests.post('/api/charge')\n"
        )
        info = extract_python("app/payment.py", code)
        self.assertEqual(info.parser, "ast")
        modules = {i.module for i in info.imports}
        self.assertTrue({"os", "razorpay", "models", "flask"} <= modules or {"os", "razorpay", "flask"} <= modules)
        self.assertIn("PaymentService", info.classes)
        self.assertIn("pay", info.functions)
        self.assertIn("/api/pay", info.routes)
        rel = [i for i in info.imports if i.level == 1]
        self.assertTrue(rel, "relative import level must be recorded")

    def test_syntax_error_falls_back_to_patterns(self):
        info = extract_python("broken.py", "import stripe\ndef broken(:\n")
        self.assertEqual(info.parser, "ast-fallback")
        self.assertIn("stripe", {i.module for i in info.imports})
        self.assertTrue(info.parse_error)


class JavaScriptExtractionTests(SimpleTestCase):
    def test_javascript_imports_requires_and_api_calls(self):
        code = (
            "import React from 'react';\nimport { pay } from './api/payments';\nconst axios = require('axios');\n"
            "// import ignored from 'commented-out';\nconst Lazy = () => import('./Lazy');\n"
            "export function Checkout() { fetch('/api/orders', { method: 'POST' }); axios.get('/api/orders/1'); }\n"
            "class Cart {}\napp.post('/api/checkout', handler);\n"
        )
        info = extract_javascript("src/checkout.jsx", code)
        modules = {i.module for i in info.imports}
        self.assertTrue({"react", "./api/payments", "axios", "./Lazy"} <= modules)
        self.assertNotIn("commented-out", modules)
        self.assertIn("Checkout", info.functions)
        self.assertIn("Cart", info.classes)
        urls = {c.url for c in info.api_calls}
        self.assertTrue({"/api/orders", "/api/orders/1"} <= urls)
        self.assertIn("/api/checkout", info.routes)

    def test_typescript_type_imports_and_exports(self):
        code = (
            "import type { User } from './types';\nimport Stripe from 'stripe';\nexport * from './utils';\n"
            "export const createSession = async (u: User): Promise<string> => { return ''; };\n"
            "export class PaymentGateway implements Gateway {}\n"
        )
        info = extract_javascript("src/pay.ts", code, "TypeScript")
        modules = {i.module for i in info.imports}
        self.assertTrue({"./types", "stripe", "./utils"} <= modules)
        self.assertIn("PaymentGateway", info.classes)
        self.assertIn("createSession", info.functions)


class ManifestTests(SimpleTestCase):
    def test_requirements_txt(self):
        deps = parse_requirements_txt("Django>=5.0\nrazorpay==1.4.2  # payments\n-r base.txt\n# comment\nrequests[socks]~=2.31\n")
        self.assertEqual([(n, v) for n, v, _ in deps], [("Django", ">=5.0"), ("razorpay", "==1.4.2"), ("requests", "~=2.31")])

    def test_package_json(self):
        deps = parse_package_json('{"dependencies": {"react": "^18"}, "devDependencies": {"jest": "^29"}}')
        self.assertIn(("react", "^18", False), deps)
        self.assertIn(("jest", "^29", True), deps)
        self.assertEqual(parse_package_json("{not json"), [])

    def test_pyproject_and_pom(self):
        names = {d[0] for d in parse_pyproject('[project]\ndependencies = ["fastapi>=0.1", "stripe"]\n')}
        self.assertTrue({"fastapi", "stripe"} <= names)
        pom = ("<project><dependencies><dependency><groupId>com.stripe</groupId><artifactId>stripe-java</artifactId>"
               "<version>24.0.0</version></dependency></dependencies></project>")
        self.assertIn("com.stripe:stripe-java", {d[0] for d in parse_pom_xml(pom)})


class RelationshipTests(RepoTestCase):
    def test_internal_import_relationships_python_and_js(self):
        root = self.repo({
            "app/__init__.py": "",
            "app/payment.py": "import stripe\n",
            "app/orders.py": "from .payment import charge\nfrom app import payment\n",
            "web/src/api.ts": "export const x = 1;\n",
            "web/src/App.tsx": "import { x } from './api';\nimport './styles.css';\n",
            "web/src/styles.css": "@import './base.css';\n",
            "web/src/base.css": "body{}\n",
            "requirements.txt": "stripe==8.0\n",
        })
        scan, infos, graph = analyse_tree(root)
        edges = {(e.source, e.target) for e in graph.internal_edges}
        self.assertIn(("app/orders.py", "app/payment.py"), edges)
        self.assertIn(("web/src/App.tsx", "web/src/api.ts"), edges)
        self.assertIn(("web/src/App.tsx", "web/src/styles.css"), edges)
        self.assertIn(("web/src/styles.css", "web/src/base.css"), edges)
        stripe = next(r for r in graph.dependencies.values() if r.name == "stripe")
        self.assertTrue(stripe.declared and stripe.imported)
        self.assertIn("app/payment.py", stripe.used_in)

    def test_inferred_api_relationship(self):
        root = self.repo({
            "server/routes.py": "from flask import Flask\napp = Flask(__name__)\n@app.route('/api/orders/<int:id>')\ndef order(id):\n    pass\n",
            "client/app.js": "fetch('/api/orders/42');\n",
        })
        _, _, graph = analyse_tree(root)
        inferred = [e for e in graph.internal_edges if e.detection_type == "inferred"]
        self.assertTrue(any(e.source == "client/app.js" and e.target == "server/routes.py" for e in inferred))
