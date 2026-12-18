#!/bin/sh
# api/ 의 서버리스 함수를 docs/api/ 로 그대로 복사한다.
#
# 이 저장소는 Vercel 배포 루트가 두 가지일 수 있다(저장소 루트 또는 docs/).
# 어느 쪽으로 배포해도 /api/chat · /api/billing 이 잡히도록 두 벌을 같은 내용으로 둔다.
# tests/test_ai_beta_service.py 가 두 벌이 완전히 같은지 검사한다.
set -eu
cd "$(dirname "$0")/.."

mkdir -p docs/api/_lib
cp api/chat.js api/health.js api/billing.js api/instances.js api/pro.js docs/api/
cp api/_lib/*.js docs/api/_lib/

echo "synced api/ -> docs/api/"
