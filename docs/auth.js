/* NeoOS · Supabase 로그인 (메인 페이지와 /ai, /admin 페이지가 함께 쓰는 공용 모듈)
 *
 * 로그인 방식:
 *   1) GitHub OAuth — signInWithOAuth({ provider: 'github' })
 *   2) 이메일 매직링크 — signInWithOtp({ email }) → 메일의 링크를 누르면 로그인
 *   3) Google OAuth — signInWithOAuth({ provider: 'google' }) (2026-12-12 연결)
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
  var ready = false; // 첫 세션 조회가 끝나기 전에는 '로그아웃'으로 알리지 않는다
  var listeners = [];
  var emailOpen = {}; // box별 이메일 폼 열림 상태
  var banCheckedFor = null; // 같은 사용자에게 밴 조회를 반복하지 않는다
  var pendingBan = null;    // 마지막으로 확인한 프로필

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
      google: box.querySelector('[data-neo-auth-google]'),
      emailToggle: box.querySelector('[data-neo-auth-email-toggle]'),
      emailForm: box.querySelector('[data-neo-auth-email-form]'),
      emailInput: box.querySelector('[data-neo-auth-email-input]'),
      emailMsg: box.querySelector('[data-neo-auth-email-msg]')
    };
  }

  /* 로그인 후 돌아올 주소는 항상 같은 출처의 현재 경로만 쓴다(오픈 리다이렉트 방지). */
  function redirectTarget() {
    return window.location.origin + window.location.pathname;
  }

  /* OAuth/매직링크가 주소에 남긴 토큰·코드를 읽은 뒤 주소창에서 지운다. */
  function scrubUrl() {
    try {
      var hash = window.location.hash || '';
      var search = window.location.search || '';
      var sensitive = /(access_token|refresh_token|provider_token|provider_refresh_token|code|token_hash|error_description|error)=/i;
      var cleanSearch = '';
      if (search && sensitive.test(search)) {
        var keep = [];
        search.replace(/^\?/, '').split('&').forEach(function (pair) {
          if (!pair) return;
          var key = pair.split('=')[0];
          if (/^(unlock|lang)$/.test(key)) keep.push(pair);
        });
        cleanSearch = keep.length ? '?' + keep.join('&') : '';
      } else {
        cleanSearch = search;
      }
      if ((hash && sensitive.test(hash)) || cleanSearch !== search) {
        window.history.replaceState(null, '', window.location.pathname + cleanSearch);
      }
    } catch (e) { /* 주소 정리는 실패해도 로그인을 막지 않는다 */ }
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
      '<input type="email" required autocomplete="email" inputmode="email" placeholder="이메일 주소 (예: me@gmail.com)" data-neo-auth-email-input>' +
      '<button type="submit" class="authbtn" data-neo-auth-email-send>로그인 링크 받기</button>' +
      '<span class="neoauth-mailmsg" role="status" aria-live="polite" data-neo-auth-email-msg hidden></span>';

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
      var send = form.querySelector('[data-neo-auth-email-send]');
      var email = input ? input.value.trim().replace(/\s+/g, '') : '';
      if (!msg) return;
      msg.hidden = false;
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(email)) {
        msg.textContent = '이메일 주소를 다시 확인해 주세요. 예: me@gmail.com';
        if (input) input.focus();
        return;
      }
      if (send && send.disabled) return; // 두 번 누르면 발송 제한에 걸리니 막는다
      if (send) { send.disabled = true; send.textContent = '보내는 중…'; }
      msg.textContent = email + ' 로 보내는 중이에요…';
      signInWithEmail(email).then(function (res) {
        if (send) { send.disabled = false; send.textContent = '로그인 링크 받기'; }
        if (res && res.error) {
          msg.textContent = emailErrorText(res.error, email);
          return;
        }
        msg.textContent = email + ' 로 로그인 링크를 보냈어요. 메일함(스팸함도)에서 링크를 눌러 주세요.';
        if (input) input.value = '';
      }).catch(function () {
        if (send) { send.disabled = false; send.textContent = '로그인 링크 받기'; }
        msg.textContent = '메일을 보내지 못했어요. 인터넷 연결을 확인하고 잠시 뒤 다시 시도해 주세요.';
      });
    });
  }

  /* [data-neo-auth] 영역에 구글 로그인 버튼이 없으면 만들어 붙인다 */
  function ensureGoogleUi(box) {
    if (box.querySelector('[data-neo-auth-google]')) return;
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'authbtn';
    btn.setAttribute('data-neo-auth-google', '');
    btn.textContent = 'Google로 로그인';
    btn.addEventListener('click', signInWithGoogle);
    var emailToggle = box.querySelector('[data-neo-auth-email-toggle]');
    var logout = box.querySelector('[data-neo-auth-logout]');
    if (emailToggle) box.insertBefore(btn, emailToggle);
    else if (logout) box.insertBefore(btn, logout);
    else box.appendChild(btn);
  }

  function render() {
    boxes().forEach(function (box, idx) {
      var p = parts(box);
      var user = session && session.user;
      if (p.login) p.login.hidden = Boolean(user);
      if (p.google) p.google.hidden = Boolean(user);
      if (p.emailToggle) p.emailToggle.hidden = Boolean(user);
      if (p.emailForm) p.emailForm.hidden = Boolean(user) || !emailOpen[idx];
      if (p.logout) p.logout.hidden = !user;
      if (p.user) {
        p.user.hidden = !user;
        p.user.textContent = user ? displayName(user) : '';
      }
      if (p.banned) {
        // 정지가 풀렸는데 예전 문구가 남지 않도록 매번 다시 계산한다.
        var bannedNow = user && isBannedNow(pendingBan);
        p.banned.hidden = !bannedNow;
        if (bannedNow) {
          p.banned.textContent = pendingBan && pendingBan.banned_until && !pendingBan.banned_forever
            ? '이용이 정지된 계정이에요 (' + String(pendingBan.banned_until).slice(0, 10) + '까지)'
            : '이용이 정지된 계정이에요';
        }
      }
      // 세션 확인이 끝난 뒤에만 로그인 영역을 보여 준다(로그인 버튼 깜빡임 방지).
      box.hidden = false;
    });
    if (session && session.user) checkBan(session.user);
    else { pendingBan = null; banCheckedFor = null; }
    notify();
  }

  function checkBan(user) {
    if (!client || !user) return;
    if (banCheckedFor === user.id) return;
    banCheckedFor = user.id;
    client.from('profiles')
      .select('banned_until,banned_forever')
      .eq('id', user.id)
      .maybeSingle()
      .then(function (res) {
        pendingBan = (res && res.data) || null;
        render();
      }, function () {
        // 프로필 조회 실패는 조용히 무시하고 다음 로그인 때 다시 시도한다.
        banCheckedFor = null;
      });
  }

  /* 발송 실패 메시지를 그대로 보여 주면 영어·코드라서 알아보기 어렵다. */
  function emailErrorText(error, email) {
    var raw = String((error && (error.message || error.error_description || error.msg)) || '');
    var lower = raw.toLowerCase();
    if (lower.indexOf('rate limit') >= 0 || lower.indexOf('too many') >= 0) {
      return '메일을 너무 자주 보냈어요. 잠시(보통 몇 분) 기다렸다가 다시 시도해 주세요.';
    }
    if (lower.indexOf('invalid') >= 0 && lower.indexOf('email') >= 0) {
      return '이 이메일 주소로는 보낼 수 없어요. 주소를 다시 확인해 주세요.';
    }
    if (lower.indexOf('signup') >= 0 && lower.indexOf('disabled') >= 0) {
      return '이 사이트에서는 이메일 가입이 잠시 닫혀 있어요. GitHub 로그인을 써 주세요.';
    }
    if (lower.indexOf('already registered') >= 0) {
      return '이미 가입된 이메일이에요. 로그인 링크를 다시 받아 주세요.';
    }
    if (lower.indexOf('network') >= 0 || lower.indexOf('fetch') >= 0) {
      return '인터넷 연결이 불안정해요. 잠시 뒤 다시 시도해 주세요.';
    }
    return '메일을 보내지 못했어요' + (raw ? ' (' + raw + ')' : '') + '. 잠시 뒤 다시 시도해 주세요.';
  }

  function signIn() {
    if (!client) return;
    client.auth.signInWithOAuth({
      provider: 'github',
      options: { redirectTo: redirectTarget() }
    });
  }

  function signInWithGoogle() {
    if (!client) return;
    client.auth.signInWithOAuth({
      provider: 'google',
      options: { redirectTo: redirectTarget() }
    });
  }

  function signInWithEmail(email) {
    if (!client) return Promise.resolve({ error: { message: '로그인이 아직 연결되지 않았어요' } });
    return client.auth.signInWithOtp({
      email: email,
      options: { emailRedirectTo: redirectTarget() }
    });
  }

  function signOut() {
    if (!client) return Promise.resolve(null);
    return Promise.resolve(client.auth.signOut()).catch(function () { return null; }).then(function () {
      session = null;
      pendingBan = null;
      banCheckedFor = null;
      // 로그아웃하면 이 탭에 남은 민감한 값도 함께 지운다.
      try {
        Object.keys(sessionStorage).forEach(function (key) {
          if (/token|neoos_cloud_admin|neo-auth/i.test(key)) sessionStorage.removeItem(key);
        });
      } catch (e) { /* 접근이 막힌 브라우저는 무시 */ }
      render();
    });
  }

  function wire() {
    boxes().forEach(function (box, idx) {
      ensureEmailUi(box, idx);
      ensureGoogleUi(box);
      var p = parts(box);
      if (p.login) p.login.addEventListener('click', signIn);
      if (p.logout) p.logout.addEventListener('click', signOut);
    });
  }

  function start() {
    if (!window.supabase || !window.supabase.createClient) return;
    client = window.supabase.createClient(SUPABASE_URL, SUPABASE_ANON_KEY);
    injectStyle();
    wire();
    client.auth.getSession().then(function (res) {
      session = (res && res.data && res.data.session) || null;
      ready = true;
      scrubUrl();
      render();
    }, function () {
      // 세션 조회가 실패해도 페이지는 살아 있어야 한다(로그인 안내만 보인다).
      session = null;
      ready = true;
      render();
    });
    client.auth.onAuthStateChange(function (event, next) {
      session = next || null;
      ready = true;
      if (event === 'SIGNED_OUT') { pendingBan = null; banCheckedFor = null; }
      else if (event === 'SIGNED_IN' || event === 'TOKEN_REFRESHED') scrubUrl();
      render();
    });
  }

  function loadSdk() {
    var script = document.createElement('script');
    script.src = SUPABASE_JS_CDN;
    script.onload = start;
    script.onerror = function () {
      if (window.console) console.warn('[neo-auth] supabase-js 로드 실패 — 로그인 없이 계속합니다');
      ready = true;
      session = null;
      render();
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
      // 세션 조회 전 session=null을 로그아웃으로 오인하면 /cloud가
      // 로그인 안내와 '연결 확인 중'에 갇힌다. 준비된 뒤에만 즉시 알린다.
      if (ready) { try { fn(session); } catch (e) {} }
      return function () {
        listeners = listeners.filter(function (f) { return f !== fn; });
      };
    },
    refreshSession: function () {
      if (!client) return Promise.resolve(null);
      return client.auth.refreshSession().then(function (res) {
        session = (res && res.data && res.data.session) || session;
        ready = true;
        render();
        return session;
      }).catch(function () { return null; });
    },
    getAccessToken: function () {
      if (!client) return Promise.resolve(null);
      return client.auth.getSession().then(function (res) {
        var s = res && res.data && res.data.session;
        return s ? s.access_token : null;
      }).catch(function () { return null; });
    },
    // 화면이 정지 계정을 바로 막을 수 있게 마지막으로 확인한 정지 상태를 알려 준다.
    isBanned: function () { return isBannedNow(pendingBan); },
    signIn: signIn,
    signInWithGithub: signIn,
    signInWithGoogle: signInWithGoogle,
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
