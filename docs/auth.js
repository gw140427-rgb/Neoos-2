/* NeoOS · Supabase 로그인 (메인 페이지와 /ai, /admin 페이지가 함께 쓰는 공용 모듈)
 *
 * 로그인 방식 (2026-12-03 최종 연결):
 *   1) GitHub OAuth — signInWithOAuth({ provider: 'github' })
 *   2) 이메일 매직링크 — signInWithOtp({ email }) → 메일의 링크를 누르면 로그인
 * 구글 로그인은 Google Cloud Console 접근 제한(감독 계정) 때문에 보류 중이라
 * 버튼을 넣지 않았다. 나중에 켜게 되면 signInWithOAuth provider만 추가하면 된다.
 *
 * 아래 상수는 Supabase 프로젝트 값으로 채워져 있다.
 * publishable(anon) 키는 브라우저에 공개되는 용도의 키라 코드에 넣어도 된다.
 * 반대로 service_role 키는 절대 여기에 넣지 말 것 — 그건 박스 서버 전용이다.
 *
 * 세션은 supabase-js가 localStorage에 보관하므로 새로고침해도 로그인이 유지되고,
 * OAuth·매직링크 콜백(주소 뒤 토큰)도 detectSessionInUrl 기본값으로 자동 처리된다.
 *
 * 이메일 로그인 폼은 이 모듈이 [data-neo-auth] 영역 안에 동적으로 만들어 붙인다
 * (페이지마다 폼 마크업을 복사하지 않기 위해서).
 */
(function () {
  'use strict';

  /* ===== 설정: Supabase 프로젝트 값 ===== */
  var SUPABASE_URL = 'https://tqsppgvcudzpyqviikbg.supabase.co';
  var SUPABASE_ANON_KEY = 'sb_publishable_T4BL6XgVWiKKZm0DFqIQAw_eIPQBuNz';
  /* ===================================== */

  var SUPABASE_JS_CDN = 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/dist/umd/supabase.min.js';

  var configured = Boolean(SUPABASE_URL && SUPABASE_ANON_KEY);
  var client = null;
  var session = null;
  var listeners = [];
  var emailOpen = {}; // box별 이메일 폼 열림 상태

  function notify() {
    listeners.forEach(function (fn) {
      try { fn(session); } catch (e) { /* 리스너 오류가 로그인 UI를 막지 않게 */ }
    });
  }

  function boxes() {
    return Array.prototype.slice.call(document.querySelectorAll('[data-neo-auth]'));
  }

  function parts(box) {
    return {
      login: box.querySelector('[data-neo-auth-login]'),
      logout: box.querySelector('[data-neo-auth-logout]'),
      user: box.querySelector('[data-neo-auth-user]'),
      banned: box.querySelector('[data-neo-auth-banned]'),
      emailToggle: box.querySelector('[data-neo-auth-email-toggle]'),
      emailForm: box.querySelector('[data-neo-auth-email-form]'),
      emailInput: box.querySelector('[data-neo-auth-email-input]'),
      emailMsg: box.querySelector('[data-neo-auth-email-msg]')
    };
  }

  function displayName(user) {
    if (!user) return '';
    var meta = user.user_metadata || {};
    return meta.full_name || meta.name || meta.user_name || meta.preferred_username || user.email || '로그인됨';
  }

  function isBannedNow(profile) {
    if (!profile) return false;
    if (profile.banned_forever) return true;
    if (profile.banned_until && new Date(profile.banned_until).getTime() > Date.now()) return true;
    return false;
  }

  /* 이메일 로그인 폼용 최소 스타일 (페이지 CSS와 충돌하지 않게 접두사 neoauth-) */
  function injectStyle() {
    if (document.getElementById('neoauth-style')) return;
    var style = document.createElement('style');
    style.id = 'neoauth-style';
    style.textContent =
      '.neoauth-mail{display:flex;align-items:center;gap:6px;flex-wrap:wrap;width:100%;margin-top:2px}' +
      '.neoauth-mail[hidden]{display:none}' +
      '.neoauth-mail input{font:inherit;font-size:.8rem;color:var(--text,#edf5ff);border:1px solid var(--line,#243a55);background:#0a0e1bcc;padding:8px 12px;border-radius:999px;min-width:180px}' +
      '.neoauth-mailmsg{font-size:.76rem;color:var(--muted,#9db0c9)}' +
      '.neoauth-mailmsg[hidden]{display:none}';
    document.head.appendChild(style);
  }

  /* [data-neo-auth] 영역에 이메일 토글 버튼 + 폼이 없으면 만들어 붙인다 */
  function ensureEmailUi(box, idx) {
    if (box.querySelector('[data-neo-auth-email-toggle]')) return;
    var toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'authbtn';
    toggle.setAttribute('data-neo-auth-email-toggle', '');
    toggle.textContent = '이메일로 로그인';

    var form = document.createElement('form');
    form.className = 'neoauth-mail';
    form.setAttribute('data-neo-auth-email-form', '');
    form.hidden = true;
    form.innerHTML =
      '<input type="email" required autocomplete="email" placeholder="이메일 주소" data-neo-auth-email-input>' +
      '<button type="submit" class="authbtn">로그인 링크 받기</button>' +
      '<span class="neoauth-mailmsg" data-neo-auth-email-msg hidden></span>';

    var logout = box.querySelector('[data-neo-auth-logout]');
    if (logout) {
      box.insertBefore(toggle, logout);
      box.insertBefore(form, logout);
    } else {
      box.appendChild(toggle);
      box.appendChild(form);
    }

    toggle.addEventListener('click', function () {
      emailOpen[idx] = !emailOpen[idx];
      render();
      if (emailOpen[idx]) {
        var input = form.querySelector('[data-neo-auth-email-input]');
        if (input) input.focus();
      }
    });
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var input = form.querySelector('[data-neo-auth-email-input]');
      var msg = form.querySelector('[data-neo-auth-email-msg]');
      var email = input ? input.value.trim() : '';
      if (!email) return;
      signInWithEmail(email).then(function (res) {
        if (!msg) return;
        msg.hidden = false;
        if (res && res.error) {
          msg.textContent = '전송 실패: ' + (res.error.message || '다시 시도해 주세요');
        } else {
          msg.textContent = '로그인 링크를 메일로 보냈어요. 메일에서 링크를 눌러 주세요.';
          if (input) input.value = '';
        }
      });
    });
  }

  function render() {
    boxes().forEach(function (box, idx) {
      var p = parts(box);
      var user = session && session.user;
      if (p.login) p.login.hidden = Boolean(user);
      if (p.emailToggle) p.emailToggle.hidden = Boolean(user);
      if (p.emailForm) p.emailForm.hidden = Boolean(user) || !emailOpen[idx];
      if (p.logout) p.logout.hidden = !user;
      if (p.user) {
        p.user.hidden = !user;
        p.user.textContent = user ? displayName(user) : '';
      }
      if (p.banned) p.banned.hidden = true; // 밴 여부는 checkBan()이 따로 켠다
    });
    if (session && session.user) checkBan(session.user);
    notify();
  }

  function checkBan(user) {
    if (!client) return;
    client.from('profiles')
      .select('banned_until,banned_forever')
      .eq('id', user.id)
      .maybeSingle()
      .then(function (res) {
        if (!isBannedNow(res && res.data)) return;
        boxes().forEach(function (box) {
          var p = parts(box);
          if (p.banned) {
            p.banned.hidden = false;
            if (res.data.banned_until && !res.data.banned_forever) {
              p.banned.textContent = '이용이 정지된 계정이에요 (' +
                String(res.data.banned_until).slice(0, 10) + '까지)';
            }
          }
        });
      }, function () { /* 프로필 조회 실패는 조용히 무시 (채팅 자체는 계속 쓸 수 있게) */ });
  }

  function signIn() {
    if (!client) return;
    client.auth.signInWithOAuth({
      provider: 'github',
      options: { redirectTo: location.origin + location.pathname }
    });
  }

  function signInWithEmail(email) {
    if (!client) return Promise.resolve({ error: { message: '로그인이 아직 연결되지 않았어요' } });
    return client.auth.signInWithOtp({
      email: email,
      options: { emailRedirectTo: location.origin + location.pathname }
    });
  }

  function signOut() {
    if (!client) return;
    client.auth.signOut().then(function () {
      session = null;
      render();
    });
  }

  function wire() {
    boxes().forEach(function (box, idx) {
      ensureEmailUi(box, idx);
      var p = parts(box);
      if (p.login) p.login.addEventListener('click', signIn);
      if (p.logout) p.logout.addEventListener('click', signOut);
    });
  }

  function start() {
    if (!window.supabase || !window.supabase.createClient) return;
    client = window.supabase.createClient(SUPABASE_URL, SUPABASE_ANON_KEY);
    injectStyle();
    boxes().forEach(function (box) { box.hidden = false; });
    wire();
    client.auth.getSession().then(function (res) {
      session = (res && res.data && res.data.session) || null;
      render();
    });
    client.auth.onAuthStateChange(function (_event, next) {
      session = next || null;
      render();
    });
  }

  function loadSdk() {
    var script = document.createElement('script');
    script.src = SUPABASE_JS_CDN;
    script.onload = start;
    script.onerror = function () {
      if (window.console) console.warn('[neo-auth] supabase-js 로드 실패 — 로그인 없이 계속합니다');
    };
    document.head.appendChild(script);
  }

  /* 다른 모듈(신고하기 등)과 나중에 /ai 밴 확인을 붙일 때 쓸 공개 인터페이스 */
  window.NeoAuth = {
    configured: configured,
    getClient: function () { return client; },
    getSession: function () { return session; },
    onAuthChange: function (fn) {
      listeners.push(fn);
      try { fn(session); } catch (e) {}
      return function () {
        listeners = listeners.filter(function (f) { return f !== fn; });
      };
    },
    getAccessToken: function () {
      if (!client) return Promise.resolve(null);
      return client.auth.getSession().then(function (res) {
        var s = res && res.data && res.data.session;
        return s ? s.access_token : null;
      });
    },
    signIn: signIn,
    signInWithGithub: signIn,
    signInWithEmail: signInWithEmail,
    signOut: signOut
  };

  if (!configured) return; // 값이 채워지기 전엔 UI를 숨긴 채로 종료
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', loadSdk);
  } else {
    loadSdk();
  }
})();
