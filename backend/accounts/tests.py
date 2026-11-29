import base64
from datetime import timedelta
import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from reference.models import City
from routing.tests import POSITIONS, fake_matrix

from . import services, tokens
from .models import Profile, SearchHistory
from .tokens import TokenError

KEY = "unit-test-key"
PASSWORD = "Tr0ub4dor&horse"
PIXEL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


def b64(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


class TokenTests(SimpleTestCase):
    def test_roundtrip(self):
        token = tokens.make_token(7, "access", 3, 60, key=KEY)
        payload = tokens.decode(token, "access", key=KEY)
        self.assertEqual((payload["sub"], payload["type"], payload["ver"]), ("7", "access", 3))

    def test_standard_jwt_structure(self):
        header, payload, signature = tokens.make_token(1, "access", 0, 60, key=KEY).split(".")
        self.assertEqual(len(signature), 43)  # HMAC-SHA256 в base64url без «=»
        self.assertEqual(json.loads(base64.urlsafe_b64decode(header + "==")), {"alg": "HS256", "typ": "JWT"})

    def test_expired(self):
        token = tokens.make_token(1, "access", 0, 60, key=KEY, now=1000)
        with self.assertRaisesMessage(TokenError, "истёк"):
            tokens.decode(token, key=KEY, now=1061)
        tokens.decode(token, key=KEY, now=1059)

    def test_wrong_key_and_tampered_payload(self):
        token = tokens.make_token(1, "access", 0, 60, key=KEY)
        with self.assertRaises(TokenError):
            tokens.decode(token, key="other", )
        header, _, signature = token.split(".")
        forged = ".".join([header, b64({"sub": "2", "type": "access", "ver": 0, "exp": 9999999999}), signature])
        with self.assertRaises(TokenError):
            tokens.decode(forged, key=KEY)

    def test_alg_none_rejected(self):
        forged = b64({"alg": "none", "typ": "JWT"}) + "." + b64({"sub": "1", "type": "access", "exp": 9999999999}) + "."
        with self.assertRaises(TokenError):
            tokens.decode(forged, key=KEY)

    def test_wrong_type(self):
        refresh = tokens.make_token(1, "refresh", 0, 60, key=KEY)
        with self.assertRaisesMessage(TokenError, "другого типа"):
            tokens.decode(refresh, "access", key=KEY)

    def test_garbage(self):
        for bad in ["", "abc", "a.b", "a.b.c", None, "....", "%%%.%%%.%%%"]:
            with self.assertRaises(TokenError, msg=bad):
                tokens.decode(bad, key=KEY)


class AuthApiTestCase(TestCase):
    def setUp(self):
        cache.clear()  # счётчики ограничения частоты живут в кэше

    def post(self, path, body=None, token=None):
        extra = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return self.client.post(path, body or {}, content_type="application/json", **extra)

    def request(self, method, path, body=None, token=None):
        extra = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        kwargs = {"data": json.dumps(body), "content_type": "application/json"} if body is not None else {}
        return getattr(self.client, method)(path, **kwargs, **extra)

    def register(self, email="anna@example.com", password=PASSWORD, **extra):
        return self.post("/api/auth/register/", {"email": email, "password": password, **extra})

    def login_tokens(self, email="anna@example.com"):
        self.register(email)
        return self.post("/api/auth/login/", {"email": email, "password": PASSWORD}).json()


class RegisterLoginTests(AuthApiTestCase):
    def test_register_returns_tokens_and_user(self):
        resp = self.register(first_name="Анна")
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual({"access", "refresh", "token_type", "expires_in", "user"}, set(data))
        self.assertEqual(data["user"]["email"], "anna@example.com")
        self.assertEqual(data["user"]["first_name"], "Анна")
        self.assertNotIn("password", json.dumps(data))
        self.assertTrue(Profile.objects.filter(user__email="anna@example.com").exists())

    def test_email_is_case_insensitive_and_unique(self):
        self.register("Anna@Example.com")
        resp = self.register("anna@example.COM")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("email", resp.json()["fields"])

    def test_weak_password_rejected(self):
        for password in ["short1", "12345678", "password"]:
            resp = self.register(password=password)
            self.assertEqual(resp.status_code, 400, password)
            self.assertIn("password", resp.json()["fields"])

    def test_invalid_email(self):
        resp = self.register(email="not-an-email")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("email", resp.json()["fields"])

    def test_login_ok_and_wrong_password(self):
        self.register()
        ok = self.post("/api/auth/login/", {"email": "ANNA@example.com", "password": PASSWORD})
        self.assertEqual(ok.status_code, 200)
        bad = self.post("/api/auth/login/", {"email": "anna@example.com", "password": "wrong-password"})
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(bad.json()["error"], "Неверный email или пароль.")
        unknown = self.post("/api/auth/login/", {"email": "nobody@example.com", "password": PASSWORD})
        self.assertEqual(unknown.json(), bad.json())  # не раскрываем, есть ли такой email

    def test_password_is_hashed(self):
        self.register()
        from django.contrib.auth import get_user_model
        self.assertTrue(get_user_model().objects.get(email="anna@example.com").password.startswith(("pbkdf2_", "argon2", "bcrypt")))

    @override_settings(REST_FRAMEWORK={
        "DEFAULT_THROTTLE_RATES": {"auth": "3/min"}, "UNAUTHENTICATED_USER": None,
        "EXCEPTION_HANDLER": "accounts.exceptions.api_exception_handler",
    })
    def test_login_is_throttled(self):
        codes = [self.post("/api/auth/login/", {"email": "a@example.com", "password": "x"}).status_code for _ in range(5)]
        self.assertEqual(codes[:3], [401, 401, 401])
        self.assertEqual(codes[3], 429)


class TokenFlowTests(AuthApiTestCase):
    def test_protected_endpoint_requires_token(self):
        resp = self.client.get("/api/profile/")
        self.assertEqual(resp.status_code, 401)
        self.assertIn("error", resp.json())
        self.assertTrue(resp.has_header("WWW-Authenticate"))

    def test_access_token_works_and_garbage_does_not(self):
        data = self.login_tokens()
        ok = self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + data["access"])
        self.assertEqual(ok.status_code, 200)
        for header in ["Bearer garbage", "Token " + data["access"], "Bearer"]:
            self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION=header).status_code, 401, header)

    def test_refresh_token_cannot_be_used_as_access(self):
        data = self.login_tokens()
        resp = self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + data["refresh"])
        self.assertEqual(resp.status_code, 401)

    def test_refresh_gives_working_access(self):
        data = self.login_tokens()
        resp = self.post("/api/auth/refresh/", {"refresh": data["refresh"]})
        self.assertEqual(resp.status_code, 200)
        new = resp.json()
        self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + new["access"]).status_code, 200)

    def test_access_token_cannot_be_used_to_refresh(self):
        data = self.login_tokens()
        self.assertEqual(self.post("/api/auth/refresh/", {"refresh": data["access"]}).status_code, 401)

    def test_expired_access_token(self):
        data = self.login_tokens()
        with override_settings(JWT_ACCESS_TTL=-10):
            token = services.issue_tokens(services.User.objects.get(email="anna@example.com"))["access"]
        self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + token).status_code, 401)
        self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + data["access"]).status_code, 200)

    def test_logout_revokes_access_and_refresh(self):
        data = self.login_tokens()
        self.assertEqual(self.post("/api/auth/logout/", token=data["access"]).status_code, 204)
        self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + data["access"]).status_code, 401)
        self.assertEqual(self.post("/api/auth/refresh/", {"refresh": data["refresh"]}).status_code, 401)
        # повторный вход работает
        again = self.post("/api/auth/login/", {"email": "anna@example.com", "password": PASSWORD})
        self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + again.json()["access"]).status_code, 200)

    def test_inactive_user_token_rejected(self):
        data = self.login_tokens()
        services.User.objects.update(is_active=False)
        self.assertEqual(self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + data["access"]).status_code, 401)


class ProfileTests(AuthApiTestCase):
    def setUp(self):
        super().setUp()
        self.tokens = self.login_tokens()
        self.token = self.tokens["access"]

    def test_get_profile(self):
        data = self.client.get("/api/profile/", HTTP_AUTHORIZATION="Bearer " + self.token).json()
        self.assertEqual(data["email"], "anna@example.com")
        self.assertEqual((data["saved_count"], data["history_count"]), (0, 0))

    def test_patch_profile(self):
        resp = self.request("patch", "/api/profile/", {"first_name": "Анна", "last_name": "Иванова",
                                                       "phone": "+7 (900) 123-45-67", "home_city": "Москва"}, self.token)
        self.assertEqual(resp.status_code, 200)
        data = self.request("get", "/api/profile/", token=self.token).json()
        self.assertEqual((data["first_name"], data["last_name"], data["home_city"]), ("Анна", "Иванова", "Москва"))

    def test_partial_patch_keeps_other_fields(self):
        self.request("patch", "/api/profile/", {"home_city": "Казань", "first_name": "Анна"}, self.token)
        self.request("patch", "/api/profile/", {"first_name": "Аня"}, self.token)
        data = self.request("get", "/api/profile/", token=self.token).json()
        self.assertEqual((data["first_name"], data["home_city"]), ("Аня", "Казань"))

    def test_email_cannot_be_changed_via_profile(self):
        self.request("patch", "/api/profile/", {"email": "evil@example.com"}, self.token)
        self.assertEqual(self.request("get", "/api/profile/", token=self.token).json()["email"], "anna@example.com")

    def test_avatar_upload_and_remove(self):
        self.assertEqual(self.request("patch", "/api/profile/", {"avatar": PIXEL}, self.token).json()["avatar"], PIXEL)
        self.assertEqual(self.request("patch", "/api/profile/", {"avatar": ""}, self.token).json()["avatar"], "")

    def test_avatar_must_be_image_data_url(self):
        for bad in ["http://evil.example/x.png", "data:text/html;base64,PHNjcmlwdD4=", "data:image/svg+xml;base64,AAAA",
                    'data:image/png;base64,AAAA"onerror="x']:
            resp = self.request("patch", "/api/profile/", {"avatar": bad}, self.token)
            self.assertEqual(resp.status_code, 400, bad)
            self.assertIn("avatar", resp.json()["fields"])

    def test_avatar_too_large(self):
        big = "data:image/png;base64," + "A" * 400_001
        self.assertEqual(self.request("patch", "/api/profile/", {"avatar": big}, self.token).status_code, 400)

    def test_phone_validation(self):
        self.assertEqual(self.request("patch", "/api/profile/", {"phone": "<script>"}, self.token).status_code, 400)

    def test_change_password(self):
        new = "Another-Passw0rd!"
        resp = self.request("post", "/api/profile/password/", {"old_password": PASSWORD, "new_password": new}, self.token)
        self.assertEqual(resp.status_code, 200)
        fresh = resp.json()
        # старые токены мертвы, новая пара работает, вход по новому паролю возможен
        self.assertEqual(self.request("get", "/api/profile/", token=self.token).status_code, 401)
        self.assertEqual(self.request("get", "/api/profile/", token=fresh["access"]).status_code, 200)
        self.assertEqual(self.post("/api/auth/login/", {"email": "anna@example.com", "password": new}).status_code, 200)
        self.assertEqual(self.post("/api/auth/login/", {"email": "anna@example.com", "password": PASSWORD}).status_code, 401)

    def test_change_password_wrong_old_or_weak_new(self):
        wrong = self.request("post", "/api/profile/password/", {"old_password": "nope", "new_password": "Another-Passw0rd!"}, self.token)
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("old_password", wrong.json()["fields"])
        weak = self.request("post", "/api/profile/password/", {"old_password": PASSWORD, "new_password": "123"}, self.token)
        self.assertIn("new_password", weak.json()["fields"])


STATE = {"from": "Москва", "finish": "Санкт-Петербург", "stops": [{"city": "Сочи", "days": 3}], "d1": "20.12.2026", "d2": "27.12.2026"}


class SavedRoutesTests(AuthApiTestCase):
    def setUp(self):
        super().setUp()
        self.token = self.login_tokens()["access"]
        self.other = self.login_tokens("boris@example.com")["access"]

    def save(self, key="abcdef0123456789", token=None, **extra):
        body = {"key": key, "title": "Москва → СПб", "state": STATE, "summary": {"variant": "opt", "price": 12000}, **extra}
        return self.request("post", "/api/saved-routes/", body, token or self.token)

    def test_save_list_delete(self):
        created = self.save()
        self.assertEqual(created.status_code, 201)
        item = created.json()
        listing = self.request("get", "/api/saved-routes/", token=self.token).json()["results"]
        self.assertEqual([i["id"] for i in listing], [item["id"]])
        self.assertEqual(listing[0]["state"], STATE)
        self.assertEqual(self.request("delete", f"/api/saved-routes/{item['id']}/", token=self.token).status_code, 204)
        self.assertEqual(self.request("get", "/api/saved-routes/", token=self.token).json()["results"], [])

    def test_save_is_idempotent_by_key(self):
        first, second = self.save(), self.save()
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(len(self.request("get", "/api/saved-routes/", token=self.token).json()["results"]), 1)

    def test_users_are_isolated(self):
        item = self.save().json()
        self.assertEqual(self.request("get", "/api/saved-routes/", token=self.other).json()["results"], [])
        self.assertEqual(self.request("delete", f"/api/saved-routes/{item['id']}/", token=self.other).status_code, 404)
        self.assertEqual(len(self.request("get", "/api/saved-routes/", token=self.token).json()["results"]), 1)
        # тот же key у другого пользователя — отдельная запись
        self.assertEqual(self.save(token=self.other).status_code, 201)

    def test_requires_auth(self):
        self.assertEqual(self.client.get("/api/saved-routes/").status_code, 401)
        self.assertEqual(self.post("/api/saved-routes/", {"key": "abcdef01", "state": STATE}).status_code, 401)

    def test_validation(self):
        self.assertEqual(self.save(key="NOT HEX!").status_code, 400)
        self.assertEqual(self.save(state={"from": "x"}).status_code, 400)
        self.assertEqual(self.save(state="text").status_code, 400)
        huge = {**STATE, "stops": [{"city": "Город" * 300, "days": 1}] * 10}
        self.assertEqual(self.save(state=huge).status_code, 400)

    def test_count_in_profile(self):
        self.save()
        self.assertEqual(self.request("get", "/api/profile/", token=self.token).json()["saved_count"], 1)


@override_settings(GROUND_MOCK=False)
class HistoryTests(AuthApiTestCase):
    @classmethod
    def setUpTestData(cls):
        for i, code in enumerate(POSITIONS):
            City.objects.create(name=f"Город {code}", iata=code, country_code="RU", lat=50 + i, lon=30 + i * 3)

    def setUp(self):
        super().setUp()
        self.token = self.login_tokens()["access"]
        self.start = (timezone.localdate() + timedelta(days=10)).isoformat()

    def calc(self, stops=("CCC", "BBB"), token="default"):
        token = self.token if token == "default" else token
        body = {"origin": "AAA", "destination": "EEE", "start_date": self.start,
                "stops": [{"city": c, "days": 2} for c in stops]}
        with patch("routing.services.avia.get_matrix", side_effect=fake_matrix):
            return self.request("post", "/api/calculate-route/", body, token)

    def history(self):
        return self.request("get", "/api/history/", token=self.token).json()["results"]

    def test_calculation_is_recorded_for_logged_in_user(self):
        self.assertEqual(self.calc().status_code, 200)
        item = self.history()[0]
        self.assertEqual(item["state"]["from"], "Город AAA")
        self.assertEqual([s["city"] for s in item["state"]["stops"]], ["Город CCC", "Город BBB"])
        self.assertEqual(item["state"]["d1"], (timezone.localdate() + timedelta(days=10)).strftime("%d.%m.%Y"))
        self.assertIn("opt_price", item["summary"])
        self.assertEqual(self.request("get", "/api/profile/", token=self.token).json()["history_count"], 1)

    def test_anonymous_calculation_still_works_and_is_not_recorded(self):
        self.assertEqual(self.calc(token=None).status_code, 200)
        self.assertEqual(self.history(), [])

    def test_bad_token_does_not_break_calculation(self):
        self.assertEqual(self.calc(token="garbage").status_code, 200)

    def test_same_search_twice_makes_one_entry(self):
        self.calc(); self.calc()
        self.assertEqual(len(self.history()), 1)
        self.calc(stops=("BBB", "CCC"))
        self.assertEqual(len(self.history()), 2)

    def test_failed_calculation_is_not_recorded(self):
        self.calc(stops=("BBB", "BBB"))
        self.assertEqual(self.history(), [])

    @override_settings(ACCOUNTS_HISTORY_LIMIT=2)
    def test_history_is_capped(self):
        for stops in [("BBB",), ("CCC",), ("DDD",)]:
            self.calc(stops)
        self.assertEqual(len(self.history()), 2)
        self.assertEqual(SearchHistory.objects.count(), 2)

    def test_delete_one_and_clear(self):
        self.calc(("BBB",)); self.calc(("CCC",))
        first = self.history()[0]["id"]
        self.assertEqual(self.request("delete", f"/api/history/{first}/", token=self.token).status_code, 204)
        self.assertEqual(self.request("delete", f"/api/history/{first}/", token=self.token).status_code, 404)
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(self.request("delete", "/api/history/", token=self.token).status_code, 204)
        self.assertEqual(self.history(), [])

    def test_history_is_private(self):
        self.calc()
        other = self.login_tokens("boris@example.com")["access"]
        self.assertEqual(self.request("get", "/api/history/", token=other).json()["results"], [])
