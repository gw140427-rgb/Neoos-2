/**
 * NeoOS 서버리스 함수 테스트 하네스 (node 로 api/*.js 를 직접 실행한다)
 *
 * 사용법: node harness.mjs '<JSON 시나리오>'
 *   시나리오: { "fn": "chat|billing|health|instances", "method": "POST", "url": "/api/chat",
 *              "headers": {...}, "body": {...}, "env": {"OPENROUTER_API_KEY": "..."},
 *              "responses": [{ "match": "openrouter.ai", "status": 200, "json": {...} }] }
 *
 * responses 의 match 는 요청 URL 에 포함된 문자열이다. match 가 맞는 첫 응답을 돌려주고,
 * 어떤 것도 맞지 않으면 599 를 돌려준다 (테스트가 조용히 통과하지 않게).
 * 결과: { status, body, headers, calls:[{url, method, body, headers}] }
 */

const scenario = JSON.parse(process.argv[2] || '{}');

process.env = Object.assign({}, {
  // 테스트 기본값: Supabase 프로젝트 주소만 있고 service 키는 없다 (미리보기 모드)
  SUPABASE_URL: 'https://tqsppgvcudzpyqviikbg.supabase.co'
}, scenario.env || {});

const calls = [];

function makeResponse(spec) {
  const text = spec.text !== undefined ? String(spec.text) : spec.json !== undefined ? JSON.stringify(spec.json) : '';
  return {
    ok: spec.status === undefined ? 200 : spec.status >= 200 && spec.status < 300,
    status: spec.status === undefined ? 200 : spec.status,
    headers: { get: () => 'application/json' },
    text: async () => text,
    json: async () => JSON.parse(text)
  };
}

globalThis.fetch = async (url, init = {}) => {
  const href = String(url);
  const entry = { url: href, method: (init.method || 'GET').toUpperCase(), body: init.body || null, headers: init.headers || {} };
  calls.push(entry);
  const list = scenario.responses || [];
  for (const spec of list) {
    if (!spec.match || href.includes(spec.match)) return makeResponse(spec);
  }
  return makeResponse({ status: 599, json: { error: 'no_stub', url: href } });
};

const handlers = {
  chat: () => import('./chat.js'),
  billing: () => import('./billing.js'),
  health: () => import('./health.js'),
  instances: () => import('./instances.js')
};

function makeRes() {
  const res = {
    statusCode: 200,
    headers: {},
    payload: undefined,
    ended: false,
    setHeader(name, value) {
      this.headers[String(name).toLowerCase()] = value;
    },
    status(code) {
      this.statusCode = code;
      return this;
    },
    json(value) {
      this.payload = value;
      return this;
    },
    send(value) {
      this.payload = value;
      return this;
    },
    end() {
      this.ended = true;
      return this;
    }
  };
  return res;
}

async function main() {
  const key = scenario.fn || 'chat';
  if (!handlers[key]) throw new Error('unknown fn ' + key);
  const mod = await handlers[key]();
  const res = makeRes();
  const req = {
    method: scenario.method || 'POST',
    url: scenario.url || ('/api/' + key),
    headers: Object.assign({ 'content-type': 'application/json' }, scenario.headers || {}),
    body: scenario.body === undefined ? '' : scenario.rawBody !== undefined ? scenario.rawBody : scenario.body
  };
  if (scenario.rawBody !== undefined) req.body = scenario.rawBody;
  await mod.default(req, res);
  process.stdout.write(JSON.stringify({ status: res.statusCode, body: res.payload, headers: res.headers, calls }));
}

main().catch((err) => {
  process.stdout.write(JSON.stringify({ error: String(err && err.stack || err), calls }));
  process.exitCode = 1;
});
