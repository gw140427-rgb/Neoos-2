/* NeoOS · 문제 사용자 신고하기 (/ai 페이지 전용)
 *
 * 로그인한 사용자만 신고할 수 있다. Supabase가 연동되기 전(값이 비어 있거나
 * 로그인 전)이면 신고 영역 전체가 숨겨져서 페이지가 전과 똑같이 보인다.
 * 접수는 reports 테이블에 insert만 하고, 처리(정지 등)는 관리자 페이지 몫이다.
 */
(function () {
  'use strict';

  var box = document.querySelector('[data-neo-report]');
  if (!box) return;

  var toggle = box.querySelector('[data-neo-report-toggle]');
  var form = box.querySelector('[data-neo-report-form]');
  var target = box.querySelector('[data-neo-report-target]');
  var reason = box.querySelector('[data-neo-report-reason]');
  var detail = box.querySelector('[data-neo-report-detail]');
  var done = box.querySelector('[data-neo-report-done]');
  var fail = box.querySelector('[data-neo-report-fail]');
  var session = null;

  function apply() {
    var loggedIn = Boolean(session && session.user);
    box.hidden = !loggedIn;
    if (!loggedIn && form) form.hidden = true;
  }

  if (!window.NeoAuth || !window.NeoAuth.configured) {
    box.hidden = true;
    return;
  }

  window.NeoAuth.onAuthChange(function (next) {
    session = next;
    apply();
  });

  if (toggle && form) {
    toggle.addEventListener('click', function () {
      form.hidden = !form.hidden;
      if (!form.hidden && target) target.focus();
    });
  }

  if (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var client = window.NeoAuth.getClient();
      if (!client || !session || !session.user) return;
      if (done) done.hidden = true;
      if (fail) fail.hidden = true;
      client.from('reports').insert({
        reporter_id: session.user.id,
        target_label: target ? target.value.trim() : '',
        reason: reason ? reason.value : 'etc',
        detail: detail ? detail.value.trim() : ''
      }).then(function (res) {
        if (res && res.error) {
          if (fail) fail.hidden = false;
          return;
        }
        form.reset();
        form.hidden = true;
        if (done) done.hidden = false;
      }, function () {
        if (fail) fail.hidden = false;
      });
    });
  }
})();
