from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from analyzer.models import Analysis, ContactMessage


class PublicPagesTests(TestCase):
    def test_public_pages_and_navbar_for_visitors(self):
        for name in ("home", "about", "contact", "login", "signup"):
            self.assertEqual(self.client.get(reverse(f"analyzer:{name}")).status_code, 200, name)
        page = self.client.get(reverse("analyzer:home"))
        for text in ("Home", "About", "Contact Us", "Login", "Sign up"):
            self.assertContains(page, text)
        self.assertNotContains(page, reverse("analyzer:history"))
        self.assertNotContains(page, reverse("analyzer:settings"))

    def test_developer_pages_require_login(self):
        for url in (reverse("analyzer:new_analysis"), reverse("analyzer:history"), reverse("analyzer:settings"),
                    reverse("analyzer:result", args=[1]), reverse("analyzer:status", args=[1])):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertTrue(resp["Location"].startswith(reverse("analyzer:login")), url)

    def test_contact_form_saves_message(self):
        resp = self.client.post(reverse("analyzer:contact"), {"name": "Asha", "email": "asha@example.com",
                                                              "subject": "Question", "message": "How is risk calculated?"}, follow=True)
        self.assertContains(resp, "Thank you")
        self.assertEqual(ContactMessage.objects.count(), 1)
        resp = self.client.post(reverse("analyzer:contact"), {"name": "", "email": "bad", "subject": "", "message": "hi"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ContactMessage.objects.count(), 1)


class AuthFlowTests(TestCase):
    def test_signup_logs_in_and_shows_developer_navbar(self):
        resp = self.client.post(reverse("analyzer:signup"), {"username": "govind", "email": "g@example.com",
                                                             "password1": "Very-strong-pass-42", "password2": "Very-strong-pass-42"}, follow=True)
        self.assertRedirects(resp, reverse("analyzer:new_analysis"))
        for text in ("New Analysis", "History", "Settings", "Logout"):
            self.assertContains(resp, text)
        self.assertNotContains(resp, reverse("analyzer:signup") + '"')

    def test_signup_validation(self):
        User.objects.create_user("taken", "taken@example.com", "x")
        resp = self.client.post(reverse("analyzer:signup"), {"username": "new", "email": "TAKEN@example.com",
                                                             "password1": "123", "password2": "456"})
        self.assertContains(resp, "already exists")
        self.assertEqual(User.objects.count(), 1)

    def test_login_logout_and_next_redirect(self):
        User.objects.create_user("dev", "dev@example.com", "S3cure-pass-123")
        bad = self.client.post(reverse("analyzer:login"), {"username": "dev", "password": "wrong"})
        self.assertContains(bad, "Please enter a correct username and password")
        resp = self.client.post(reverse("analyzer:login") + "?next=/history/",
                                {"username": "dev", "password": "S3cure-pass-123", "next": "/history/"})
        self.assertRedirects(resp, reverse("analyzer:history"))
        self.assertEqual(self.client.get(reverse("analyzer:logout")).status_code, 405)
        self.client.post(reverse("analyzer:logout"))
        self.assertEqual(self.client.get(reverse("analyzer:history")).status_code, 302)

    def test_users_only_see_their_own_analyses(self):
        a = User.objects.create_user("a", "a@example.com", "S3cure-pass-123")
        b = User.objects.create_user("b", "b@example.com", "S3cure-pass-123")
        mine = Analysis.objects.create(user=a, repository_url="https://github.com/x/mine", old_requirement="Use MySQL db",
                                       new_requirement="Use PostgreSQL db", status="completed")
        Analysis.objects.create(user=b, repository_url="https://github.com/x/theirs", old_requirement="Use MySQL db",
                                new_requirement="Use PostgreSQL db", status="completed")
        self.client.force_login(a)
        page = self.client.get(reverse("analyzer:history"))
        self.assertContains(page, "x/mine")
        self.assertNotContains(page, "x/theirs")
        other = Analysis.objects.get(repository_url__endswith="theirs")
        self.assertEqual(self.client.get(reverse("analyzer:status", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("analyzer:delete", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("analyzer:status", args=[mine.pk])).status_code, 200)
