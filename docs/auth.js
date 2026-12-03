/* NeoOS · Supabase 구글 로그인 (메인 페이지와 /ai 페이지가 함께 쓰는 공용 모듈)
 *
 * 아직 Supabase 프로젝트가 없어서 아래 두 값이 비어 있다.
 * 값이 비어 있으면 로그인 UI([data-neo-auth] 영역)는 숨은 채로 두고 아무것도 하지 않는다.
 * 프로젝트를 만든 뒤에는 이 파일 위쪽 상수 두 개만 채우면 버튼이 자동으로 켜진다.
 * (anon key는 브라우저에 공개되는 용도의 키라 코드에 넣어도 된다.
 *  반대로 service_role 키는 절대 여기에 넣지 말 것 — 그건 박스 서버 전용이다.)
 *
 * 세션은 supabase-js가 localStorage에 보관하므로 새로고침해도 로그인이 유지되고,
 * OAuth 콜백(주소 뒤 #access_token=...)도 detectSessionInUrl 기본값으로 자동 처리된다.
 */
(function () {
  'use strict';

  /* ===== 설정: 프로젝트를 만들면 이 두 줄만 채우세요 ===== */
  var SUPABASE_URL = '';       // 예: 'https://abcdefghijklmnopqrst.supabase.co'
  var SUPABASE_ANON_KEY = '';  // 대시보드 Settings → API → anon public 키
  /* ==================================================== */

  var SUPABASE_JS_CDN = 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/dist/umd/supabase.min.js';

  var configured = Boolean(SUPABASE_URL && SUPABASE_ANON_KEY);
  var client = null;
  var session = null;
  var listeners = [];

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
      banned: box.querySelector('[data-neo-auth-banned]')
    };
  }

  function displayName(user) {
    if (!user) return '';
    var meta = user.user_metadata || {};
    return meta.full_name || meta.name || user.email || '로그인됨';
  }

  function isBannedNow(profile) {
    if (!profile) return false;
    if (profile.banned_forever) return true;
    if (profile.banned_until && new Date(profile.banned_until).getTime() > Date.now()) return true;
    return false;
  }

  function render() {
    boxes().forEach(function (box) {
      var p = parts(box);
      var user = session && session.user;
      if (p.login) p.login.hidden = Boolean(user);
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
      provider: 'google',
      options: { redirectTo: location.origin + location.pathname }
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
    boxes().forEach(function (box) {
      var p = parts(box);
      if (p.login) p.login.addEventListener('click', signIn);
      if (p.logout) p.logout.addEventListener('click', signOut);
    });
  }

  function start() {
    if (!window.supabase || !window.supabase.createClient) return;
    client = window.supabase.createClient(SUPABASE_URL, SUPABASE_ANON_KEY);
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
    signOut: signOut
  };

  if (!configured) return; // 값이 채워지기 전엔 UI를 숨긴 채로 종료
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', loadSdk);
  } else {
    loadSdk();
  }
})();
