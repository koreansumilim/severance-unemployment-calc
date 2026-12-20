/* ==========================================================================
   2027 실업급여·퇴직금 계산기 — 사이트 설정
   --------------------------------------------------------------------------
   이 파일만 수정하면 사이트에 바로 반영됩니다. (빌드 과정 없음)

   1) 배포 주소
      - siteUrl: 배포 후 실제 주소(예: https://koreansumilim.github.io/severance-unemployment-calc/)
        를 넣으면 canonical·og:url·og:image와 "결과 복사"의 링크가 절대 주소로 바뀝니다.
        비워 두면 현재 접속 주소를 그대로 사용합니다.

   2) AI 부수익 1분 진단기 연결 배너 — aiFinderBanner (기본 활성)
      - enabled: true + url 입력 시 결과 영역 하단에 진단기 연결 배너가 표시됩니다.
      - 대상: https://koreansumilim.github.io/ai-income-finder/
      - 링크는 새 창(target="_blank", rel="noopener")으로 열립니다.

   3) 쿠팡 파트너스 배너 슬롯 — coupangMidBanner(중간) · coupangBanner(하단) (2026-12-20 라이브 활성)
      - coupangMidBanner — 입력 폼 바로 아래에 첫 로드부터 항상 노출되는 팁 카드
        (사이트 팔레트에 맞춘 네이티브 카드 · 카드 전체가 링크 · 아래에 조용한 쿠팡 파트너스 고지 문구).
      - coupangBanner — 페이지 하단에 노출되는 배너.
      - enabled: true + url 입력 시 노출되고, disclosure(파트너스 고지 문구)가 함께 표시됩니다.
      - 링크는 새 창(target="_blank", rel="noopener sponsored")으로 열립니다.

   4) 문의·수정
      - 계산 기준(최저임금·상한액·세율 등)은 app.js 상단 POLICY 객체에 모여 있습니다.
   ========================================================================== */

window.SEVERANCE_CALC_CONFIG = {
  siteName: '2027 실업급여·퇴직금 계산기',
  publisherName: '퇴직정산 계산기',

  /* 배포 주소 (끝에 슬래시 포함). 비워 두면 현재 주소를 사용 */
  siteUrl: 'https://koreansumilim.github.io/severance-unemployment-calc/',

  /* AI 부수익 1분 진단기 연결 배너 (결과 영역 하단 · 쿠팡 배너 위) */
  aiFinderBanner: {
    enabled: true,
    badge: '퇴사·이직 준비 중이라면',
    title: '얼굴 공개 없이 집에서 시작하는 AI 부수익 루트 1분 진단',
    description: '퇴사·이직·육아로 시간이 비는 지금, 6문항 1분 진단으로 나에게 맞는 AI 부수익 유형을 확인해 보세요.',
    bullets: [],
    priceLabel: '',
    priceNote: '',
    ctaLabel: '1분 무료 진단 해보기',
    url: 'https://koreansumilim.github.io/ai-income-finder/',
    note: '무료 · 회원가입 없음 · 답변은 브라우저에만 저장',
    rel: 'noopener'
  },

  /* 쿠팡 파트너스 중간 추천 카드 (입력 폼 바로 아래 · 첫 로드부터 항상 노출 · 네이티브 팁 카드) */
  coupangMidBanner: {
    enabled: true,
    kicker: '📌 이직 준비할 때 같이 보는 책',
    title: '퇴사 후 다음 커리어, 면접 준비를 같이 챙겨 보세요',
    description: '이직 바이블 (이준희·면접왕 이형) — 이직·면접을 준비하는 분들이 많이 찾는 실전 가이드예요.',
    ctaLabel: '책 살펴보기',
    url: 'https://link.coupang.com/a/jCZzBihqTY',
    disclosure: '이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.'
  },

  /* 쿠팡 파트너스 하단 배너 슬롯 (페이지 하단 · 2026-12-20 라이브 활성 · 공식 대가성 문구 포함) */
  coupangBanner: {
    enabled: true,
    badge: '쿠팡 파트너스',
    title: '면접 앞두고 있다면 · 실전 면접 가이드',
    description: '면접바이블 2.0 (면접왕 이형) — 면접 질문과 답변 전략을 담은 인터뷰 실전 가이드',
    imageUrl: '',
    ctaLabel: '쿠팡에서 보기',
    url: 'https://link.coupang.com/a/jCZA0s7yCq',
    disclosure: '이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.'
  }
};
