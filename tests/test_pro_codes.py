"""NeoOS Pro 인증(리딤 코드) 시스템 검사: /api/pro · /ai Pro 패널 · /admin 코드 발급/목록/폐기.

정적 검사(파일 내용·마크업)와 node 로 /api/pro 핸들러를 실제 실행하는 동작 검사(fetch 는 가짜)를 섞었다.
외부 결제·계좌·PG 없이 코드만으로 paid(Pro) 등급을 열고, 사용 횟수·만료·중복 사용·폐기를 막는지 본다.
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
API = ROOT / "api"
DOCS_API = DOCS / "api"
HARNESS = ROOT / "tests" / "js" / "api_harness.mjs"
MIGRATION = ROOT / "supabase" / "migrations" / "20261204_plans_usage_billing.sql"

FUNCTIONS = ("chat.js", "health.js", "billing.js", "instances.js", "pro.js")
LIB = ("plans.js", "ai.js", "http.js", "supabase.js", "pro.js")


def read(path):
    return Path(path).read_text(encoding="utf-8")


def node_binary():
    for name in ("node", "nodejs"):
        found = shutil.which(name)
        if found:
            return found
    local = Path.home() / ".local" / "bin" / "node"
    if local.exists():
        return str(local)
    return None


NODE = node_binary()


class ProFilesTests(unittest.TestCase):
    def test_every_serverless_function_parses(self):
        if not NODE:
            self.skipTest("node is not installed")
        for path in list(API.glob("*.js")) + list(API.glob("_lib/*.js")):
            result = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, "%s: %s" % (path.name, result.stderr))

    def test_api_and_docs_api_are_the_same_files(self):
        for name in FUNCTIONS:
            self.assertEqual(
                read(API / name), read(DOCS_API / name),
                "%s / %s 가 다르다 — tools/sync-docs-api.sh 를 실행해라" % (name, name)
            )
        for name in LIB:
            self.assertEqual(
                read(API / "_lib" / name), read(DOCS_API / "_lib" / name),
                "_lib/%s 가 다르다 — tools/sync-docs-api.sh 를 실행해라" % name
            )

    def test_sync_script_covers_pro(self):
        script = read(ROOT / "tools" / "sync-docs-api.sh")
        self.assertIn("api/pro.js", script)
        self.assertIn("cp api/_lib/*.js docs/api/_lib/", script)

    def test_pro_api_has_no_payment_account_or_pg_code(self):
        source = read(API / "pro.js")
        for forbidden in ("PAYMENT_CHECKOUT_URL", "계좌번호", "bank_account", "sendMoney"):
            self.assertNotIn(forbidden, source)
        self.assertNotIn("sb_secret", source)
        self.assertIn("verifyUser", source)
        self.assertIn("admins", source)
        # 관리자 확인 없이 issue/list/revoke 가 실행되지 않는다.
        for fn in ("handleIssue", "handleList", "handleRevoke"):
            block = source.split("async function " + fn)[1].split("\nasync function ")[0]
            self.assertIn("requireAdmin(req, res)", block, fn)

    def test_migration_enforces_uses_expiry_and_duplicates(self):
        sql = read(MIGRATION).lower()
        body = sql.split("create or replace function public.redeem_code")[1].split("$$;")[0]
        self.assertIn("not v_code.active", body)
        self.assertIn("v_code.expires_at <= now()", body)
        self.assertIn("v_code.used_count >= v_code.max_uses", body)
        self.assertIn("redeem_redemptions", body)
        self.assertIn("update public.redeem_codes set used_count = used_count + 1", body)
        self.assertIn("public.grant_paid", body)


class ProUiTests(unittest.TestCase):
    def test_ai_page_has_pro_panel_with_plan_comparison(self):
        html = read(DOCS / "ai" / "index.html")
        for element_id in ("proPanel", "proForm", "proCode", "proRedeemBtn", "proStatus", "proMsg"):
            self.assertIn('id="%s"' % element_id, html, element_id)
        self.assertIn("Pro 인증 코드", html)
        # Free 주간 40회 vs Pro 5시간 60회 · 일 200회 · 주간 600회 안내
        self.assertIn("Free · 0원", html)
        self.assertIn("주간 40회", html)
        self.assertIn("5시간 60회 · 일 200회 · 주간 600회", html)
        # 등록은 실제 /api/pro 로 간다 (가짜 토글 아님)
        self.assertIn("PRO_API = '/api/pro'", html)
        self.assertIn("action: 'redeem'", html)
        self.assertIn("/api/billing", html)
        self.assertNotIn("fakeUpgrade", html)

    def test_ai_page_keeps_existing_proxy_and_has_no_secret(self):
        html = read(DOCS / "ai" / "index.html")
        self.assertIn("var API = {health: '/api/health', chat: '/api/chat'};", html)
        self.assertNotIn("sb_secret", html)
        self.assertNotIn("SUPABASE_SERVICE_ROLE_KEY=", html)

    def test_admin_page_has_code_issue_list_and_revoke(self):
        html = read(DOCS / "admin" / "index.html")
        main = html.split('id="adminMain"')[1]
        for element_id in (
            "proBadge", "proDays", "proTickets", "proMaxUses", "proExpires", "proNote",
            "proCustomCode", "proIssueBtn", "proRefresh", "proMsg", "proEmpty", "proTable", "proBody"
        ):
            self.assertIn('id="%s"' % element_id, main, element_id)
        self.assertIn("Pro 인증 코드", main)
        self.assertIn("PRO_API = '/api/pro'", html)
        self.assertIn("action: 'issue'", html)
        self.assertIn("action: 'list'", html)
        self.assertIn("action: 'revoke'", html)
        self.assertIn("data-pro-revoke=", html)
        # 기존 관리자 인증 체계(public.admins)는 그대로다.
        self.assertIn("client.from('admins').select('user_id')", html)
        self.assertNotIn("sb_secret", html)


class ProHandlerTests(unittest.TestCase):
    """api/pro.js 를 node 로 실행한다 (fetch 는 하네스가 가짜로 대신한다)."""

    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise unittest.SkipTest("node is not installed")
        cls.tmp = Path(tempfile.mkdtemp(prefix="neoos-pro-"))
        for name in ("pro.js", "billing.js", "chat.js", "health.js", "instances.js"):
            shutil.copy(API / name, cls.tmp / name)
        shutil.copytree(API / "_lib", cls.tmp / "_lib")
        shutil.copy(HARNESS, cls.tmp / "api_harness.mjs")
        (cls.tmp / "package.json").write_text('{"type":"module"}', encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_handler(self, scenario):
        result = subprocess.run(
            [NODE, str(self.tmp / "api_harness.mjs"), json.dumps(scenario)],
            capture_output=True, text=True, cwd=str(self.tmp), timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return json.loads(result.stdout)

    def post(self, body, headers=None, env=None, responses=None):
        return self.run_handler({
            "fn": "pro", "method": "POST", "url": "/api/pro", "body": body,
            "headers": headers or {}, "env": env or {}, "responses": responses or []
        })

    AUTH = {"authorization": "Bearer jwt"}
    DB = {"SUPABASE_SERVICE_ROLE_KEY": "s"}
    USER = {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1", "email": "a@b.c"}}
    ADMIN = {"match": "rest/v1/admins", "status": 200, "json": [{"user_id": "u1"}]}

    # ── GET /api/pro ─────────────────────────────────────────────
    def test_catalog_lists_free_and_pro_limits_without_secrets(self):
        out = self.run_handler({"fn": "pro", "method": "GET", "url": "/api/pro"})
        self.assertEqual(out["status"], 200)
        body = out["body"]
        self.assertTrue(body["ok"])
        self.assertEqual(body["code_engine"], "preview")
        self.assertEqual(body["payment"], "code-only")
        self.assertEqual(body["plans"]["free"]["limits"], {"window_5h": 0, "daily": 0, "weekly": 40})
        self.assertEqual(body["plans"]["pro"]["limits"], {"window_5h": 60, "daily": 200, "weekly": 600})
        self.assertNotIn("s", json.dumps(body["code_engine"]))
        self.assertEqual(out["calls"], [])

    def test_catalog_reports_supabase_engine_when_service_key_is_set(self):
        out = self.run_handler({"fn": "pro", "method": "GET", "url": "/api/pro", "env": dict(self.DB, NEOOS_PRO_CODES="NEOOS-PRO-AAAA-BBBB")})
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["code_engine"], "supabase")
        self.assertEqual(out["body"]["env_codes"], 1)
        self.assertNotIn("SUPABASE_SERVICE_ROLE_KEY", json.dumps(out["body"]))

    # ── redeem ───────────────────────────────────────────────────
    def test_redeem_requires_code_and_login(self):
        out = self.post({"action": "redeem"}, env=self.DB)
        self.assertEqual(out["status"], 400)
        self.assertEqual(out["body"]["error"], "code_required")

        out = self.post({"action": "redeem", "code": "X" * 65}, env=self.DB)
        self.assertEqual(out["status"], 400)
        self.assertEqual(out["body"]["error"], "code_too_long")

        out = self.post({"action": "redeem", "code": "NEOOS-PRO-AAAA-BBBB"}, env=self.DB)
        self.assertEqual(out["status"], 401)
        self.assertEqual(out["body"]["error"], "unauthorized")
        self.assertEqual(out["calls"], [])

    def test_redeem_without_supabase_is_a_clean_503(self):
        out = self.post({"action": "redeem", "code": "NEOOS-PRO-AAAA-BBBB"}, headers=self.AUTH, responses=[self.USER])
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "pro_not_configured")
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY", out["body"]["missing"])

    def test_redeem_env_code_grants_paid_with_days_and_tickets(self):
        out = self.post(
            {"action": "redeem", "code": "  neoos-pro-test  "}, headers=self.AUTH,
            env=dict(self.DB, NEOOS_PRO_CODES="NEOOS-PRO-TEST:45:2"),
            responses=[self.USER, {"match": "rpc/grant_paid", "status": 200, "json": {
                "ok": True, "plan": "paid", "days": 45, "reset_tickets": 2,
                "plan_expires_at": "2099-01-01T00:00:00+00:00"}}],
        )
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["plan"], "paid")
        self.assertEqual(out["body"]["code_source"], "env")
        call = [c for c in out["calls"] if "grant_paid" in c["url"]][0]
        sent = json.loads(call["body"])
        self.assertEqual(sent["p_user_id"], "u1")
        self.assertEqual(sent["p_days"], 45)
        self.assertEqual(sent["p_reset_tickets"], 2)
        self.assertEqual(sent["p_external_id"], "env:neoos-pro-test")

    def test_redeem_also_accepts_legacy_redeem_env_code_once_per_account(self):
        responses = [
            self.USER,
            {"match": "rpc/grant_paid", "status": 200, "json": {"ok": True, "already_redeemed": True, "plan": "paid"}},
        ]
        out = self.post(
            {"action": "redeem", "code": "NEOOS-BETA-2026"}, headers=self.AUTH,
            env=dict(self.DB, NEOOS_REDEEM_CODES="NEOOS-BETA-2026:30:3"), responses=responses,
        )
        self.assertEqual(out["status"], 409)
        self.assertEqual(out["body"]["error"], "already_redeemed")

    def test_redeem_db_code_success_calls_redeem_code_rpc(self):
        out = self.post(
            {"action": "redeem", "code": "neoos-pro-abcd-efgh"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rpc/redeem_code", "status": 200, "json": {
                "ok": True, "plan": "paid", "days": 30, "reset_tickets": 1, "code": "NEOOS-PRO-ABCD-EFGH",
                "plan_expires_at": "2099-01-01T00:00:00+00:00"}}],
        )
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["ok"], True)
        self.assertEqual(out["body"]["plan"], "paid")
        self.assertEqual(out["body"]["code_source"], "supabase")
        sent = json.loads([c for c in out["calls"] if "rpc/redeem_code" in c["url"]][0]["body"])
        self.assertEqual(sent, {"p_user_id": "u1", "p_code": "NEOOS-PRO-ABCD-EFGH"})

    def test_redeem_db_code_refusals_are_mapped(self):
        cases = {
            "invalid_code": 404,
            "expired": 409,
            "exhausted": 409,
            "inactive": 409,
            "already_redeemed": 409,
        }
        for reason, expected in cases.items():
            with self.subTest(reason=reason):
                out = self.post(
                    {"action": "redeem", "code": "SOMECODE"}, headers=self.AUTH, env=self.DB,
                    responses=[self.USER, {"match": "rpc/redeem_code", "status": 200, "json": {"ok": False, "error": reason}}],
                )
                self.assertEqual(out["status"], expected, reason)
                if reason == "invalid_code":
                    self.assertEqual(out["body"]["error"], "invalid_code")
                elif reason == "already_redeemed":
                    self.assertEqual(out["body"]["error"], "already_redeemed")
                else:
                    self.assertEqual(out["body"]["error"], "code_unavailable")
                    self.assertEqual(out["body"]["reason"], reason)

    def test_redeem_duplicate_use_is_blocked_per_account(self):
        # 같은 코드를 두 번째로 넣으면 SQL(redeem_redemptions)이 already_redeemed 로 거절한다.
        out = self.post(
            {"action": "redeem", "code": "NEOOS-PRO-ONCE-0001"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rpc/redeem_code", "status": 200, "json": {"ok": False, "error": "already_redeemed"}}],
        )
        self.assertEqual(out["status"], 409)
        self.assertEqual(out["body"]["error"], "already_redeemed")
        self.assertIn("이미 사용한 코드", out["body"]["message"])

    def test_redeem_when_function_is_missing_explains_the_migration(self):
        out = self.post(
            {"action": "redeem", "code": "SOMECODE"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rpc/redeem_code", "status": 404, "json": {"code": "PGRST202", "message": "not found"}}],
        )
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "pro_table_missing")

    # ── issue (관리자) ────────────────────────────────────────────
    def test_issue_needs_login_admin_and_storage(self):
        out = self.post({"action": "issue"}, env=self.DB)
        self.assertEqual(out["status"], 401)

        out = self.post({"action": "issue"}, headers=self.AUTH, responses=[self.USER])
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "pro_not_configured")

        out = self.post(
            {"action": "issue"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rest/v1/admins", "status": 200, "json": []}],
        )
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["body"]["error"], "admin_required")

        out = self.post(
            {"action": "issue"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rest/v1/admins", "status": 500, "json": {"message": "boom"}}],
        )
        self.assertEqual(out["status"], 502)
        self.assertEqual(out["body"]["error"], "admin_check_failed")
        self.assertFalse(any("rest/v1/redeem_codes" in c["url"] for c in out["calls"]))

    def test_admin_issues_a_code_and_it_is_stored_active(self):
        inserted = {"code": "NEOOS-PRO-TEAM-2026", "plan": "paid", "days": 90, "reset_tickets": 3,
                    "max_uses": 5, "active": True, "used_count": 0, "note": "베타"}
        out = self.post(
            {"action": "issue", "code": "neoos-pro-team-2026", "days": 90, "reset_tickets": 3,
             "max_uses": 5, "note": "베타"},
            headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN, {"match": "rest/v1/redeem_codes", "status": 201, "json": [inserted]}],
        )
        self.assertEqual(out["status"], 201, out["body"])
        self.assertTrue(out["body"]["ok"])
        self.assertEqual(out["body"]["code"]["code"], "NEOOS-PRO-TEAM-2026")
        self.assertEqual(out["body"]["code"]["status"], "active")
        write = [c for c in out["calls"] if "rest/v1/redeem_codes" in c["url"]][0]
        self.assertEqual(write["method"], "POST")
        sent = json.loads(write["body"])
        self.assertEqual(sent["code"], "NEOOS-PRO-TEAM-2026")
        self.assertEqual(sent["plan"], "paid")
        self.assertEqual(sent["days"], 90)
        self.assertEqual(sent["reset_tickets"], 3)
        self.assertEqual(sent["max_uses"], 5)
        self.assertTrue(sent["active"])
        self.assertEqual(sent["note"], "베타")

    def test_issue_generates_a_random_code_when_none_is_given(self):
        out = self.post(
            {"action": "issue"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN, {"match": "rest/v1/redeem_codes", "status": 201, "json": []}],
        )
        self.assertEqual(out["status"], 201, out["body"])
        code = out["body"]["code"]["code"]
        self.assertRegex(code, r"^NEOOS-PRO-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
        sent = json.loads([c for c in out["calls"] if "rest/v1/redeem_codes" in c["url"]][0]["body"])
        self.assertEqual(sent["days"], 30)
        self.assertEqual(sent["reset_tickets"], 1)
        self.assertEqual(sent["max_uses"], 1)
        self.assertIsNone(sent["expires_at"])
        self.assertTrue(sent["active"])

    def test_issue_rejects_bad_input_before_touching_the_table(self):
        cases = [
            ({"days": 0}, "bad_days"),
            ({"days": 5000}, "bad_days"),
            ({"days": 1.5}, "bad_days"),
            ({"reset_tickets": -1}, "bad_reset_tickets"),
            ({"reset_tickets": 101}, "bad_reset_tickets"),
            ({"max_uses": 0}, "bad_max_uses"),
            ({"expires_at": "2000-01-01T00:00:00Z"}, "bad_expires_at"),
            ({"expires_at": "not-a-date"}, "bad_expires_at"),
            ({"note": "x" * 201}, "bad_note"),
            ({"code": "bad code!"}, "bad_code"),
            ({"code": "ab"}, "bad_code"),
        ]
        for patch, error in cases:
            with self.subTest(patch=patch, error=error):
                body = {"action": "issue"}
                body.update(patch)
                out = self.post(body, headers=self.AUTH, env=self.DB, responses=[self.USER, self.ADMIN])
                self.assertEqual(out["status"], 400, patch)
                self.assertEqual(out["body"]["error"], error, patch)
                self.assertFalse(any("rest/v1/redeem_codes" in c["url"] for c in out["calls"]))

    def test_issue_accepts_a_future_expiry_and_stores_iso(self):
        out = self.post(
            {"action": "issue", "expires_at": "2099-12-31T14:59:59.000Z"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN, {"match": "rest/v1/redeem_codes", "status": 201, "json": []}],
        )
        self.assertEqual(out["status"], 201, out["body"])
        sent = json.loads([c for c in out["calls"] if "rest/v1/redeem_codes" in c["url"]][0]["body"])
        self.assertEqual(sent["expires_at"], "2099-12-31T14:59:59.000Z")

    def test_issue_duplicate_code_is_409(self):
        out = self.post(
            {"action": "issue", "code": "NEOOS-PRO-DUPE-0001"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN,
                       {"match": "rest/v1/redeem_codes", "status": 409, "json": {"code": "23505", "message": "duplicate key"}}],
        )
        self.assertEqual(out["status"], 409)
        self.assertEqual(out["body"]["error"], "code_exists")

    def test_issue_without_the_table_points_to_the_migration(self):
        out = self.post(
            {"action": "issue"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN,
                       {"match": "rest/v1/redeem_codes", "status": 404, "json": {"code": "42P01", "message": "relation does not exist"}}],
        )
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "pro_table_missing")

    # ── list (관리자) ─────────────────────────────────────────────
    def test_list_shows_codes_with_computed_status(self):
        rows = [
            {"code": "A1", "days": 30, "reset_tickets": 1, "max_uses": 2, "used_count": 1, "active": True,
             "expires_at": "2099-01-01T00:00:00+00:00", "note": "ok", "created_at": "2026-12-18T00:00:00Z"},
            {"code": "B2", "days": 30, "reset_tickets": 0, "max_uses": 1, "used_count": 0, "active": False,
             "expires_at": None, "note": None, "created_at": "2026-12-17T00:00:00Z"},
            {"code": "C3", "days": 30, "reset_tickets": 0, "max_uses": 1, "used_count": 0, "active": True,
             "expires_at": "2000-01-01T00:00:00+00:00", "note": None, "created_at": "2026-12-16T00:00:00Z"},
            {"code": "D4", "days": 30, "reset_tickets": 0, "max_uses": 1, "used_count": 1, "active": True,
             "expires_at": None, "note": None, "created_at": "2026-12-15T00:00:00Z"},
        ]
        out = self.post(
            {"action": "list"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN, {"match": "rest/v1/redeem_codes", "status": 200, "json": rows}],
        )
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["count"], 4)
        statuses = [row["status"] for row in out["body"]["codes"]]
        self.assertEqual(statuses, ["active", "revoked", "expired", "exhausted"])

    def test_list_is_admin_only(self):
        out = self.post(
            {"action": "list"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rest/v1/admins", "status": 200, "json": []}],
        )
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["body"]["error"], "admin_required")
        self.assertFalse(any("rest/v1/redeem_codes" in c["url"] for c in out["calls"]))

    # ── revoke (관리자) ───────────────────────────────────────────
    def test_revoke_deactivates_an_active_code(self):
        row = {"code": "NEOOS-PRO-REVK-0001", "days": 30, "reset_tickets": 1, "max_uses": 1, "used_count": 0,
               "active": True, "expires_at": None, "note": None, "created_at": "2026-12-18T00:00:00Z"}
        out = self.post(
            {"action": "revoke", "code": "neoos-pro-revk-0001"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN,
                       {"match": "rest/v1/redeem_codes", "status": 200, "json": [row]}],
        )
        self.assertEqual(out["status"], 200, out["body"])
        self.assertTrue(out["body"]["revoked"])
        self.assertEqual(out["body"]["code"]["status"], "revoked")
        self.assertFalse(out["body"]["code"]["active"])
        write = [c for c in out["calls"] if "rest/v1/redeem_codes" in c["url"]][-1]
        self.assertEqual(write["method"], "PATCH")
        self.assertEqual(json.loads(write["body"]), {"active": False})
        self.assertIn("code=eq.NEOOS-PRO-REVK-0001", write["url"])
        # 대소문자 구분 없이 먼저 찾는다 (ilike)
        self.assertIn("ilike.NEOOS-PRO-REVK-0001", out["calls"][-2]["url"])

    def test_revoke_missing_code_is_404(self):
        out = self.post(
            {"action": "revoke", "code": "NOPE-0000"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN, {"match": "rest/v1/redeem_codes", "status": 200, "json": []}],
        )
        self.assertEqual(out["status"], 404)
        self.assertEqual(out["body"]["error"], "code_not_found")

    def test_revoke_already_revoked_code_is_idempotent_without_patch(self):
        row = {"code": "NEOOS-PRO-REVK-0002", "days": 30, "reset_tickets": 1, "max_uses": 1, "used_count": 0,
               "active": False, "expires_at": None, "note": None, "created_at": "2026-12-18T00:00:00Z"}
        out = self.post(
            {"action": "revoke", "code": "NEOOS-PRO-REVK-0002"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, self.ADMIN, {"match": "rest/v1/redeem_codes", "status": 200, "json": [row]}],
        )
        self.assertEqual(out["status"], 200)
        self.assertTrue(out["body"]["already_revoked"])
        self.assertEqual(out["body"]["code"]["status"], "revoked")
        self.assertFalse(any(c["method"] == "PATCH" for c in out["calls"]))

    def test_revoke_requires_admin(self):
        out = self.post(
            {"action": "revoke", "code": "X"}, headers=self.AUTH, env=self.DB,
            responses=[self.USER, {"match": "rest/v1/admins", "status": 200, "json": []}],
        )
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["body"]["error"], "admin_required")
        out = self.post({"action": "revoke", "code": "X"}, env=self.DB)
        self.assertEqual(out["status"], 401)
        out = self.post({"action": "revoke", "code": "X"}, headers=self.AUTH, responses=[self.USER])
        self.assertEqual(out["status"], 503)

    # ── 공통 ─────────────────────────────────────────────────────
    def test_unknown_action_and_methods(self):
        out = self.post({"action": "grant_money"}, headers=self.AUTH, env=self.DB)
        self.assertEqual(out["status"], 400)
        self.assertEqual(out["body"]["error"], "unknown_action")

        out = self.run_handler({"fn": "pro", "method": "DELETE", "url": "/api/pro"})
        self.assertEqual(out["status"], 405)

        out = self.run_handler({"fn": "pro", "method": "GET", "url": "/api/pro", "headers": {"origin": "https://evil.example"}})
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["body"]["error"], "CORS_ORIGIN_BLOCKED")


class ProLibTests(unittest.TestCase):
    """순수 함수(코드 생성·환경변수 파싱·상태 판단)를 node 로 직접 확인."""

    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise unittest.SkipTest("node is not installed")
        cls.tmp = Path(tempfile.mkdtemp(prefix="neoos-pro-lib-"))
        shutil.copytree(API / "_lib", cls.tmp / "_lib")
        (cls.tmp / "package.json").write_text('{"type":"module"}', encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_lib(self, script):
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".mjs", dir=str(self.tmp), delete=False) as handle:
            handle.write(script)
            path = handle.name
        result = subprocess.run([NODE, path], capture_output=True, text=True, cwd=str(self.tmp), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return json.loads(result.stdout)

    def test_generate_code_format_uniqueness_and_alphabet(self):
        out = self.run_lib(
            "import { generateProCode } from './_lib/pro.js';\n"
            "const codes = new Set();\n"
            "for (let i = 0; i < 200; i += 1) codes.add(generateProCode());\n"
            "console.log(JSON.stringify({ sample: generateProCode(), unique: codes.size }));\n"
        )
        self.assertEqual(out["unique"], 200)
        self.assertRegex(out["sample"], r"^NEOOS-PRO-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
        self.assertNotIn("O", out["sample"].split("-", 2)[2])
        self.assertNotIn("I", out["sample"].split("-", 2)[2])

    def test_env_code_parser_and_status_helper(self):
        out = self.run_lib(
            "import { parseEnvProCodes, codeStatus, normalizeCode, validateIssueInput } from './_lib/pro.js';\n"
            "const map = parseEnvProCodes('NEOOS-PRO-AB12-CD34:30:2, betapass:90, SOLO');\n"
            "const parsed = Object.fromEntries(map);\n"
            "const now = Date.parse('2026-12-18T00:00:00Z');\n"
            "const result = {\n"
            "  keys: Object.keys(parsed).sort(),\n"
            "  beta: parsed['betapass'],\n"
            "  solo: parsed['solo'],\n"
            "  norm: normalizeCode('  neoos-pro-x  '),\n"
            "  statuses: [\n"
            "    codeStatus({active: true, max_uses: 1, used_count: 0, expires_at: null}, now),\n"
            "    codeStatus({active: false}, now),\n"
            "    codeStatus({active: true, expires_at: '2026-12-17T00:00:00Z'}, now),\n"
            "    codeStatus({active: true, max_uses: 2, used_count: 2}, now)\n"
            "  ],\n"
            "  defaults: validateIssueInput({}, now).value,\n"
            "  bad: validateIssueInput({days: -3}, now)\n"
            "};\n"
            "console.log(JSON.stringify(result));\n"
        )
        self.assertEqual(out["keys"], ["betapass", "neoos-pro-ab12-cd34", "solo"])
        self.assertEqual(out["beta"], {"code": "BETAPASS", "days": 90, "reset_tickets": 1})
        self.assertEqual(out["solo"], {"code": "SOLO", "days": 30, "reset_tickets": 1})
        self.assertEqual(out["norm"], "NEOOS-PRO-X")
        self.assertEqual(out["statuses"], ["active", "revoked", "expired", "exhausted"])
        self.assertEqual(out["defaults"], {"code": "", "days": 30, "reset_tickets": 1, "max_uses": 1, "expires_at": None, "note": ""})
        self.assertFalse(out["bad"]["ok"])
        self.assertEqual(out["bad"]["error"], "bad_days")


if __name__ == "__main__":
    unittest.main()
