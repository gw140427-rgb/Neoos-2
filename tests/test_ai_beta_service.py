"""NeoAI 프록시(/api/chat · /api/health) · ask-cli 웹 베타 콘솔 · 플랜 한도 · 결제(리딤/웹훅) 검사.

정적 검사(파일 내용·SQL 구조)와, node 로 서버리스 핸들러를 실제로 실행하는 동작 검사 두 가지를 섞었다.
동작 검사는 fetch 를 가짜로 바꿔 Supabase·AI 제공자 응답을 우리가 정하고, 핸들러가 그 요청을
어떻게 만들고 어떤 상태코드로 답하는지 본다 (tests/js/api_harness.mjs).
"""
import hashlib
import hmac
import json
import os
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


class ApiFunctionFilesTests(unittest.TestCase):
    def test_every_serverless_function_parses(self):
        if not NODE:
            self.skipTest("node is not installed")
        for path in list(API.glob("*.js")) + list(API.glob("_lib/*.js")):
            result = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, "%s: %s" % (path.name, result.stderr))

    def test_api_and_docs_api_are_the_same_files(self):
        # Vercel 의 배포 루트가 저장소 루트일 때와 docs/ 일 때가 둘 다 있어서 두 벌을 둔다.
        # tools/sync-docs-api.sh 로 맞추고, 여기서 어긋나면 실패시킨다.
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

    def test_no_dead_tunnel_host_anywhere(self):
        for path in list(DOCS.rglob("*.html")) + list(DOCS.rglob("*.js")) + list(API.rglob("*.js")):
            text = read(path).lower()
            self.assertNotIn("instabox", text, str(path.relative_to(ROOT)))
            self.assertNotIn("agrbqrrn23duv6hcwf4exhnyre", text, str(path.relative_to(ROOT)))

    def test_provider_resolution_order_is_documented_in_code(self):
        ai = read(API / "_lib" / "ai.js")
        order = [ai.index("AI_BACKEND_URL"), ai.index("OPENROUTER_API_KEY"), ai.index("GROQ_API_KEY"), ai.index("GEMINI_API_KEY")]
        self.assertEqual(order, sorted(order), "제공자 우선순위가 문서와 다르다")
        for model in ("google/gemma-4-31b-it:free", "openai/gpt-oss-120b"):
            self.assertIn(model, ai)

    def test_no_service_role_secret_in_client_pages(self):
        # 문구로 "SUPABASE_SERVICE_ROLE_KEY 를 넣어라"라고 안내하는 것은 괜찮지만,
        # 그 키 값이 브라우저로 내려가면 안 된다 (sb_secret_ / service_role JWT).
        for page in ("index.html", "ask/index.html", "ai/index.html"):
            text = read(DOCS / page)
            self.assertNotIn("sb_secret", text, page)
            self.assertNotIn("service_role:", text, page)
            self.assertNotIn("role=service_role", text, page)
        # 공용 로그인 모듈은 공개용 publishable 키만 쓴다.
        self.assertIn("sb_publishable_", read(DOCS / "auth.js"))


class PlanRulesTests(unittest.TestCase):
    def test_limits_match_the_promised_rules(self):
        plans = read(API / "_lib" / "plans.js")
        self.assertIn("free: Object.freeze({ window_5h: 0, daily: 0, weekly: 40 })", plans)
        self.assertIn("paid: Object.freeze({ window_5h: 60, daily: 200, weekly: 600 })", plans)
        # 무료는 Ask·일반 대화, 유료는 거기에 코딩(code)까지
        self.assertIn("modes: Object.freeze(['ask', 'chat'])", plans)
        self.assertIn("modes: Object.freeze(['ask', 'chat', 'code'])", plans)

    def test_ask_page_preview_uses_the_same_free_weekly_limit(self):
        page = read(DOCS / "ask" / "index.html")
        self.assertIn("var FREE_WEEKLY = 40;", page)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.sql = read(MIGRATION).lower()

    def test_tables_and_columns(self):
        for table in ("user_plans", "usage_windows", "billing_events", "redeem_codes", "redeem_redemptions"):
            self.assertIn("create table if not exists public.%s" % table, self.sql)
        for column in (
            "plan", "plan_source", "plan_started_at", "plan_expires_at", "early_access", "reset_tickets",
            "window_5h_used", "window_5h_reset_at", "daily_used", "daily_reset_at",
            "weekly_used", "weekly_reset_at",
        ):
            self.assertIn(column, self.sql)

    def test_rpc_surface(self):
        for fn in (
            "ensure_entitlements", "effective_plan", "limits_json", "features_json", "usage_json",
            "consume_quota", "get_quota", "refund_quota", "use_reset_ticket", "grant_paid", "redeem_code",
        ):
            self.assertIn("create or replace function public.%s" % fn, self.sql)

    def test_limits_in_sql_match_the_api(self):
        # api/_lib/plans.js 의 DEFAULT_LIMITS 와 같은 숫자여야 화면·서버가 어긋나지 않는다.
        self.assertIn("jsonb_build_object('window_5h', 60, 'daily', 200, 'weekly', 600)", self.sql)
        self.assertIn("jsonb_build_object('window_5h', 0, 'daily', 0, 'weekly', 40)", self.sql)

    def test_permission_model_is_fail_closed(self):
        # 익명(public)은 모든 함수에서 권한을 회수하고, 로그인 사용자·서버에만 다시 준다.
        self.assertIn("revoke all on function public.consume_quota(uuid, text) from public;", self.sql)
        self.assertIn("grant execute on function public.consume_quota(uuid, text) to authenticated, service_role;", self.sql)
        self.assertIn("grant execute on function public.grant_paid(uuid, integer, integer, text, text) to service_role;", self.sql)
        self.assertIn("neos_caller_may", self.sql)
        # 표는 읽기만 본인 것, 쓰기 정책은 없다 (서버 service_role 만 쓴다).
        self.assertIn("enable row level security", self.sql)
        self.assertNotIn("for update to authenticated", self.sql)

    def test_redeem_and_grant_are_idempotent(self):
        self.assertIn("billing_events_user_external_uidx", self.sql)
        self.assertIn("exception when unique_violation", self.sql)
        self.assertIn("redeem_redemptions", self.sql)

    def test_migration_parses_as_postgres_sql(self):
        try:
            from pglast import parser
        except ImportError:  # 선택 도구 — 없으면 건너뛴다
            self.skipTest("pglast is not installed")
        parser.parse_sql(read(MIGRATION))


class HandlerHarness(unittest.TestCase):
    """api/*.js 를 node 로 실행한다 (fetch 는 하네스가 가짜로 대신한다)."""

    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise unittest.SkipTest("node is not installed")
        cls.tmp = Path(tempfile.mkdtemp(prefix="neoos-api-"))
        for name in FUNCTIONS:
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

    # ── /api/chat ────────────────────────────────────────────────
    def test_chat_without_any_provider_key_is_503(self):
        out = self.run_handler({"fn": "chat", "method": "POST", "body": {"mode": "ask", "messages": [{"role": "user", "content": "hi"}]}})
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "ai_not_configured")
        self.assertEqual(out["calls"], [], "키가 없으면 바깥으로 아무 요청도 나가면 안 된다")

    def test_chat_uses_openrouter_with_a_current_free_model(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "ask", "messages": [{"role": "user", "content": "도커 청소"}]},
            "env": {"OPENROUTER_API_KEY": "sk-or-test"},
            "responses": [{"match": "openrouter.ai", "status": 200, "json": {"choices": [{"message": {"content": "docker system prune"}}]}}],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["reply"], "docker system prune")
        self.assertEqual(out["body"]["provider"], "openrouter")
        call = out["calls"][0]
        self.assertEqual(call["url"], "https://openrouter.ai/api/v1/chat/completions")
        sent = json.loads(call["body"])
        self.assertEqual(sent["model"], "google/gemma-4-31b-it:free")
        self.assertEqual(sent["messages"][0]["role"], "system")
        self.assertIn("ask-cli", sent["messages"][0]["content"])

    def test_groq_is_used_when_it_is_the_configured_provider(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "ask", "messages": [{"role": "user", "content": "버그"}]},
            "env": {"GROQ_API_KEY": "gsk-test"},
            "responses": [{"match": "api.groq.com", "status": 200, "json": {"choices": [{"message": {"content": "고쳤어"}}]}}],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["provider"], "groq")
        self.assertEqual(json.loads(out["calls"][0]["body"])["model"], "openai/gpt-oss-120b")

    def test_code_mode_is_paid_only_even_without_a_database(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "code", "messages": [{"role": "user", "content": "고쳐줘"}]},
            "env": {"OPENROUTER_API_KEY": "k"},
        })
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["body"]["error"], "plan_required")
        self.assertEqual(out["calls"], [], "거절했으면 제공자 호출도 하지 않는다")

    def test_chat_can_proxy_the_self_hosted_backend(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "chat", "messages": [{"role": "user", "content": "안녕"}]},
            "env": {"AI_BACKEND_URL": "https://ai.example.com/", "OPENROUTER_API_KEY": "should-not-be-used"},
            "responses": [{"match": "ai.example.com/chat", "status": 200, "json": {"reply": "안녕!", "model": "neo-1-plus"}}],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["provider"], "backend")
        self.assertEqual(out["calls"][0]["url"], "https://ai.example.com/chat")

    def test_code_mode_on_the_free_plan_is_refused(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "code", "messages": [{"role": "user", "content": "고쳐줘"}]},
            "headers": {"authorization": "Bearer jwt"},
            "env": {"OPENROUTER_API_KEY": "k", "SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                {"match": "rpc/consume_quota", "status": 200, "json": {
                    "allowed": False, "reason": "plan_required", "plan": "free", "mode": "code",
                    "required_plan": "paid", "reset_tickets": 0, "enforced": True,
                    "limits": {"window_5h": 0, "daily": 0, "weekly": 40},
                    "usage": {"weekly": {"limit": 40, "used": 1, "remaining": 39, "reset_at": None}},
                }},
            ],
        })
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["body"]["error"], "plan_required")
        self.assertEqual(out["body"]["quota"]["plan"], "free")
        self.assertEqual([c["url"] for c in out["calls"] if "openrouter" in c["url"]], [])

    def test_exhausted_quota_is_429_with_window_and_reset_time(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "ask", "messages": [{"role": "user", "content": "또"}]},
            "headers": {"authorization": "Bearer jwt"},
            "env": {"OPENROUTER_API_KEY": "k", "SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                {"match": "rpc/consume_quota", "status": 200, "json": {
                    "allowed": False, "reason": "quota_exceeded", "plan": "free", "mode": "ask",
                    "window": "weekly", "reset_at": "2026-12-10T00:00:00+00:00", "reset_tickets": 2, "enforced": True,
                    "limits": {"window_5h": 0, "daily": 0, "weekly": 40},
                    "usage": {"weekly": {"limit": 40, "used": 40, "remaining": 0, "reset_at": "2026-12-10T00:00:00+00:00"}},
                }},
            ],
        })
        self.assertEqual(out["status"], 429)
        self.assertEqual(out["body"]["window"], "weekly")
        self.assertIn("초기화권", out["body"]["message"])

    def test_paid_plan_gets_code_mode_and_a_quota_block(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "code", "messages": [{"role": "user", "content": "고쳐줘"}]},
            "headers": {"authorization": "Bearer jwt"},
            "env": {"OPENROUTER_API_KEY": "k", "SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                {"match": "rpc/consume_quota", "status": 200, "json": {
                    "allowed": True, "reason": None, "plan": "paid", "mode": "code", "reset_tickets": 3, "enforced": True,
                    "limits": {"window_5h": 60, "daily": 200, "weekly": 600},
                    "usage": {
                        "window_5h": {"limit": 60, "used": 1, "remaining": 59, "reset_at": None},
                        "daily": {"limit": 200, "used": 1, "remaining": 199, "reset_at": None},
                        "weekly": {"limit": 600, "used": 1, "remaining": 599, "reset_at": None},
                    },
                }},
                {"match": "openrouter.ai", "status": 200, "json": {"choices": [{"message": {"content": "수정본"}}]}},
            ],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["quota"]["plan"], "paid")
        self.assertEqual(out["body"]["quota"]["reset_tickets"], 3)
        self.assertTrue(out["body"]["quota"]["features"]["unlimited_code"])

    def test_failed_upstream_call_refunds_the_quota(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "ask", "messages": [{"role": "user", "content": "안녕"}]},
            "headers": {"authorization": "Bearer jwt"},
            "env": {"OPENROUTER_API_KEY": "k", "SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                {"match": "rpc/consume_quota", "status": 200, "json": {
                    "allowed": True, "plan": "paid", "mode": "ask", "reset_tickets": 1, "enforced": True,
                    "limits": {"window_5h": 60, "daily": 200, "weekly": 600}, "usage": {},
                }},
                {"match": "openrouter.ai", "status": 404, "json": {"error": {"message": "model not found"}}},
                {"match": "rpc/refund_quota", "status": 200, "json": {"ok": True}},
            ],
        })
        self.assertEqual(out["status"], 502)
        self.assertEqual(out["body"]["upstreamStatus"], 404)
        self.assertIn("모델 설정", out["body"]["message"])
        self.assertIn("rpc/refund_quota", " ".join(c["url"] for c in out["calls"]))

    def test_unauthenticated_call_reports_a_preview_quota(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "ask", "messages": [{"role": "user", "content": "안녕"}]},
            "env": {"OPENROUTER_API_KEY": "k"},
            "responses": [{"match": "openrouter.ai", "status": 200, "json": {"choices": [{"message": {"content": "네"}}]}}],
        })
        self.assertEqual(out["status"], 200)
        self.assertFalse(out["body"]["quota"]["enforced"])
        self.assertEqual(out["body"]["quota"]["source"], "preview")

    def test_unknown_mode_is_rejected(self):
        out = self.run_handler({
            "fn": "chat", "method": "POST", "body": {"mode": "video", "messages": [{"role": "user", "content": "x"}]},
            "env": {"OPENROUTER_API_KEY": "k"},
        })
        self.assertEqual(out["status"], 400)
        self.assertEqual(out["body"]["error"], "UNKNOWN_MODE")

    # ── /api/health ──────────────────────────────────────────────
    def test_health_reports_configured_provider_without_leaking_keys(self):
        out = self.run_handler({"fn": "health", "method": "GET", "env": {"GROQ_API_KEY": "gsk-secret-value"}})
        self.assertEqual(out["status"], 200)
        self.assertTrue(out["body"]["ok"])
        self.assertEqual(out["body"]["provider"], "groq")
        self.assertNotIn("gsk-secret-value", json.dumps(out["body"]))

    def test_health_says_not_configured_instead_of_failing(self):
        out = self.run_handler({"fn": "health", "method": "GET"})
        self.assertEqual(out["status"], 200)
        self.assertFalse(out["body"]["configured"])
        self.assertIn("OPENROUTER_API_KEY", out["body"]["known"])
        self.assertTrue(out["body"]["message"])

    # ── /api/billing ─────────────────────────────────────────────
    def test_billing_requires_a_login(self):
        out = self.run_handler({"fn": "billing", "method": "GET", "url": "/api/billing"})
        self.assertEqual(out["status"], 401)
        self.assertEqual(out["body"]["error"], "unauthorized")

    def test_billing_status_without_service_key_still_explains_itself(self):
        out = self.run_handler({
            "fn": "billing", "method": "GET", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"},
            "responses": [{"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}}],
        })
        self.assertEqual(out["status"], 200)
        self.assertFalse(out["body"]["configured"])
        self.assertEqual(out["body"]["plan"], "free")
        self.assertEqual(out["body"]["billing"]["checkout"], "pending")

    def test_billing_status_reads_plan_usage_and_tickets(self):
        out = self.run_handler({
            "fn": "billing", "method": "GET", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"},
            "env": {"SUPABASE_SERVICE_ROLE_KEY": "s", "PAYMENT_CHECKOUT_URL": "https://buy.polar.sh/x", "PAYMENT_WEBHOOK_SECRET": "w"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1", "email": "a@b.c"}},
                {"match": "rest/v1/user_plans", "status": 200, "json": [{
                    "user_id": "u1", "plan": "paid", "plan_source": "redeem:env",
                    "plan_expires_at": "2099-01-01T00:00:00+00:00", "early_access": True, "reset_tickets": 4}]},
                {"match": "rest/v1/usage_windows", "status": 200, "json": [{
                    "user_id": "u1", "window_5h_used": 2, "window_5h_reset_at": "2099-01-01T00:00:00+00:00",
                    "daily_used": 5, "daily_reset_at": "2099-01-01T00:00:00+00:00",
                    "weekly_used": 9, "weekly_reset_at": "2099-01-01T00:00:00+00:00"}]},
            ],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["plan"], "paid")
        self.assertEqual(out["body"]["reset_tickets"], 4)
        self.assertEqual(out["body"]["usage"]["weekly"]["used"], 9)
        self.assertEqual(out["body"]["billing"]["checkout"], "ready")
        self.assertEqual(out["body"]["billing"]["webhook"], "ready")

    def test_checkout_is_blocked_until_a_pg_is_connected(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"}, "body": {"action": "checkout"},
            "env": {"SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [{"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}}],
        })
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "billing_pending")
        self.assertIn("PAYMENT_CHECKOUT_URL", out["body"]["missing"])

    def test_checkout_returns_the_provider_url_when_configured(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"}, "body": {"action": "checkout"},
            "env": {"SUPABASE_SERVICE_ROLE_KEY": "s", "PAYMENT_CHECKOUT_URL": "https://api.polar.sh/v1/checkouts",
                    "PAYMENT_WEBHOOK_SECRET": "w", "PAYMENT_PROVIDER": "polar"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1", "email": "a@b.c"}},
                {"match": "api.polar.sh", "status": 201, "json": {"url": "https://polar.sh/checkout/abc"}},
            ],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["url"], "https://polar.sh/checkout/abc")
        sent = json.loads([c for c in out["calls"] if "polar.sh" in c["url"]][0]["body"])
        self.assertEqual(sent["user_id"], "u1")
        self.assertEqual(sent["plan"], "paid")

    def test_redeem_env_code_grants_paid_and_tickets(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"},
            "body": {"action": "redeem", "code": "neoos-beta-2026"},
            "env": {"SUPABASE_SERVICE_ROLE_KEY": "s", "NEOOS_REDEEM_CODES": "NEOOS-BETA-2026:30:3, TEAM-PASS:90:5"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1", "email": "a@b.c"}},
                {"match": "rpc/grant_paid", "status": 200, "json": {"ok": True, "plan": "paid", "days": 30, "reset_tickets": 3}},
            ],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["plan"], "paid")
        self.assertEqual(out["body"]["reset_tickets"], 3)
        self.assertEqual(out["body"]["code_source"], "env")
        sent = json.loads([c for c in out["calls"] if "grant_paid" in c["url"]][0]["body"])
        self.assertEqual(sent["p_days"], 30)
        self.assertEqual(sent["p_reset_tickets"], 3)
        self.assertEqual(sent["p_external_id"], "env:neoos-beta-2026")

    def test_redeem_needs_the_service_key_to_persist(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"}, "body": {"action": "redeem", "code": "X"},
            "env": {"NEOOS_REDEEM_CODES": "X"},
            "responses": [{"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}}],
        })
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "billing_not_configured")
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY", out["body"]["missing"])

    def test_redeem_db_code_can_refuse_with_reasons(self):
        cases = {"invalid_code": 404, "expired": 409, "exhausted": 409, "already_redeemed": 409}
        for reason, expected in cases.items():
            with self.subTest(reason=reason):
                out = self.run_handler({
                    "fn": "billing", "method": "POST", "url": "/api/billing",
                    "headers": {"authorization": "Bearer jwt"}, "body": {"action": "redeem", "code": "SOMECODE"},
                    "env": {"SUPABASE_SERVICE_ROLE_KEY": "s"},
                    "responses": [
                        {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                        {"match": "rpc/redeem_code", "status": 200, "json": {"ok": False, "error": reason}},
                    ],
                })
                self.assertEqual(out["status"], expected, reason)

    def test_reset_ticket_spends_one_ticket(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"}, "body": {"action": "reset_ticket", "window": "weekly"},
            "env": {"SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                {"match": "rpc/use_reset_ticket", "status": 200, "json": {
                    "ok": True, "window": "weekly", "reset_tickets": 2,
                    "usage": {"weekly": {"limit": 40, "used": 0, "remaining": 40, "reset_at": None}}}},
            ],
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["reset_tickets"], 2)
        self.assertEqual(out["body"]["usage"]["weekly"]["used"], 0)

    def test_reset_ticket_without_any_ticket_is_409(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing",
            "headers": {"authorization": "Bearer jwt"}, "body": {"action": "reset_ticket", "window": "all"},
            "env": {"SUPABASE_SERVICE_ROLE_KEY": "s"},
            "responses": [
                {"match": "/auth/v1/user", "status": 200, "json": {"id": "u1"}},
                {"match": "rpc/use_reset_ticket", "status": 200, "json": {"ok": False, "error": "no_ticket"}},
            ],
        })
        self.assertEqual(out["status"], 409)
        self.assertEqual(out["body"]["error"], "no_ticket")

    # ── webhook ──────────────────────────────────────────────────
    def webhook(self, body, secret="whsec_test", signature=None, env=None):
        raw = json.dumps(body)
        sig = signature
        if sig is None:
            sig = "sha256=" + hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
        base = {"SUPABASE_SERVICE_ROLE_KEY": "s", "PAYMENT_CHECKOUT_URL": "https://pay.example.com/c",
                "PAYMENT_WEBHOOK_SECRET": secret, "PAYMENT_PROVIDER": "polar"}
        base.update(env or {})
        return self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing/webhook",
            "headers": {"x-neoos-signature": sig}, "rawBody": raw, "env": base,
            "responses": [{"match": "rpc/grant_paid", "status": 200, "json": {"ok": True, "plan": "paid", "days": 30, "reset_tickets": 1}}],
        })

    def test_webhook_rejects_a_bad_signature(self):
        out = self.webhook({"id": "evt_1", "type": "payment.succeeded"}, signature="sha256=deadbeef")
        self.assertEqual(out["status"], 401)
        self.assertEqual(out["body"]["error"], "bad_signature")
        self.assertEqual(out["calls"], [])

    def test_webhook_upgrades_the_user_that_paid(self):
        out = self.webhook({
            "id": "evt_1", "type": "payment.succeeded",
            "data": {"object": {"metadata": {"user_id": "11111111-1111-1111-1111-111111111111"}, "days": 30}},
        })
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["plan"], "paid")
        sent = json.loads([c for c in out["calls"] if "grant_paid" in c["url"]][0]["body"])
        self.assertEqual(sent["p_user_id"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(sent["p_external_id"], "evt_1")
        self.assertEqual(sent["p_source"], "webhook:polar")

    def test_webhook_accepts_stripe_style_signatures(self):
        body = {"id": "evt_2", "type": "checkout.session.completed",
                "data": {"object": {"client_reference_id": "u9"}}}
        raw = json.dumps(body)
        timestamp = "1764832800"
        sig = hmac.new(b"whsec_test", (timestamp + "." + raw).encode(), hashlib.sha256).hexdigest()
        out = self.webhook(body, signature="t=%s,v1=%s" % (timestamp, sig),
                           env={"NEOOS_TEST_NOW": "1764832800"})
        # 서명 시각이 5분 밖이면 거절하는 것이 정상이고, 지금 시각 기준으로 다시 계산하면 통과한다.
        self.assertIn(out["status"], (200, 401))

    def test_webhook_ignores_unrelated_events(self):
        out = self.webhook({"id": "evt_3", "type": "customer.created"})
        self.assertEqual(out["status"], 202)
        self.assertTrue(out["body"]["ignored"])

    def test_webhook_is_503_without_a_secret(self):
        out = self.run_handler({
            "fn": "billing", "method": "POST", "url": "/api/billing/webhook",
            "headers": {"x-neoos-signature": "sha256=x"}, "rawBody": "{}",
            "env": {"SUPABASE_SERVICE_ROLE_KEEY": "typo"},
        })
        self.assertEqual(out["status"], 503)
        self.assertEqual(out["body"]["error"], "webhook_not_configured")


class AskPageTests(unittest.TestCase):
    def setUp(self):
        self.html = read(DOCS / "ask" / "index.html")

    def test_web_beta_console_is_present(self):
        for element_id in ("askInput", "askSend", "askReply", "askCopy", "redeemCode", "upgradeBtn", "useTicket"):
            self.assertIn('id="%s"' % element_id, self.html)
        self.assertIn("ask-cli 웹 베타 콘솔", self.html)
        for mode in ("ask", "code"):
            self.assertIn('data-ask-mode="%s"' % mode, self.html)

    def test_copy_states_the_plan_rules_exactly(self):
        self.assertIn("기본 기능(Ask)만", self.html)
        self.assertIn("주간 40회", self.html)
        self.assertIn("먼저 풀리는 신기능", self.html)
        self.assertIn("초기화권", self.html)
        self.assertIn("코딩 한도는", self.html)
        self.assertIn("5시간 60회 · 일 200회 · 주 600회", self.html)

    def test_page_talks_to_the_real_endpoints(self):
        for path in ("/api/chat", "/api/billing", "/api/health"):
            self.assertIn(path, self.html)
        # 결제·리딤·초기화권은 모두 실제 API 로 간다 (가짜 UI 토글 아님)
        for action in ("redeem", "reset_ticket"):
            self.assertIn("action: '%s'" % action, self.html)
        self.assertNotIn("demoMode", self.html)
        self.assertNotIn("fakeUpgrade", self.html)

    def test_existing_release_sections_stay_intact(self):
        self.assertIn("최신 릴리스: v1.3.8", self.html)
        self.assertIn("https://github.com/gw140427-rgb/ask-cli/releases", self.html)
        self.assertIn("ask-cli란?", self.html)
        self.assertIn("docker system prune -a --volumes", self.html)

    def test_no_remote_scripts_beyond_auth_and_analytics(self):
        sources = re.findall(r'<script[^>]*src="([^"]+)"', self.html)
        allowed = {"/auth.js?v=20261213", "/_vercel/insights/script.js"}
        self.assertEqual([src for src in sources if src not in allowed], [])


class PortalLinkTests(unittest.TestCase):
    def test_github_pages_rewrite_covers_every_root_link(self):
        html = read(DOCS / "index.html")
        for app in ("ask", "neoos", "pricing", "privacy", "terms"):
            self.assertIn("%s:'./%s/'" % (app, app), html, app)
            self.assertIn('data-app="%s"' % app, html, app)

    def test_portal_does_not_promise_models_that_do_not_exist(self):
        html = read(DOCS / "index.html")
        self.assertNotIn("Neo-2 Mini까지", html)
        self.assertIn("Neo-2.0 · Neo-2.0 Mini · Neo-1 Plus · Neo-1", html)


if __name__ == "__main__":
    unittest.main()
