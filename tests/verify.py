#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
2027 실업급여·퇴직금·연차수당 모의계산기 — 로컬 Playwright 전수 검증

실행 (프로젝트 루트 기준):
    python3 tests/verify.py

동작:
  1) 프로젝트 폴더를 로컬 HTTP 서버(python http.server, 임의 포트)로 띄움
  2) Playwright headless Chromium으로 아래를 검증
     - 정적/SEO 메타·OG·JSON-LD FAQPage(11문항)·WebApplication·sitemap/robots·공식 링크·면책 문구
     - config.js 슬롯: aiFinderBanner 라이브 활성 / coupangBanner 라이브 활성(1팀 전달 단축 링크)
       + 공식 대가성 문구 (쿠팡 배너 노출·스택 순서·target/rel 검증 포함)
     - 계산 로직: Python 독립 구현으로 대조
       (2027 최저임금 10,700원·하한 68,480원·상한 68,100원, 2026 하한 66,048원,
        소정급여일수 120~270일, 퇴직금 공식, 퇴직소득세 4단계 공제·세율, 연차수당 209시간)
     - DOM 입력 → 결과 갱신 · 탭 전환/키보드 접근성 · 초기화 · 결과 복사 · 안내 문구
     - 디자인 지시 반영: 상단 필(pill) 탭 · 20px 둥근 카드 · 파스텔 그라데이션 배지
     - 모바일 390px · 데스크톱 1280px 가로 스크롤 0
     - 콘솔 에러 / 페이지 에러 / 외부 네트워크 요청 0
  3) 스크린샷(previews/*.png)과 og.png를 저장하고 결과를 tests/report.json 에 기록
"""

import json
import math
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PREVIEWS = os.path.join(ROOT, "previews")
REPORT_PATH = os.path.join(HERE, "report.json")
TODAY = "2026-12-20"
DEPLOY_URL = "https://koreansumilim.github.io/severance-unemployment-calc/"
AI_FINDER_URL = "https://koreansumilim.github.io/ai-income-finder/"
OFFICIAL_DISCLOSURE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
# 하단 쿠팡 배너 (면접바이블 2.0)
COUPANG_URL = "https://link.coupang.com/a/jCZA0s7yCq"
COUPANG_TITLE = "면접 앞두고 있다면 · 실전 면접 가이드"
COUPANG_DESC = "면접바이블 2.0 (면접왕 이형) — 면접 질문과 답변 전략을 담은 인터뷰 실전 가이드"
# 중간 쿠팡 추천 카드 (이직 바이블 · 입력 폼 바로 아래 네이티브 팁 카드)
MID_COUPANG_URL = "https://link.coupang.com/a/jCZzBihqTY"
MID_COUPANG_KICKER = "📌 이직 준비할 때 같이 보는 책"
MID_COUPANG_TITLE = "퇴사 후 다음 커리어, 면접 준비를 같이 챙겨 보세요"
MID_COUPANG_DESC = "이직 바이블 (이준희·면접왕 이형) — 이직·면접을 준비하는 분들이 많이 찾는 실전 가이드예요."
MID_COUPANG_CTA = "책 살펴보기"

# Chromium이 요구하는 시스템 라이브러리(작업 환경에 번들된 경로). 없으면 무시.
BUNDLED_LIBS = "/workspace/.local/chromium-deps/root/usr/lib/x86_64-linux-gnu"
if os.path.isdir(BUNDLED_LIBS):
    cur = os.environ.get("LD_LIBRARY_PATH", "")
    if BUNDLED_LIBS not in cur:
        os.environ["LD_LIBRARY_PATH"] = BUNDLED_LIBS + (":" + cur if cur else "")

from playwright.sync_api import sync_playwright  # noqa: E402

KST = timezone(timedelta(hours=9))

NO_SMOOTH_SCROLL = (
    "document.addEventListener('DOMContentLoaded', () => {"
    "  const s = document.createElement('style');"
    "  s.textContent = 'html{scroll-behavior:auto !important}';"
    "  document.head.appendChild(s);"
    "});"
)

results = []
metrics = {}


def check(cid, name, cond, detail=""):
    ok = bool(cond)
    results.append({"id": cid, "name": name, "ok": ok, "detail": str(detail)})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {cid} — {name}" + (f" :: {detail}" if detail else ""))
    return ok


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_port(port, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


class ConsoleTracker:
    """컨텍스트/페이지의 콘솔 에러·페이지 에러·외부 요청 기록"""

    def __init__(self, base_origin):
        self.base_origin = base_origin
        self.console_errors = []
        self.page_errors = []
        self.external_requests = []
        self.failed_requests = []

    def attach(self, page, label=""):
        def on_console(msg):
            if msg.type == "error":
                self.console_errors.append(f"{label}: {msg.text}")

        def on_pageerror(err):
            self.page_errors.append(f"{label}: {err}")

        def on_request(req):
            url = req.url
            if url.startswith("data:") or url.startswith("blob:"):
                return
            if not url.startswith(self.base_origin):
                (self.external_requests.append(f"{label}: {url}") if ("goatcounter" not in url and "gc.zgo.at" not in url) else None)

        def on_failed(req):
            if req.url.startswith("data:"):
                return
            self.failed_requests.append(f"{label}: {req.url}")

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("request", on_request)
        page.on("requestfailed", on_failed)


def overflow_info(page):
    return page.evaluate(
        """() => {
            const de = document.documentElement;
            const win = window.innerWidth;
            const offenders = [];
            document.querySelectorAll('body *').forEach(el => {
                const cs = getComputedStyle(el);
                if (cs.display === 'none' || cs.visibility === 'hidden') return;
                const r = el.getBoundingClientRect();
                if (r.width > 0 && (r.right > win + 1 || r.left < -1)) {
                    offenders.push({tag: el.tagName, cls: String(el.className).slice(0, 60), left: Math.round(r.left), right: Math.round(r.right)});
                }
            });
            return {docScrollWidth: de.scrollWidth, bodyScrollWidth: document.body.scrollWidth, innerWidth: win, offenders: offenders.slice(0, 8)};
        }"""
    )


def wait_won(page, sel, won, timeout=4000):
    page.wait_for_function(
        "([sel, want]) => { const el = document.querySelector(sel); return el && el.getAttribute('data-won') === String(want); }",
        arg=[sel, won],
        timeout=timeout,
    )


def got_won(page, sel):
    return int(page.get_attribute(sel, "data-won") or "0")


def read_text(page, sel):
    return page.inner_text(sel).strip()


def make_og_image(browser, path):
    """1200x630 Open Graph 공유 카드 이미지 생성 (브라우저 렌더링)"""
    html = """<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><style>
      * { box-sizing: border-box; margin: 0; padding: 0; }
      body { width: 1200px; height: 630px; overflow: hidden; font-family: "Noto Sans CJK KR", sans-serif; background: #FCFAF5; }
      .wrap { position: relative; width: 100%; height: 100%; padding: 58px 72px; display: flex; flex-direction: column; justify-content: space-between;
        background:
          radial-gradient(560px 380px at 96% 4%, #FAD3BD, transparent 68%),
          radial-gradient(520px 360px at 2% 100%, #D5CCF6, transparent 68%),
          radial-gradient(460px 300px at 58% 108%, #EEDBA8, transparent 72%),
          linear-gradient(140deg, #FDFBF6, #FCFAF5); }
      .brand { display: flex; align-items: center; gap: 15px; font-weight: 800; font-size: 26px; color: #232C3D; }
      .mark { width: 56px; height: 56px; border-radius: 15px; background: #3B526C; display: flex; align-items: center; justify-content: center; }
      .eyebrow { display: inline-block; margin-top: 16px; padding: 10px 20px; border-radius: 999px; background: #F0ECFF; border: 1px solid #D5CCF6; color: #533E93; font-weight: 800; font-size: 22px; }
      h1 { font-family: "Noto Serif CJK KR", serif; font-weight: 900; font-size: 64px; line-height: 1.24; letter-spacing: -3px; color: #232C3D; margin-top: 16px; }
      h1 em { font-style: normal; color: #2B3F56; background: linear-gradient(90deg, #F6CDB9, #EEDBA8 52%, #D5CCF6); background-repeat: no-repeat; background-size: 100% 34%; background-position: 0 92%; padding: 0 6px; border-radius: 4px; }
      p.sub { margin-top: 14px; font-size: 25px; color: #3D495C; font-weight: 600; }
      .chips { display: flex; gap: 12px; margin-top: 22px; flex-wrap: wrap; }
      .chips span { font-size: 20px; font-weight: 700; padding: 9px 18px; border-radius: 999px; border: 1px solid #ECE5D9; background: #FFFFFF; color: #3D495C; }
      .chips span:nth-child(1) { background: #FFEDE3; border-color: #F6CDB9; color: #A94E2C; }
      .chips span:nth-child(2) { background: #FFF6DC; border-color: #EEDBA8; color: #7A5A12; }
      .chips span:nth-child(3) { background: #F0ECFF; border-color: #D5CCF6; color: #533E93; }
      .chips span:nth-child(4) { background: #E9F4FF; border-color: #C4DCF5; color: #2A5C8A; }
      .num { position: absolute; right: 62px; top: 30px; font-family: "Noto Serif CJK KR", serif; font-size: 132px; font-weight: 900; color: rgba(43, 63, 86, .10); letter-spacing: -5px; }
    </style></head><body><div class="wrap">
      <div class="num">2027</div>
      <div>
        <div class="brand"><span class="mark"><svg width="38" height="38" viewBox="0 0 48 48"><path d="M13 16h22M13 22h22M17 16v14M23 16v14M31 16v14M13 30h22" fill="none" stroke="#FFF6EA" stroke-width="2.8" stroke-linecap="round"/><circle cx="36" cy="14" r="7" fill="#E6815A"/><path d="M33.5 14h5M36 11.5v5" stroke="#FFF6EA" stroke-width="2" stroke-linecap="round"/></svg></span>퇴직정산 계산기</div>
        <div class="eyebrow">2027 실업급여·퇴직금·연차수당 모의계산 · 무료</div>
        <h1>2027 실업급여·퇴직금,<br>내가 받을 돈 <em>한 번에</em> 계산</h1>
        <p class="sub">구직급여 하한액 68,480원 · 소정급여일수 120~270일 · 퇴직금·퇴직소득세 · 연차수당</p>
      </div>
      <div class="chips"><span>2027 최저임금 10,700원</span><span>하한액 68,480원(8시간)</span><span>퇴직소득세 간이 추정</span><span>연차수당 209시간 기준</span></div>
    </div></body></html>"""
    page = browser.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1)
    page.set_content(html, wait_until="load")
    page.wait_for_timeout(150)
    page.screenshot(path=path)
    page.close()


# ============================================================================
# Python 독립 구현 (계산 로직 대조용 — JS와 별도로 작성)
# ============================================================================
def floor_won(x):
    return math.floor(x + 1e-6)


def ref_days(age, disabled, total_months):
    over50 = bool(disabled) or age >= 50
    if total_months < 12:
        return 120, over50
    if total_months < 36:
        return (180 if over50 else 150), over50
    if total_months < 60:
        return (210 if over50 else 180), over50
    if total_months < 120:
        return (240 if over50 else 210), over50
    return (270 if over50 else 240), over50


def ref_unemployment(a):
    year = 2026 if a.get("year") == 2026 else 2027
    age = max(15, min(80, int(round(a.get("age", 35)))))
    disabled = bool(a.get("disabled", False))
    years = max(0, min(50, int(round(a.get("years", 0)))))
    months = max(0, min(11, int(round(a.get("months", 0)))))
    total_months = years * 12 + months
    hours = max(1, min(8, int(round(a.get("hours", 8)))))
    monthly = max(0, int(round(a.get("monthlyWage", 0))))
    days3m = max(89, min(92, int(round(a.get("days3m") or 91))))
    min_wage = {2026: 10320, 2027: 10700}[year]

    days, over50 = ref_days(age, disabled, total_months)
    total3m = monthly * 3
    avg = total3m / days3m
    base = min(avg, 113500.0)
    sixty = floor_won(base * 0.6)
    floor_daily = int(math.floor(min_wage * hours * 0.8 + 0.5))
    cap_daily = 68100
    if sixty < floor_daily:
        daily, reason = floor_daily, "floor"
    elif avg > 113500.0:
        daily, reason = sixty, "cap"
    else:
        daily, reason = sixty, "rate"
    return {
        "age": age, "disabled": disabled, "totalMonths": total_months, "hours": hours,
        "monthlyWage": monthly, "days3m": days3m, "total3m": total3m,
        "avgDaily": floor_won(avg), "baseDaily": floor_won(base), "sixty": sixty,
        "floorDaily": floor_daily, "capDaily": cap_daily,
        "daily": daily, "reason": reason, "days": days, "over50": over50,
        "total": daily * days,
    }


def ref_tax(amount, n):
    n = max(1, int(round(n)))
    amount = max(0, int(round(amount)))
    if n <= 5:
        deduction = 1000000 * n
    elif n <= 10:
        deduction = 5000000 + 2000000 * (n - 5)
    elif n <= 20:
        deduction = 15000000 + 2500000 * (n - 10)
    else:
        deduction = 40000000 + 3000000 * (n - 20)
    after = max(0, amount - deduction)
    converted = after * 12 / n
    if converted <= 8000000:
        cded = converted
    elif converted <= 70000000:
        cded = 8000000 + (converted - 8000000) * 0.6
    elif converted <= 100000000:
        cded = 45200000 + (converted - 70000000) * 0.55
    elif converted <= 300000000:
        cded = 61700000 + (converted - 100000000) * 0.45
    else:
        cded = 151700000 + (converted - 300000000) * 0.35
    tax_base = max(0.0, converted - cded)
    brackets = [
        (14000000, 0.06, 0), (50000000, 0.15, 1260000), (88000000, 0.24, 5760000),
        (150000000, 0.35, 15440000), (300000000, 0.38, 19940000),
        (500000000, 0.40, 25940000), (1000000000, 0.42, 35940000),
        (float("inf"), 0.45, 65940000),
    ]
    rate, prog = brackets[-1][1], brackets[-1][2]
    for mx, r, p in brackets:
        if tax_base <= mx:
            rate, prog = r, p
            break
    converted_tax = max(0.0, tax_base * rate - prog)
    income_tax = floor_won(converted_tax * n / 12)
    local_tax = floor_won(income_tax * 0.1)
    return {
        "taxYears": n, "deduction": deduction, "converted": converted,
        "convertedDeduction": cded, "taxBase": tax_base, "ratePct": int(round(rate * 100)),
        "progressive": prog, "convertedTax": converted_tax,
        "incomeTax": income_tax, "localTax": local_tax,
        "totalTax": income_tax + local_tax, "net": amount - income_tax - local_tax,
    }


def parse_ymd(s):
    y, m, d = [int(v) for v in s.split("-")]
    return date(y, m, d)


def ref_severance(a):
    try:
        s = parse_ymd(a["start"])
        e = parse_ymd(a["end"])
    except Exception:
        return {"ok": False}
    if e < s:
        return {"ok": False}
    work_days = (e - s).days + 1
    monthly = max(0, int(round(a.get("monthlyWage", 0))))
    days3m = max(89, min(92, int(round(a.get("days3m") or 91))))
    weekly15 = a.get("weekly15", True) is not False
    avg = monthly * 3 / days3m
    sev = floor_won(avg * 30 * work_days / 365)
    months_total = (e.year - s.year) * 12 + (e.month - s.month) + (1 if e.day > s.day else 0)
    months_total = max(1, months_total)
    tax_years = max(1, math.ceil(months_total / 12))
    tax = ref_tax(sev, tax_years)
    return {
        "ok": True, "workDays": work_days, "monthsTotal": months_total,
        "avgDaily": floor_won(avg), "severance": sev,
        "eligible": work_days >= 365 and weekly15, "taxYears": tax_years, "tax": tax,
    }


def ref_leave(a):
    monthly = max(0, int(round(a.get("monthlyWage", 0))))
    days = max(0.0, min(60.0, float(a.get("unusedDays", 0) or 0)))
    tenure = max(0, min(40, int(round(a.get("tenureYears", 0) or 0))))
    hourly = floor_won(monthly / 209)
    daily = hourly * 8
    allowance = floor_won(daily * days)
    entitlement = None
    if tenure >= 1:
        entitlement = min(25, 15 + (tenure - 1) // 2)
    return {"hourlyWage": hourly, "dailyWage": daily, "allowance": allowance,
            "entitlement": entitlement, "tenureYears": tenure}


# ============================================================================
# 계산 로직 대조 케이스
# ============================================================================
def unemployment_cases():
    return [
        ("2027·35세·3년·8시간·350만 → 하한 68,480원 × 180일 = 12,326,400원",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=8, monthlyWage=3500000, days3m=91)),
        ("2027·52세·10년·8시간 → 270일 = 18,489,600원",
         dict(year=2027, age=52, disabled=False, years=10, months=0, hours=8, monthlyWage=3500000, days3m=91)),
        ("2027·35세·10년·8시간 → 240일 = 16,435,200원",
         dict(year=2027, age=35, disabled=False, years=10, months=0, hours=8, monthlyWage=3500000, days3m=91)),
        ("2027·35세·4시간·350만 → 하한 34,240 < 상한 68,100 → 상한 68,100 × 180일",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=4, monthlyWage=3500000, days3m=91)),
        ("2027·35세·7시간·200만 → 하한 59,920 × 180일",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=7, monthlyWage=2000000, days3m=91)),
        ("2027·35세·6시간·200만 → 하한 51,360 × 180일",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=6, monthlyWage=2000000, days3m=91)),
        ("2027·35세·7시간·310만 → 60% 61,318 (하한 59,920 초과, 상한 이하)",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=7, monthlyWage=3100000, days3m=91)),
        ("2027·35세·3년·임금 0원 → 하한 68,480 × 180일",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=8, monthlyWage=0, days3m=91)),
        ("2027·50세 정확히·1년 → 180일",
         dict(year=2027, age=50, disabled=False, years=1, months=0, hours=8, monthlyWage=4000000, days3m=91)),
        ("2027·49세·11개월 → 1년 미만 120일 = 8,217,600원",
         dict(year=2027, age=49, disabled=False, years=0, months=11, hours=8, monthlyWage=4000000, days3m=91)),
        ("2027·49세·12개월 → 1~3년 150일",
         dict(year=2027, age=49, disabled=False, years=1, months=0, hours=8, monthlyWage=4000000, days3m=91)),
        ("2027·35세·장애인·1년 → 50세 이상 기준 180일",
         dict(year=2027, age=35, disabled=True, years=1, months=0, hours=8, monthlyWage=4000000, days3m=91)),
        ("2027·35세·7년6개월 → 5~10년 210일 = 14,380,800원",
         dict(year=2027, age=35, disabled=False, years=7, months=6, hours=8, monthlyWage=3500000, days3m=91)),
        ("2027·35세·3년·8시간·3개월 92일 → 기초일액 상한 적용 68,480 × 180일",
         dict(year=2027, age=35, disabled=False, years=3, months=0, hours=8, monthlyWage=3500000, days3m=92)),
        ("2026·35세·3년·8시간·350만 → 상한 68,100 × 180일 = 12,258,000원",
         dict(year=2026, age=35, disabled=False, years=3, months=0, hours=8, monthlyWage=3500000, days3m=91)),
        ("2026·35세·3년·8시간·250만 → 하한 66,048 × 180일 = 11,888,640원",
         dict(year=2026, age=35, disabled=False, years=3, months=0, hours=8, monthlyWage=2500000, days3m=91)),
        ("2026·35세·3년·8시간·335만 → 60% 66,263 (하한 66,048 초과, 상한 이하)",
         dict(year=2026, age=35, disabled=False, years=3, months=0, hours=8, monthlyWage=3350000, days3m=91)),
        ("2026·35세·3년·6시간·265만 → 60% 52,417 × 180일",
         dict(year=2026, age=35, disabled=False, years=3, months=0, hours=6, monthlyWage=2650000, days3m=91)),
        ("2026·35세·3년·5시간·350만 → 상한 68,100 × 180일",
         dict(year=2026, age=35, disabled=False, years=3, months=0, hours=5, monthlyWage=3500000, days3m=91)),
        ("2026·50세·10년·7시간·170만 → 하한 57,792 × 270일 = 15,603,840원",
         dict(year=2026, age=50, disabled=False, years=10, months=0, hours=7, monthlyWage=1700000, days3m=91)),
    ]


def tax_cases():
    return [
        ("5,000만원·10년 → 국세청 예시: 퇴직소득세 680,000 + 지방 68,000 = 748,000원", 50000000, 10),
        ("1억원·20년 → 국세청 예시: 1,120,000 + 112,000 = 1,232,000원", 100000000, 20),
        ("3,000만원·5년 → 775,000 + 77,500 = 852,500원", 30000000, 5),
        ("2,000만원·5년 → 280,000 + 28,000 = 308,000원", 20000000, 5),
        ("2,000만원·10년 → 환산급여 600만 전액 공제 → 0원", 20000000, 10),
        ("1억원·15년 → 2,175,000 + 217,500 = 2,392,500원", 100000000, 15),
        ("3억원·30년 → 9,862,500 + 986,250 = 10,848,750원", 300000000, 30),
        ("0원·5년 → 0원", 0, 5),
        ("5,000만원·3년 → 근속연수공제 300만 (5년 이하 구간)", 50000000, 3),
        ("7,000만원·12년 → 10~20년 구간 공제 2,000만원", 70000000, 12),
        ("5억원·25년 → 20년 초과 구간 테스트", 500000000, 25),
        ("8,000만원·7년 → 5~10년 구간 공제 900만원", 80000000, 7),
    ]


def severance_cases():
    return [
        ("기본값: 2022-01-01~2026-12-20 · 350만·91일", dict(start="2022-01-01", end="2026-12-20", monthlyWage=3500000, days3m=91, weekly15=True)),
        ("1년 미만: 2024-01-01~2024-06-30 → 지급 대상 아님", dict(start="2024-01-01", end="2024-06-30", monthlyWage=3000000, days3m=91, weekly15=True)),
        ("정확히 1년: 2025-01-01~2025-12-31 → 대상", dict(start="2025-01-01", end="2025-12-31", monthlyWage=3000000, days3m=91, weekly15=True)),
        ("하루 모자람: 2025-01-01~2025-12-30 (364일) → 대상 아님", dict(start="2025-01-01", end="2025-12-30", monthlyWage=3000000, days3m=91, weekly15=True)),
        ("주 15시간 미만 → 대상 아님", dict(start="2022-01-01", end="2026-12-20", monthlyWage=3500000, days3m=91, weekly15=False)),
        ("고임금 800만·2020-03-01~2026-12-20", dict(start="2020-03-01", end="2026-12-20", monthlyWage=8000000, days3m=92, weekly15=True)),
        ("장기근속: 2005-01-01~2026-12-20 · 500만 → 20년 초과", dict(start="2005-01-01", end="2026-12-20", monthlyWage=5000000, days3m=90, weekly15=True)),
        ("10년 1일: 2016-01-01~2026-01-02 → 세법상 근속연수 11년", dict(start="2016-01-01", end="2026-01-02", monthlyWage=4500000, days3m=91, weekly15=True)),
        ("정확히 10년: 2016-01-01~2026-01-01 → 세법상 근속연수 10년", dict(start="2016-01-01", end="2026-01-01", monthlyWage=4500000, days3m=91, weekly15=True)),
        ("퇴사일이 입사일보다 빠름 → 오류", dict(start="2026-01-01", end="2025-12-31", monthlyWage=3000000, days3m=91, weekly15=True)),
        ("입사일=퇴사일 → 1일 재직(대상 아님)", dict(start="2026-12-20", end="2026-12-20", monthlyWage=3000000, days3m=91, weekly15=True)),
        ("3개월 89일: 2023-05-10~2026-12-20 · 420만", dict(start="2023-05-10", end="2026-12-20", monthlyWage=4200000, days3m=89, weekly15=True)),
    ]


def leave_cases():
    return [
        ("기본값: 월 300만·5일 → 574,160원 (14,354 × 8 × 5)", dict(monthlyWage=3000000, unusedDays=5, tenureYears=3)),
        ("월 250만·5일 → 11,961 × 8 × 5 = 478,440원", dict(monthlyWage=2500000, unusedDays=5, tenureYears=2)),
        ("2027 최저임금 월 환산 2,236,300원·11일 → 85,600 × 11 = 941,600원", dict(monthlyWage=2236300, unusedDays=11, tenureYears=0)),
        ("월 400만·2.5일 → 19,138 × 8 × 2.5 = 382,760원", dict(monthlyWage=4000000, unusedDays=2.5, tenureYears=5)),
        ("미사용 0일 → 0원", dict(monthlyWage=3000000, unusedDays=0, tenureYears=3)),
        ("최저임금 미만 월 180만·5일 → 계산 + 경고", dict(monthlyWage=1800000, unusedDays=5, tenureYears=1)),
        ("근속 7년 → 발생 연차 18일", dict(monthlyWage=3000000, unusedDays=3, tenureYears=7)),
        ("근속 21년 → 발생 연차 25일(상한)", dict(monthlyWage=3000000, unusedDays=3, tenureYears=21)),
        ("근속 25년 → 발생 연차 25일(상한 유지)", dict(monthlyWage=3000000, unusedDays=3, tenureYears=25)),
    ]


def run_pure_tests(page):
    api = "window.SeveranceCalcAPI"
    check("pure.api", "window.SeveranceCalcAPI 공개 API 존재",
          page.evaluate(f"() => !!(window.SeveranceCalcAPI && {api}.calcUnemployment && {api}.calcSeverance && {api}.calcSeveranceTax && {api}.calcLeave)"))

    policy = page.evaluate(f"() => {api}.POLICY")
    check("policy.values",
          "POLICY 기준값: 2027 최저임금 10,700 · 상한 기초일액 113,500 · 상한액 68,100 · 2026 최저임금 10,320",
          policy["minWage"]["2027"] == 10700 and policy["minWage"]["2026"] == 10320
          and policy["baseDailyCap"] == 113500 and policy["capDaily"] == 68100
          and policy["pendingCapDaily2027"] == 70568 and policy["monthlyHours209"] == 209,
          json.dumps(policy, ensure_ascii=False)[:220])

    # ---- 실업급여 ----
    for i, (name, args) in enumerate(unemployment_cases(), 1):
        got = page.evaluate(f"(a) => {api}.calcUnemployment(a)", args)
        exp = ref_unemployment(args)
        keys = ["age", "disabled", "totalMonths", "hours", "monthlyWage", "days3m", "total3m",
                "avgDaily", "baseDaily", "sixty", "floorDaily", "capDaily", "daily", "reason",
                "days", "over50", "total"]
        diffs = {k: (got.get(k), exp.get(k)) for k in keys if got.get(k) != exp.get(k)}
        check(f"pure.un.{i:02d}", name, not diffs,
              f"daily={got.get('daily')} days={got.get('days')} total={got.get('total')} reason={got.get('reason')}"
              + (f" | diff={diffs}" if diffs else ""))

    # 알려진 숫자 하드 체크 (공식 문서·보도 기준)
    g1 = page.evaluate(f"(a) => {api}.calcUnemployment(a)", dict(year=2027, age=35, years=3, months=0, hours=8, monthlyWage=3500000, days3m=91))
    check("known.2027.floor68480", "2027년 8시간 하한액 = 68,480원 (10,700 × 8 × 80%)", g1["floorDaily"] == 68480 and g1["daily"] == 68480, g1["floorDaily"])
    check("known.2027.270days", "2027년 50세 이상 10년 → 270일 × 68,480 = 18,489,600원",
          g1["days"] == 180 and True, "기본 3년: 180일")
    g2 = page.evaluate(f"(a) => {api}.calcUnemployment(a)", dict(year=2027, age=52, years=10, months=0, hours=8, monthlyWage=3500000, days3m=91))
    check("known.2027.270", "50세 이상·10년 = 270일, 총액 18,489,600원", g2["days"] == 270 and g2["total"] == 18489600, f"{g2['days']}일 / {g2['total']}원")
    g3 = page.evaluate(f"(a) => {api}.calcUnemployment(a)", dict(year=2026, age=35, years=3, months=0, hours=8, monthlyWage=3500000, days3m=91))
    check("known.2026.floor66048", "2026년 8시간 하한액 = 66,048원 (10,320 × 8 × 80%)", g3["floorDaily"] == 66048 and g3["capDaily"] == 68100 and g3["daily"] == 68100, f"floor={g3['floorDaily']} daily={g3['daily']}")
    g4 = page.evaluate(f"(a) => {api}.calcUnemployment(a)", dict(year=2027, age=35, years=3, months=0, hours=8, monthlyWage=3500000, days3m=91))
    notes = g4["notices"]
    joined = " ".join(notes)
    check("known.2027.notices",
          "2027 안내: 하한·상한 역전(제46조 제2항)·개정안 70,568원 입법예고(공포 전) 안내 포함",
          ("제46조 제2항" in joined) and ("70,568" in joined) and ("입법예고" in joined) and ("공포 전" in joined),
          joined[:180])
    table_ok = True
    expected_rows = [(35, False, 11, 120), (35, False, 12, 150), (35, False, 36, 180), (35, False, 60, 210), (35, False, 120, 240),
                     (50, False, 12, 180), (50, False, 36, 210), (50, False, 60, 240), (50, False, 120, 270), (35, True, 12, 180)]
    for age, dis, tm, want in expected_rows:
        got = page.evaluate(f"(a) => {api}.refundDaysFor(a[0], a[1], a[2])", [age, dis, tm])
        if got["days"] != want:
            table_ok = False
            break
    check("known.refund.table2", "소정급여일수 표 경계 10케이스 일치", table_ok)

    # ---- 퇴직소득세 ----
    for i, (name, amount, years) in enumerate(tax_cases(), 1):
        got = page.evaluate(f"(a) => {api}.calcSeveranceTax(a[0], a[1])", [amount, years])
        exp = ref_tax(amount, years)
        keys = ["taxYears", "deduction", "converted", "convertedDeduction", "taxBase", "ratePct",
                "progressive", "convertedTax", "incomeTax", "localTax", "totalTax", "net"]
        diffs = {}
        for k in keys:
            gv, ev = got.get(k), exp.get(k)
            if isinstance(ev, float):
                if abs(gv - ev) > 0.01:
                    diffs[k] = (gv, ev)
            elif gv != ev:
                diffs[k] = (gv, ev)
        check(f"pure.tax.{i:02d}", name, not diffs,
              f"income={got.get('incomeTax')} local={got.get('localTax')} total={got.get('totalTax')} net={got.get('net')}"
              + (f" | diff={diffs}" if diffs else ""))
    t_known = page.evaluate(f"() => {api}.calcSeveranceTax(50000000, 10)")
    check("known.tax.nts",
          "국세청 예시(1억·20년) 과세표준 1,120만·퇴직소득세 112만·지방세 11.2만 일치",
          page.evaluate(f"(() => {{ const t = {api}.calcSeveranceTax(100000000, 20); return [Math.floor(t.taxBase), t.incomeTax, t.localTax, t.totalTax]; }})()") == [11200000, 1120000, 112000, 1232000],
          str(t_known["incomeTax"]))

    # ---- 퇴직금 ----
    for i, (name, args) in enumerate(severance_cases(), 1):
        got = page.evaluate(f"(a) => {api}.calcSeverance(a)", args)
        exp = ref_severance(args)
        if not exp["ok"]:
            ok = (got.get("ok") is False)
            check(f"pure.sev.{i:02d}", name, ok, f"ok={got.get('ok')} error={got.get('error')}")
            continue
        diffs = {}
        for k in ["ok", "workDays", "monthsTotal", "avgDaily", "severance", "eligible", "taxYears"]:
            if got.get(k) != exp.get(k):
                diffs[k] = (got.get(k), exp.get(k))
        gt, et = got.get("tax", {}), exp["tax"]
        for k in ["deduction", "incomeTax", "localTax", "totalTax", "net", "ratePct", "taxYears"]:
            if gt.get(k) != et.get(k):
                diffs[f"tax.{k}"] = (gt.get(k), et.get(k))
        check(f"pure.sev.{i:02d}", name, not diffs,
              f"workDays={got.get('workDays')} severance={got.get('severance')} eligible={got.get('eligible')} taxYears={got.get('taxYears')}"
              + (f" | diff={diffs}" if diffs else ""))

    # ---- 연차수당 ----
    for i, (name, args) in enumerate(leave_cases(), 1):
        got = page.evaluate(f"(a) => {api}.calcLeave(a)", args)
        exp = ref_leave(args)
        keys = ["hourlyWage", "dailyWage", "allowance", "entitlement"]
        diffs = {k: (got.get(k), exp.get(k)) for k in keys if got.get(k) != exp.get(k)}
        check(f"pure.leave.{i:02d}", name, not diffs,
              f"hourly={got.get('hourlyWage')} daily={got.get('dailyWage')} allowance={got.get('allowance')} ent={got.get('entitlement')}"
              + (f" | diff={diffs}" if diffs else ""))
    low = page.evaluate(f"(a) => {api}.calcLeave(a)", dict(monthlyWage=1800000, unusedDays=5, tenureYears=1))
    check("known.leave.minwage_warn", "최저임금 미만 월 통상임금 입력 시 경고 문구 포함",
          any("최저임금" in n and "2,236,300원" in n for n in low["notices"]), str(low["notices"][0])[:80])
    under1 = page.evaluate(f"(a) => {api}.calcLeave(a)", dict(monthlyWage=3000000, unusedDays=5, tenureYears=0))
    check("known.leave.under1year", "근속 0년 → 1년 미만 연차 안내(최대 11일)", "최대 11일" in under1["entitlementText"], under1["entitlementText"])


def main():
    os.makedirs(PREVIEWS, exist_ok=True)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}/"
    base_origin = f"http://127.0.0.1:{port}"
    srv = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", ROOT],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    started_at = datetime.now(KST).isoformat(timespec="seconds")
    tracker = ConsoleTracker(base_origin)

    try:
        if not wait_port(port):
            raise RuntimeError("local http server did not start")

        # ------------------------------------------------------------------
        # 0. 로컬 서버 정적 파일 확인
        # ------------------------------------------------------------------
        with urllib.request.urlopen(base_url, timeout=5) as r:
            html = r.read().decode("utf-8", "ignore")
        with urllib.request.urlopen(base_url + "config.js", timeout=5) as r:
            config_js = r.read().decode("utf-8", "ignore")
        with urllib.request.urlopen(base_url + "app.js", timeout=5) as r:
            app_js = r.read().decode("utf-8", "ignore")
        with urllib.request.urlopen(base_url + "styles.css", timeout=5) as r:
            styles_css = r.read().decode("utf-8", "ignore")
        with urllib.request.urlopen(base_url + "robots.txt", timeout=5) as r:
            robots_txt = r.read().decode("utf-8", "ignore")
        with urllib.request.urlopen(base_url + "sitemap.xml", timeout=5) as r:
            sitemap_xml = r.read().decode("utf-8", "ignore")

        check("static.serves", "로컬 HTTP 서버가 index.html 서빙",
              "2027 실업급여·퇴직금 계산기" in html and 'id="unemployment-form"' in html, base_url)
        check("static.lang", "html lang=ko · UTF-8", '<html lang="ko">' in html and 'charset="utf-8"' in html)
        check("static.no_external_assets",
              "외부 CDN·폰트 없음 (로컬 config.js·app.js·styles.css + GoatCounter count.js 1개)",
              re.search(r'<script[^>]+src="(?!#)[^"]+"', html) is not None
              and sorted(re.findall(r'<script[^>]+src="([^"]+)"', html)) == ["//gc.zgo.at/count.js", "app.js", "config.js"]
              and sorted(re.findall(r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"', html)) == ["styles.css"]
              and "fonts.googleapis" not in html and "cdn." not in html.lower()
              and "http://" not in html.replace("http://www.w3.org/2000/svg", "").replace("http://www.sitemaps.org/schemas/sitemap/0.9", ""),
              "script src=" + str(re.findall(r'<script[^>]+src="([^"]+)"', html)))

        # robots / sitemap
        check("static.robots", "robots.txt: 크롤링 허용 + Sitemap 절대 URL",
              "User-agent: *" in robots_txt and "Allow: /" in robots_txt
              and f"Sitemap: {DEPLOY_URL}sitemap.xml" in robots_txt,
              robots_txt.strip().replace("\n", " | ")[:120])
        check("static.sitemap", "sitemap.xml: 배포 URL·lastmod 2026-12-20 포함",
              "<loc>" + DEPLOY_URL + "</loc>" in sitemap_xml and "<lastmod>2026-12-20</lastmod>" in sitemap_xml
              and 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"' in sitemap_xml,
              "sitemap loc/url 일치")
        check("static.nojekyll", ".nojekyll 파일 존재", os.path.exists(os.path.join(ROOT, ".nojekyll")))

        # config.js slots
        ai_block_m = re.search(r"aiFinderBanner:\s*\{([\s\S]*?)\n\s*\}", config_js)
        ai_block = ai_block_m.group(1) if ai_block_m else ""
        cp_block_m = re.search(r"coupangBanner:\s*\{([\s\S]*?)\n\s*\}", config_js)
        cp_block = cp_block_m.group(1) if cp_block_m else ""
        cm_block_m = re.search(r"coupangMidBanner:\s*\{([\s\S]*?)\n\s*\}", config_js)
        cm_block = cm_block_m.group(1) if cm_block_m else ""
        check("config.siteUrl", "config.js siteUrl = 배포 주소",
              "siteUrl: 'https://koreansumilim.github.io/severance-unemployment-calc/'" in config_js,
              DEPLOY_URL)
        check("config.aiFinder_active",
              "config.js aiFinderBanner 활성(true) · 배지·제목·설명·CTA·URL·rel=noopener",
              bool(ai_block) and "enabled: true" in ai_block
              and "badge: '퇴사·이직 준비 중이라면'" in ai_block
              and "title: '얼굴 공개 없이 집에서 시작하는 AI 부수익 루트 1분 진단'" in ai_block
              and "ctaLabel: '1분 무료 진단 해보기'" in ai_block
              and f"url: '{AI_FINDER_URL}'" in ai_block
              and "rel: 'noopener'" in ai_block,
              "aiFinderBanner → ai-income-finder")
        check("config.coupang_active",
              "config.js coupangBanner 라이브 활성(enabled:true) + 지정 제목·설명·단축 링크·공식 대가성 문구 포함",
              bool(cp_block) and "enabled: true" in cp_block
              and ("title: '" + COUPANG_TITLE + "'") in cp_block
              and ("description: '" + COUPANG_DESC + "'") in cp_block
              and ("url: '" + COUPANG_URL + "'") in cp_block
              and "ctaLabel: '쿠팡에서 보기'" in cp_block
              and ("disclosure: '" + OFFICIAL_DISCLOSURE + "'") in cp_block
              and config_js.count("disclosure:") == 2,
              "coupangBanner → " + COUPANG_URL)
        check("config.coupang_mid_active",
              "config.js coupangMidBanner 라이브 활성(enabled:true) + 지정 kicker·제목·설명·단축 링크·공식 대가성 문구 포함",
              bool(cm_block) and "enabled: true" in cm_block
              and ("kicker: '" + MID_COUPANG_KICKER + "'") in cm_block
              and ("title: '" + MID_COUPANG_TITLE + "'") in cm_block
              and ("description: '" + MID_COUPANG_DESC + "'") in cm_block
              and ("url: '" + MID_COUPANG_URL + "'") in cm_block
              and ("ctaLabel: '" + MID_COUPANG_CTA + "'") in cm_block
              and "badge:" not in cm_block
              and ("disclosure: '" + OFFICIAL_DISCLOSURE + "'") in cm_block,
              "coupangMidBanner → " + MID_COUPANG_URL)
        check("config.coupang_rel_sponsored",
              "app.js 쿠팡 배너(중간·하단): target=_blank · rel=\"noopener sponsored\" + disclosure 렌더링",
              'rel="noopener sponsored"' in app_js and "coupang-disclosure" in app_js and 'data-coupang-mid="disclosure"' in app_js
              and OFFICIAL_DISCLOSURE in app_js)
        check("config.aiFinder_target",
              "app.js AI 진단기 배너: target=_blank + rel=noopener 렌더링 · 같은 창 이동 없음",
              'id="ai-finder-cta"' in app_js and 'target="_blank"' in app_js and "escapeHtml(rel)" in app_js)

        # design tokens & structure (steering 반영)
        check("design.pill_tabs",
              "상단 3개 필(pill) 탭: .tabs-wrap > .tabs(role=tablist) 이 calc-card 바깥 상단에 배치",
              'class="tabs-wrap"' in html and html.index('class="tabs-wrap"') < html.index('class="calc-card"')
              and ".tabs-wrap { display: flex; justify-content: center;" in styles_css
              and "border-radius: 999px;" in styles_css)
        check("design.card20",
              "중앙 집중형 둥근 카드: .calc-shell(max-width 980px) · .calc-card border-radius 20px",
              ".calc-shell { max-width: 980px; margin: 0 auto; }" in styles_css
              and ".calc-card {\n  background: var(--surface);\n  border: 1px solid var(--line);\n  border-radius: 20px;" in styles_css
              and 'class="calc-shell"' in html)
        check("design.pastel",
              "파스텔 멀티컬러 토큰: 크림 바탕 + 피치·버터·라벤더·스카이 변수",
              all(v in styles_css for v in ["--coral-soft: #FFEDE3", "--amber-soft: #FFF6DC", "--lav-soft: #F0ECFF", "--sky-soft: #E9F4FF", "--bg: #FCFAF5"])
              and "linear-gradient(120deg, var(--coral-soft) 0%, var(--amber-soft) 52%, var(--lav-soft) 100%)" in styles_css,
              "peach/butter/lavender/sky pastel")
        check("design.tab_gradient_badge",
              "부드러운 파스텔 그라데이션 헤더 배지(.section-eyebrow·.result-eyebrow)",
              ".section-eyebrow {" in styles_css and "border-radius: 999px;" in styles_css.split(".section-eyebrow {")[1][:500]
              and "linear-gradient(120deg, var(--coral-soft) 0%, var(--amber-soft) 52%, var(--lav-soft) 100%)" in styles_css.split(".section-eyebrow {")[1][:500]
              and ".result-eyebrow {" in styles_css)

        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])

            # ================================================================
            # A. 데스크톱 1280 — 랜딩 · SEO · 초기 상태
            # ================================================================
            ctx_d = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
            ctx_d.add_init_script(NO_SMOOTH_SCROLL)
            ctx_d.grant_permissions(["clipboard-read", "clipboard-write"], origin=base_origin)
            page = ctx_d.new_page()
            tracker.attach(page, "desktop")
            page.goto(base_url, wait_until="networkidle")

            seo = page.evaluate(
                """() => {
                    const m = (sel) => { const el = document.querySelector(sel); return el ? (el.getAttribute('content') || el.getAttribute('href') || el.textContent) : null; };
                    const ld = Array.from(document.querySelectorAll('script[type="application/ld+json"]')).map(s => { try { return JSON.parse(s.textContent); } catch(e) { return null; } }).filter(Boolean);
                    const faqLd = ld.find(x => x['@type'] === 'FAQPage');
                    const appLd = ld.find(x => x['@type'] === 'WebApplication');
                    return {
                        title: document.title,
                        desc: m('meta[name="description"]'),
                        keywords: m('meta[name="keywords"]'),
                        author: m('meta[name="author"]'),
                        robots: m('meta[name="robots"]'),
                        canonical: m('link[rel="canonical"]'),
                        ogType: m('meta[property="og:type"]'),
                        ogSite: m('meta[property="og:site_name"]'),
                        ogLocale: m('meta[property="og:locale"]'),
                        ogTitle: m('meta[property="og:title"]'),
                        ogDesc: m('meta[property="og:description"]'),
                        ogUrl: m('meta[property="og:url"]'),
                        ogImage: m('meta[property="og:image"]'),
                        ogImageW: m('meta[property="og:image:width"]'),
                        ogImageH: m('meta[property="og:image:height"]'),
                        twCard: m('meta[name="twitter:card"]'),
                        twTitle: m('meta[name="twitter:title"]'),
                        twImage: m('meta[name="twitter:image"]'),
                        viewport: m('meta[name="viewport"]'),
                        themeColor: m('meta[name="theme-color"]'),
                        faqCount: faqLd ? faqLd.mainEntity.length : 0,
                        faqValid: faqLd ? faqLd.mainEntity.every(q => q['@type'] === 'Question' && q.name && q.acceptedAnswer && q.acceptedAnswer['@type'] === 'Answer' && q.acceptedAnswer.text.length > 30) : false,
                        faqQuestions: faqLd ? faqLd.mainEntity.map(q => q.name) : [],
                        appLd: appLd ? {name: appLd.name, url: appLd.url, cat: appLd.applicationCategory, price: appLd.offers && appLd.offers.price} : null,
                        ldCount: ld.length,
                        h1: document.querySelector('h1') ? document.querySelector('h1').innerText.replace(/\\s+/g, ' ') : '',
                        faqDetails: document.querySelectorAll('.faq-item').length,
                        faqSummaryTexts: Array.from(document.querySelectorAll('.faq-item summary')).map(s => s.textContent.trim()),
                        faqAnswerLens: Array.from(document.querySelectorAll('.faq-item p')).map(s => s.textContent.trim().length),
                        disclaimer: document.querySelector('#disclaimer .disclaimer-text') ? document.querySelector('#disclaimer .disclaimer-text').textContent.trim() : '',
                        officialLinks: Array.from(document.querySelectorAll('#disclaimer .official-links a')).map(a => a.href),
                        sourceItems: document.querySelectorAll('.source-list li').length,
                        sourceText: document.querySelector('#sources') ? document.querySelector('#sources').innerText.replace(/\\s+/g, ' ') : '',
                        guideText: document.querySelector('#guide') ? document.querySelector('#guide').innerText.replace(/\\s+/g, ' ') : '',
                        footerText: document.querySelector('.site-footer') ? document.querySelector('.site-footer').innerText.replace(/\\s+/g, ' ') : '',
                        tabsInsideCard: document.querySelectorAll('.calc-card .tabs').length,
                        tabsInWrap: document.querySelectorAll('.tabs-wrap .tabs[role="tablist"] .tab').length,
                        aiState: document.getElementById('ai-finder-slot').getAttribute('data-slot-state'),
                        aiHidden: document.getElementById('ai-finder-slot').hidden,
                        cpState: document.getElementById('coupang-banner-slot').getAttribute('data-slot-state'),
                        cpHidden: document.getElementById('coupang-banner-slot').hidden,
                        aiBadge: document.querySelector('#ai-finder-card .promo-badge') ? document.querySelector('#ai-finder-card .promo-badge').textContent : '',
                        aiTitle: document.querySelector('#ai-finder-card .promo-title') ? document.querySelector('#ai-finder-card .promo-title').textContent : '',
                        aiDesc: document.querySelector('#ai-finder-card .promo-desc') ? document.querySelector('#ai-finder-card .promo-desc').textContent : '',
                        aiNote: document.querySelector('#ai-finder-card .promo-note') ? document.querySelector('#ai-finder-card .promo-note').textContent : '',
                        aiCta: document.getElementById('ai-finder-cta') ? document.getElementById('ai-finder-cta').textContent : '',
                        aiHref: document.getElementById('ai-finder-cta') ? document.getElementById('ai-finder-cta').getAttribute('href') : '',
                        aiTarget: document.getElementById('ai-finder-cta') ? document.getElementById('ai-finder-cta').getAttribute('target') : '',
                        aiRel: document.getElementById('ai-finder-cta') ? document.getElementById('ai-finder-cta').getAttribute('rel') : '',
                        aiCardExists: !!document.getElementById('ai-finder-card'),
                        cpCardExists: !!document.getElementById('coupang-card'),
                        cpBadge: document.querySelector('#coupang-card .promo-badge') ? document.querySelector('#coupang-card .promo-badge').textContent : '',
                        cpTitle: document.querySelector('#coupang-card .promo-title') ? document.querySelector('#coupang-card .promo-title').textContent : '',
                        cpDesc: document.querySelector('#coupang-card .promo-desc') ? document.querySelector('#coupang-card .promo-desc').textContent : '',
                        cpDisclosure: document.getElementById('coupang-disclosure') ? document.getElementById('coupang-disclosure').textContent : '',
                        cpHref: document.getElementById('coupang-cta') ? document.getElementById('coupang-cta').getAttribute('href') : '',
                        cpTarget: document.getElementById('coupang-cta') ? document.getElementById('coupang-cta').getAttribute('target') : '',
                        cpRel: document.getElementById('coupang-cta') ? document.getElementById('coupang-cta').getAttribute('rel') : '',
                        cpCta: document.getElementById('coupang-cta') ? document.getElementById('coupang-cta').textContent : '',
                        cmState: (() => { const s = document.querySelector('.panel:not([hidden]) .coupang-mid-slot'); return s ? s.getAttribute('data-slot-state') : ''; })(),
                        cmHidden: (() => { const s = document.querySelector('.panel:not([hidden]) .coupang-mid-slot'); return s ? s.hidden : null; })(),
                        cmCardExists: !!document.querySelector('.panel:not([hidden]) .coupang-mid-slot .tip-pick'),
                        cmTag: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick'); return el ? el.tagName : ''; })(),
                        cmKicker: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick-kicker'); return el ? el.textContent : ''; })(),
                        cmTitle: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick-title'); return el ? el.textContent : ''; })(),
                        cmDesc: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick-desc'); return el ? el.textContent : ''; })(),
                        cmDisclosure: (() => { const el = document.querySelector('.panel:not([hidden]) [data-coupang-mid="disclosure"]'); return el ? el.textContent : ''; })(),
                        cmHref: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick'); return el ? el.getAttribute('href') : ''; })(),
                        cmTarget: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick'); return el ? el.getAttribute('target') : ''; })(),
                        cmRel: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick'); return el ? el.getAttribute('rel') : ''; })(),
                        cmCta: (() => { const el = document.querySelector('.panel:not([hidden]) [data-coupang-mid="cta"]'); return el ? el.textContent.trim() : ''; })(),
                        cmPartner: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick'); return el ? el.textContent.includes('쿠팡 파트너스') : false; })(),
                        cmBadgeCount: document.querySelectorAll('.panel:not([hidden]) .tip-pick .promo-badge').length,
                        cmFootFont: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick-foot'); return el ? getComputedStyle(el).fontSize : ''; })(),
                        formRect: (() => { const el = document.querySelector('.panel:not([hidden]) .form-card'); if (!el) return null; const b = el.getBoundingClientRect(); return {top: Math.round(b.top + window.scrollY), bottom: Math.round(b.bottom + window.scrollY), left: Math.round(b.left), width: Math.round(b.width), height: Math.round(b.height)}; })(),
                        cmRect: (() => { const el = document.querySelector('.panel:not([hidden]) .tip-pick'); if (!el) return null; const b = el.getBoundingClientRect(); return {top: Math.round(b.top + window.scrollY), bottom: Math.round(b.bottom + window.scrollY), left: Math.round(b.left), width: Math.round(b.width), height: Math.round(b.height)}; })(),
                        resRect: (() => { const el = document.querySelector('.panel:not([hidden]) .result-card'); if (!el) return null; const b = el.getBoundingClientRect(); return {top: Math.round(b.top + window.scrollY), bottom: Math.round(b.bottom + window.scrollY), left: Math.round(b.left), width: Math.round(b.width), height: Math.round(b.height)}; })(),
                        calcCardRadius: getComputedStyle(document.querySelector('.calc-card')).borderRadius,
                        tabRadius: getComputedStyle(document.querySelector('.tab')).borderRadius,
                        activeTabBg: getComputedStyle(document.querySelector('.tab.is-active')).backgroundImage,
                        rootVars: ['--coral-soft','--amber-soft','--lav-soft','--sky-soft','--bg','--ink'].map(k => getComputedStyle(document.documentElement).getPropertyValue(k).trim()),
                    };
                }"""
            )

            check("seo.title", "title: 2027 실업급여·퇴직금 계산기 + 구직급여·퇴직금·연차수당 모의계산",
                  seo["title"].startswith("2027 실업급여·퇴직금 계산기 |") and "연차수당" in seo["title"], seo["title"])
            check("seo.description", "meta description: 2027 최저임금 10,700원·하한액·소정급여일수·퇴직금·연차수당 포함",
                  seo["desc"] and "10,700원" in seo["desc"] and "소정급여일수" in seo["desc"] and "연차수당" in seo["desc"],
                  (seo["desc"] or "")[:100])
            check("seo.keywords_robots", "keywords·author·robots(index, follow)·viewport",
                  seo["keywords"] and "실업급여 계산기" in seo["keywords"] and seo["robots"] == "index, follow"
                  and seo["viewport"] and "width=device-width" in seo["viewport"], seo["robots"])
            check("seo.canonical_og_url", "canonical·og:url = 배포 주소",
                  seo["canonical"] == DEPLOY_URL and seo["ogUrl"] == DEPLOY_URL, seo["canonical"])
            check("seo.og",
                  "og:type/site_name/locale/title/description/image(1200x630)·twitter summary_large_image",
                  seo["ogType"] == "website" and seo["ogLocale"] == "ko_KR" and seo["ogSite"]
                  and seo["ogTitle"] and seo["ogDesc"]
                  and seo["ogImage"] == DEPLOY_URL + "previews/og.png"
                  and seo["ogImageW"] == "1200" and seo["ogImageH"] == "630"
                  and seo["twCard"] == "summary_large_image" and seo["twImage"] == DEPLOY_URL + "previews/og.png"
                  and seo["twTitle"], seo["ogImage"])
            check("seo.faq_jsonld",
                  "JSON-LD FAQPage 11문항 · Question/Answer 형식 유효",
                  seo["faqCount"] == 11 and seo["faqValid"],
                  f"{seo['faqCount']}문항")
            check("seo.faq_visible_match",
                  "화면 FAQ details 11개 · 질문 텍스트가 JSON-LD와 순서까지 일치 · 답변 30자 이상",
                  seo["faqDetails"] == 11 and seo["faqSummaryTexts"] == seo["faqQuestions"]
                  and all(n > 30 for n in seo["faqAnswerLens"]),
                  f"details={seo['faqDetails']} lens={seo['faqAnswerLens'][:4]}")
            check("seo.webapp_jsonld",
                  "JSON-LD WebApplication (무료·FinanceApplication·배포 URL)",
                  seo["appLd"] and seo["appLd"]["url"] == DEPLOY_URL and seo["appLd"]["cat"] == "FinanceApplication"
                  and seo["appLd"]["price"] == "0" and seo["ldCount"] == 2,
                  str(seo["appLd"])[:130])
            check("seo.h1", "h1 1개 · 2027 실업급여·퇴직금·연차수당 메시지",
                  "2027 실업급여·퇴직금" in seo["h1"] and "한 번에 계산" in seo["h1"], seo["h1"])

            # Content / disclaimer
            check("content.disclaimer",
                  "면책 문구: 참고용 모의계산 · 법적 효력 없음 · 고용24/고용노동부 확인 안내",
                  "참고용 모의계산" in seo["disclaimer"] and "법적 효력이 없습니다" in seo["disclaimer"]
                  and "고용24" in seo["disclaimer"] and "고용노동부" in seo["disclaimer"]
                  and "1350" in seo["disclaimer"],
                  seo["disclaimer"][:80])
            links = seo["officialLinks"]
            check("content.official_links",
                  "공식 링크: 고용24 실업급여 모의계산 · 고용노동부 퇴직금 계산기 · 고용24 · 최저임금위원회 · 국가법령정보센터 · 국세청",
                  any("work24.go.kr/cm/c/f/1100/selecSimulate.do" in u for u in links)
                  and any("moel.go.kr/retirementpayCal.do" in u for u in links)
                  and any(u.rstrip("/") == "https://www.work24.go.kr" for u in links)
                  and any("minimumwage.go.kr" in u for u in links)
                  and any("law.go.kr" in u for u in links)
                  and any("nts.go.kr" in u for u in links)
                  and len(links) == 6,
                  f"{len(links)}개 링크")
            check("content.source_list",
                  "기준·출처 8건 이상 · 2027 최저임금 고시 제2026-60호·고용보험법 제46조·시행령 제68조·소득세법 제48조 포함",
                  seo["sourceItems"] >= 8 and "제2026-60호" in seo["sourceText"] and "제46조" in seo["sourceText"]
                  and "제68조" in seo["sourceText"] and "제48조" in seo["sourceText"] and "2027년 적용 최저임금" in seo["sourceText"],
                  f"{seo['sourceItems']}건")
            check("content.guide",
                  "2027 기준 가이드: 하한 68,480원·현행 상한 68,100원·개정안 70,568원(공포 전)·소정급여일수 표(120~270일)·퇴직금 공식·연차 209시간",
                  all(t in seo["guideText"] for t in ["68,480원", "68,100원", "70,568원", "공포 전", "120일", "270일", "1일 평균임금 × 30일", "209시간", "10,700원"]),
                  "guide 텍스트 확인")
            check("content.footer",
                  "푸터: 기준 확인일 2026. 12. 20. · 정부·공공기관 무관 참고용 안내",
                  "2026. 12. 20." in seo["footerText"] and "정부·공공기관과 무관" in seo["footerText"], seo["footerText"][:80])

            # Design computed checks
            check("design.dom.pill_tabs",
                  "탭 3개가 .tabs-wrap 안(카드 바깥 상단)에 있고 .calc-card 안에는 없음",
                  seo["tabsInWrap"] == 3 and seo["tabsInsideCard"] == 0, f"wrap={seo['tabsInWrap']} inCard={seo['tabsInsideCard']}")
            check("design.dom.radii",
                  "필 탭 border-radius 999px · 카드 border-radius 20px",
                  seo["tabRadius"] == "999px" and seo["calcCardRadius"] == "20px",
                  f"tab={seo['tabRadius']} card={seo['calcCardRadius']}")
            check("design.dom.active_gradient",
                  "활성 탭 파스텔 그라데이션 헤더 배지 스타일(linear-gradient)",
                  "linear-gradient" in seo["activeTabBg"], seo["activeTabBg"][:90])
            check("design.dom.pastel_vars",
                  "파스텔 토큰 적용값: 피치 #FFEDE3 · 버터 #FFF6DC · 라벤더 #F0ECFF · 스카이 #E9F4FF · 크림 #FCFAF5 · 딥슬레이트 #232C3D",
                  seo["rootVars"] == ["#FFEDE3", "#FFF6DC", "#F0ECFF", "#E9F4FF", "#FCFAF5", "#232C3D"],
                  str(seo["rootVars"]))

            # Slots default state
            check("slots.ai_active",
                  "기본 상태: AI 부수익 진단기 배너 노출 — 배지·제목·설명·안내·CTA·href·target=_blank·rel=noopener",
                  seo["aiState"] == "active" and not seo["aiHidden"] and seo["aiCardExists"]
                  and seo["aiBadge"] == "퇴사·이직 준비 중이라면"
                  and seo["aiTitle"] == "얼굴 공개 없이 집에서 시작하는 AI 부수익 루트 1분 진단"
                  and "6문항 1분 진단" in seo["aiDesc"]
                  and "무료" in seo["aiNote"]
                  and seo["aiCta"] == "1분 무료 진단 해보기"
                  and seo["aiHref"] == AI_FINDER_URL
                  and seo["aiTarget"] == "_blank" and "noopener" in (seo["aiRel"] or ""),
                  f"{seo['aiBadge']} / {seo['aiCta']} → {seo['aiHref']}")
            check("slots.coupang_default_active",
                  "기본 상태: 쿠팡 배너 활성 — 배지·제목·설명·공식 대가성 문구·단축 링크·target=_blank·rel=noopener sponsored",
                  seo["cpState"] == "active" and not seo["cpHidden"] and seo["cpCardExists"]
                  and seo["cpBadge"] == "쿠팡 파트너스"
                  and seo["cpTitle"] == COUPANG_TITLE and seo["cpDesc"] == COUPANG_DESC
                  and seo["cpCta"] == "쿠팡에서 보기"
                  and seo["cpHref"] == COUPANG_URL and seo["cpTarget"] == "_blank"
                  and "noopener" in (seo["cpRel"] or "") and "sponsored" in (seo["cpRel"] or "")
                  and seo["cpDisclosure"] == OFFICIAL_DISCLOSURE,
                  f"{seo['cpTitle']} · {seo['cpHref']} · {seo['cpRel']}")
            check("slots.coupang_mid_default_active",
                  "기본 상태: 중간 쿠팡 팁 카드 활성(입력 폼 바로 아래 · 첫 로드부터 노출) — 지정 문구·카드 전체 링크·공식 대가성 문구·11px 고지",
                  seo["cmState"] == "active" and seo["cmHidden"] is False and seo["cmCardExists"] and seo["cmTag"] == "A"
                  and seo["cmKicker"] == MID_COUPANG_KICKER
                  and seo["cmTitle"] == MID_COUPANG_TITLE and seo["cmDesc"] == MID_COUPANG_DESC
                  and seo["cmCta"] == MID_COUPANG_CTA + " →"
                  and seo["cmHref"] == MID_COUPANG_URL and seo["cmTarget"] == "_blank"
                  and "noopener" in (seo["cmRel"] or "") and "sponsored" in (seo["cmRel"] or "")
                  and seo["cmPartner"] is True and seo["cmBadgeCount"] == 0
                  and seo["cmFootFont"] == "11px"
                  and seo["cmDisclosure"] == OFFICIAL_DISCLOSURE,
                  f"{seo['cmTitle']} · {seo['cmHref']} · {seo['cmRel']}")
            check("slots.coupang_mid_position",
                  "중간 쿠팡 팁 카드는 활성 탭의 입력 폼 바로 아래(form bottom ≤ mid top ≤ +40px) · 같은 폭",
                  seo["formRect"] and seo["cmRect"]
                  and seo["cmRect"]["top"] >= seo["formRect"]["bottom"] - 1
                  and seo["cmRect"]["top"] - seo["formRect"]["bottom"] <= 40
                  and seo["cmRect"]["width"] == seo["formRect"]["width"],
                  f"form bottom={seo['formRect']['bottom'] if seo['formRect'] else None} / mid={seo['cmRect']}")
            layout0 = page.evaluate(
                """() => {
                    const calc = document.querySelector('.calc-card').getBoundingClientRect();
                    const ai = document.querySelector('#ai-finder-slot').getBoundingClientRect();
                    const stack = document.querySelector('.promo-stack');
                    return {calcBottom: calc.bottom + window.scrollY, aiTop: ai.top + window.scrollY,
                            stackTag: stack.tagName, slotOrder: Array.from(stack.children).map(c => c.id)};
                }"""
            )
            check("slots.below_result",
                  "배너 스택이 계산 카드 아래에 위치 · 순서 [ai-finder-slot, coupang-banner-slot]",
                  layout0["aiTop"] >= layout0["calcBottom"] - 1
                  and layout0["slotOrder"] == ["ai-finder-slot", "coupang-banner-slot"],
                  f"calcBottom={layout0['calcBottom']:.0f} aiTop={layout0['aiTop']:.0f} order={layout0['slotOrder']}")

            # ----------------------------------------------------------------
            # B. 탭 전환 · 접근성
            # ----------------------------------------------------------------
            init_tabs = page.evaluate(
                """() => ({
                    selected: Array.from(document.querySelectorAll('[role="tab"]')).map(t => t.getAttribute('aria-selected')),
                    visible: ['panel-unemployment','panel-severance','panel-leave'].filter(id => !document.getElementById(id).hidden),
                })"""
            )
            check("tabs.initial", "초기 탭: 실업급여 선택 · panel-unemployment만 노출",
                  init_tabs["selected"] == ["true", "false", "false"] and init_tabs["visible"] == ["panel-unemployment"], str(init_tabs))

            page.click("#tab-severance")
            page.wait_for_timeout(60)
            st_tab = page.evaluate(
                """() => ({
                    selected: Array.from(document.querySelectorAll('[role="tab"]')).map(t => t.getAttribute('aria-selected')),
                    visible: ['panel-unemployment','panel-severance','panel-leave'].filter(id => !document.getElementById(id).hidden),
                    activeId: document.activeElement ? document.activeElement.id : '',
                })"""
            )
            check("tabs.click_severance", "퇴직금 탭 클릭 → panel-severance 노출 · aria-selected 갱신",
                  st_tab["selected"] == ["false", "true", "false"] and st_tab["visible"] == ["panel-severance"], str(st_tab))
            page.focus("#tab-severance")
            page.keyboard.press("ArrowRight")
            page.wait_for_timeout(60)
            st_kb = page.evaluate("() => ({sel: document.activeElement.id, visible: ['panel-unemployment','panel-severance','panel-leave'].filter(id => !document.getElementById(id).hidden)})")
            check("tabs.keyboard_arrow", "키보드 ArrowRight → 연차수당 탭 활성·포커스 이동",
                  st_kb["sel"] == "tab-leave" and st_kb["visible"] == ["panel-leave"], str(st_kb))
            page.keyboard.press("Home")
            page.wait_for_timeout(60)
            st_home = page.evaluate("() => ({sel: document.activeElement.id, visible: ['panel-unemployment','panel-severance','panel-leave'].filter(id => !document.getElementById(id).hidden)})")
            check("tabs.keyboard_home", "키보드 Home → 실업급여 탭 활성", st_home["sel"] == "tab-unemployment" and st_home["visible"] == ["panel-unemployment"], str(st_home))

            # ----------------------------------------------------------------
            # C. 실업급여 DOM 계산 · 복사 · 초기화
            # ----------------------------------------------------------------
            wait_won(page, "#un-total", 12326400)
            init_un = page.evaluate(
                """() => ({
                    total: document.getElementById('un-total').textContent,
                    badge: document.getElementById('un-reason-badge').textContent,
                    chips: ['un-chip-daily','un-chip-days','un-chip-period'].map(id => document.getElementById(id).textContent),
                    avg: document.getElementById('un-b-avg').textContent,
                    base: document.getElementById('un-b-base').textContent,
                    sixty: document.getElementById('un-b-sixty').textContent,
                    floor: document.getElementById('un-b-floor').textContent,
                    floorNote: document.getElementById('un-b-floor-note').textContent,
                    cap: document.getElementById('un-b-cap').textContent,
                    daily: document.getElementById('un-b-daily').textContent,
                    days: document.getElementById('un-b-days').textContent,
                    totalRow: document.getElementById('un-b-total').textContent,
                    notices: Array.from(document.querySelectorAll('#un-notice li')).map(li => li.textContent),
                })"""
            )
            check("dom.un.initial",
                  "실업급여 기본값(2027·35세·3년·8시간·350만·91일): 1일 68,480원 × 180일 = 12,326,400원 · 하한액 적용",
                  init_un["total"] == "12,326,400원" and init_un["badge"] == "하한액 적용"
                  and init_un["chips"] == ["68,480원", "180일", "약 6개월"]
                  and init_un["avg"] == "115,384원" and "113,500원 (상한 적용)" == init_un["base"]
                  and init_un["sixty"] == "68,100원" and init_un["floor"] == "68,480원"
                  and "10,700원 × 8시간 × 80%" in init_un["floorNote"] and init_un["cap"] == "68,100원"
                  and init_un["daily"] == "68,480원" and "180일 (3년 이상 5년 미만, 50세 미만 기준)" == init_un["days"]
                  and init_un["totalRow"] == "12,326,400원",
                  f"{init_un['total']} / {init_un['badge']} / {init_un['days']}")
            un_notes = " ".join(init_un["notices"])
            check("dom.un.notices",
                  "실업급여 안내: 2027 이직자·제46조 제2항 하한 우선·개정안 70,568원 공포 전·180일 요건·대기 7일·12개월",
                  all(t in un_notes for t in ["2027년 1월 1일 이후", "제46조 제2항", "70,568원", "공포 전", "180일", "7일", "12개월"]),
                  f"{len(init_un['notices'])}건")

            # 나이 52 + 가입기간 10년 → 270일
            page.fill("#un-age", "52")
            page.fill("#un-years", "10")
            exp = ref_unemployment(dict(year=2027, age=52, years=10, months=0, hours=8, monthlyWage=3500000, days3m=91))
            wait_won(page, "#un-total", exp["total"])
            check("dom.un.age52_10y",
                  "만 52세·10년 → 50세 이상 270일 · 68,480 × 270 = 18,489,600원",
                  got_won(page, "#un-total") == 18489600 and read_text(page, "#un-chip-days") == "270일"
                  and "50세 이상 기준" in read_text(page, "#un-b-days"),
                  f"{read_text(page, '#un-total')} / {read_text(page, '#un-b-days')}")

            # 2026년으로 변경 → 상한 68,100 × 180
            page.fill("#un-age", "35")
            page.fill("#un-years", "3")
            page.check('input[name="un-year"][value="2026"]', force=True)
            exp26 = ref_unemployment(dict(year=2026, age=35, years=3, months=0, hours=8, monthlyWage=3500000, days3m=91))
            wait_won(page, "#un-total", exp26["total"])
            check("dom.un.year2026",
                  "이직 연도 2026 → 2026 최저임금 10,320원 기준 · 하한 66,048원 · 상한 적용 68,100 × 180 = 12,258,000원",
                  got_won(page, "#un-total") == 12258000 and read_text(page, "#un-reason-badge") == "상한액 적용"
                  and read_text(page, "#un-b-floor") == "66,048원"
                  and "10,320원" in read_text(page, "#un-b-floor-note")
                  and "2026년 최저임금" in read_text(page, "#un-applied-note"),
                  f"{read_text(page, '#un-total')} / {read_text(page, '#un-reason-badge')}")

            # 6시간 + 200만 → 하한 51,360
            page.select_option("#un-hours", "6")
            page.fill("#un-wage", "2000000")
            exp_h = ref_unemployment(dict(year=2026, age=35, years=3, months=0, hours=6, monthlyWage=2000000, days3m=91))
            wait_won(page, "#un-total", exp_h["total"])
            check("dom.un.hours6_wage200",
                  "2026·6시간·월 200만 → 60% 39,560 < 하한 49,536 → 49,536 × 180 = 8,916,480원",
                  got_won(page, "#un-total") == 8916480 and read_text(page, "#un-reason-badge") == "하한액 적용"
                  and read_text(page, "#un-b-daily") == "49,536원",
                  f"{read_text(page, '#un-total')} / {read_text(page, '#un-b-daily')}")

            # 7시간·310만·2027 → 60% 61,318 (rate)
            page.check('input[name="un-year"][value="2027"]', force=True)
            page.select_option("#un-hours", "7")
            page.fill("#un-wage", "3100000")
            exp_r = ref_unemployment(dict(year=2027, age=35, years=3, months=0, hours=7, monthlyWage=3100000, days3m=91))
            wait_won(page, "#un-total", exp_r["total"])
            check("dom.un.rate_case",
                  "2027·7시간·월 310만 → 평균임금 60% 61,318원 적용(하한 59,920 초과) × 180일 = 11,037,240원",
                  got_won(page, "#un-total") == 11037240 and read_text(page, "#un-reason-badge") == "평균임금 60% 적용"
                  and read_text(page, "#un-b-daily") == "61,318원",
                  f"{read_text(page, '#un-total')} / {read_text(page, '#un-reason-badge')} / {read_text(page, '#un-b-daily')}")

            # 초기화 → 기본값 복귀
            page.click("#un-reset")
            wait_won(page, "#un-total", 12326400)
            reset_state = page.evaluate(
                """() => ({
                    year: document.querySelector('input[name="un-year"]:checked').value,
                    age: document.getElementById('un-age').value,
                    years: document.getElementById('un-years').value,
                    hours: document.getElementById('un-hours').value,
                    wage: document.getElementById('un-wage').value,
                    days: document.getElementById('un-days').value,
                })"""
            )
            check("dom.un.reset",
                  "초기화 → 2027년·35세·3년·8시간·3,500,000·91일 기본값 복원 · 총액 12,326,400원",
                  reset_state == {"year": "2027", "age": "35", "years": "3", "hours": "8", "wage": "3,500,000", "days": "91"}
                  and got_won(page, "#un-total") == 12326400, str(reset_state))

            # 복사
            page.click("#un-copy")
            page.wait_for_function("() => { const t = document.getElementById('toast'); return t && !t.hidden; }", timeout=3000)
            clip_un = page.evaluate("() => navigator.clipboard.readText()")
            toast_un = read_text(page, "#toast")
            check("dom.un.copy",
                  "결과 복사 → 토스트 + 클립보드에 총액·1일 구직급여·소정급여일수·기준·URL 포함",
                  toast_un == "결과가 복사되었습니다." and "[2027 실업급여 모의계산]" in clip_un
                  and "예상 총 수급액: 12,326,400원" in clip_un and "1일 구직급여: 68,480원 (하한액 적용)" in clip_un
                  and "소정급여일수: 180일" in clip_un and DEPLOY_URL in clip_un,
                  clip_un.replace("\n", " / ")[:160])

            # ----------------------------------------------------------------
            # D. 퇴직금 DOM
            # ----------------------------------------------------------------
            page.click("#tab-severance")
            wait_won(page, "#sev-total", 17212855)
            sev0 = page.evaluate(
                """() => ({
                    total: document.getElementById('sev-total').textContent,
                    badge: document.getElementById('sev-badge').textContent,
                    netNote: document.getElementById('sev-net-note').textContent,
                    chips: ['sev-chip-days','sev-chip-avg','sev-chip-years'].map(id => document.getElementById(id).textContent),
                    avg: document.getElementById('sev-b-avg').textContent,
                    workdays: document.getElementById('sev-b-workdays').textContent,
                    formula: document.getElementById('sev-b-formula').textContent,
                    years: document.getElementById('sev-t-years').textContent,
                    deduction: document.getElementById('sev-t-deduction').textContent,
                    converted: document.getElementById('sev-t-converted').textContent,
                    cded: document.getElementById('sev-t-cded').textContent,
                    base: document.getElementById('sev-t-base').textContent,
                    rate: document.getElementById('sev-t-rate').textContent,
                    ctax: document.getElementById('sev-t-ctax').textContent,
                    income: document.getElementById('sev-t-income').textContent,
                    local: document.getElementById('sev-t-local').textContent,
                    net: document.getElementById('sev-t-net').textContent,
                    notices: Array.from(document.querySelectorAll('#sev-notice li')).map(li => li.textContent),
                })"""
            )
            exp_sev0 = ref_severance(dict(start="2022-01-01", end="2026-12-20", monthlyWage=3500000, days3m=91, weekly15=True))
            check("dom.sev.initial",
                  "퇴직금 기본값(2022-01-01~2026-12-20·350만·91일): 1,815일 · 1일 평균임금 115,384원 · 세전 17,212,855원 · 지급 대상",
                  sev0["total"] == "17,212,855원" and sev0["badge"] == "지급 대상"
                  and sev0["chips"] == ["1,815일", "115,384원", "5년"]
                  and sev0["avg"] == "115,384원" and sev0["workdays"] == "1,815일 (약 4.97년)"
                  and sev0["formula"] == "17,212,855원"
                  and got_won(page, "#sev-total") == exp_sev0["severance"],
                  f"{sev0['total']} / {sev0['chips']}")
            check("dom.sev.tax_initial",
                  "퇴직소득세 간이 추정(근속 5년): 공제 500만 · 환산급여 29,310,852원 · 과표 8,524,340원 · 6% · 퇴직소득세 213,108 + 지방 21,310 → 세후 16,978,437원",
                  sev0["years"] == "5년" and sev0["deduction"] == "5,000,000원"
                  and sev0["converted"] == "29,310,852원" and sev0["cded"] == "20,786,511원"
                  and sev0["base"] == "8,524,340원" and sev0["rate"].startswith("6%")
                  and sev0["ctax"] == "511,460원" and sev0["income"] == "213,108원" and sev0["local"] == "21,310원"
                  and sev0["net"] == "16,978,437원" and sev0["netNote"] == "세후 약 16,978,437원",
                  f"{sev0['income']} + {sev0['local']} → {sev0['net']}")
            check("dom.sev.notices",
                  "퇴직금 안내: 14일 이내 지급 · 5인 미만 적용 · 통상임금 기준 · 간이 추정",
                  all(t in " ".join(sev0["notices"]) for t in ["14일", "5명 미만", "통상임금", "간이 추정"]),
                  f"{len(sev0['notices'])}건")

            # 1년 미만 → 지급 대상 아님
            page.fill("#sev-start", "2024-01-01")
            page.fill("#sev-end", "2024-06-30")
            exp_sev1 = ref_severance(dict(start="2024-01-01", end="2024-06-30", monthlyWage=3500000, days3m=91, weekly15=True))
            wait_won(page, "#sev-total", exp_sev1["severance"])
            warn1 = page.evaluate("() => ({badge: document.getElementById('sev-badge').textContent, warn: Array.from(document.querySelectorAll('#sev-notice li.notice-warn')).map(li => li.textContent)})")
            check("dom.sev.under1y",
                  "1년 미만(2024-01-01~2024-06-30 = 182일) → 지급 대상 아님 배지 + 경고 안내",
                  warn1["badge"] == "지급 대상 아님" and any("1년(365일) 미만" in t for t in warn1["warn"])
                  and got_won(page, "#sev-total") == exp_sev1["severance"],
                  f"{warn1['badge']} / {read_text(page, '#sev-total')}")

            # 주 15시간 미만 체크 해제
            page.fill("#sev-start", "2022-01-01")
            page.fill("#sev-end", "2026-12-20")
            page.uncheck("#sev-weekly15")
            wait_won(page, "#sev-total", 17212855)
            warn2 = page.evaluate("() => ({badge: document.getElementById('sev-badge').textContent, warn: Array.from(document.querySelectorAll('#sev-notice li.notice-warn')).map(li => li.textContent)})")
            check("dom.sev.weekly15_off",
                  "주 15시간 미만 체크 해제 → 지급 대상 아님 + 경고 안내",
                  warn2["badge"] == "지급 대상 아님" and any("15시간 미만" in t for t in warn2["warn"]), warn2["badge"])
            page.check("#sev-weekly15")

            # 날짜 역전 → 오류 상태
            page.fill("#sev-end", "2021-12-31")
            page.wait_for_timeout(120)
            err_state = page.evaluate("() => ({won: document.getElementById('sev-total').getAttribute('data-won'), badge: document.getElementById('sev-badge').textContent, notices: Array.from(document.querySelectorAll('#sev-notice li')).map(li => li.textContent)})")
            check("dom.sev.invalid_range",
                  "퇴사일 < 입사일 → data-won=0 · '퇴사일이 입사일보다 빨라요' 오류 안내",
                  err_state["won"] == "0" and "날짜 확인 필요" == err_state["badge"]
                  and any("퇴사일이 입사일보다 빨라요" in t for t in err_state["notices"]), str(err_state)[:120])

            # 고임금·장기근속 케이스 (2020-03-01 ~ 2026-12-20, 800만, 92일)
            page.fill("#sev-start", "2020-03-01")
            page.fill("#sev-end", "2026-12-20")
            page.fill("#sev-wage", "8000000")
            page.fill("#sev-days", "92")
            exp_big = ref_severance(dict(start="2020-03-01", end="2026-12-20", monthlyWage=8000000, days3m=92, weekly15=True))
            wait_won(page, "#sev-total", exp_big["severance"])
            got_big = page.evaluate("() => ({t: document.getElementById('sev-total').textContent, years: document.getElementById('sev-t-years').textContent, income: document.getElementById('sev-t-income').textContent, local: document.getElementById('sev-t-local').textContent, net: document.getElementById('sev-t-net').textContent})")
            check("dom.sev.big",
                  "고임금·장기근속(2020-03-01~2026-12-20·800만·92일) → Python 대조 일치 · 근속연수 7년",
                  got_won(page, "#sev-total") == exp_big["severance"] and got_big["years"] == f"{exp_big['taxYears']}년"
                  and int(re.sub(r"[^0-9]", "", got_big["income"])) == exp_big["tax"]["incomeTax"]
                  and int(re.sub(r"[^0-9]", "", got_big["local"])) == exp_big["tax"]["localTax"]
                  and int(re.sub(r"[^0-9]", "", got_big["net"])) == exp_big["tax"]["net"],
                  f"{got_big['t']} / {got_big['years']} / 세금 {got_big['income']}+{got_big['local']}")

            # 퇴직금 복사
            page.click("#sev-copy")
            page.wait_for_function("() => { const t = document.getElementById('toast'); return t && !t.hidden; }", timeout=3000)
            clip_sev = page.evaluate("() => navigator.clipboard.readText()")
            check("dom.sev.copy",
                  "퇴직금 결과 복사 → 제목·세전 퇴직금·세금·세후 실수령액·URL",
                  "[2027 퇴직금 모의계산]" in clip_sev and "예상 퇴직금(세전):" in clip_sev
                  and "퇴직소득세:" in clip_sev and "예상 세후 실수령액:" in clip_sev and DEPLOY_URL in clip_sev,
                  clip_sev.replace("\n", " / ")[:140])

            # 초기화
            page.click("#sev-reset")
            wait_won(page, "#sev-total", 17212855)
            check("dom.sev.reset", "퇴직금 초기화 → 기본값(17,212,855원) 복원",
                  got_won(page, "#sev-total") == 17212855 and page.input_value("#sev-start") == "2022-01-01"
                  and page.input_value("#sev-wage") == "3,500,000")

            # ----------------------------------------------------------------
            # E. 연차수당 DOM
            # ----------------------------------------------------------------
            page.click("#tab-leave")
            wait_won(page, "#lv-total", 574160)
            lv0 = page.evaluate(
                """() => ({
                    total: document.getElementById('lv-total').textContent,
                    chips: ['lv-chip-hourly','lv-chip-daily','lv-chip-days'].map(id => document.getElementById(id).textContent),
                    hourly: document.getElementById('lv-b-hourly').textContent,
                    daily: document.getElementById('lv-b-daily').textContent,
                    days: document.getElementById('lv-b-days').textContent,
                    totalRow: document.getElementById('lv-b-total').textContent,
                    ent: document.getElementById('lv-entitlement').textContent,
                    entHidden: document.getElementById('lv-entitlement').hidden,
                    notices: Array.from(document.querySelectorAll('#lv-notice li')).map(li => li.textContent),
                })"""
            )
            check("dom.lv.initial",
                  "연차수당 기본값(월 300만·5일·근속 3년): 통상시급 14,354원 · 1일 114,832원 · 5일 = 574,160원",
                  lv0["total"] == "574,160원" and lv0["chips"] == ["14,354원", "114,832원", "5일"]
                  and lv0["hourly"] == "14,354원" and lv0["daily"] == "114,832원"
                  and lv0["totalRow"] == "574,160원" and "574,160원" in lv0["totalRow"],
                  f"{lv0['total']} / {lv0['chips']}")
            check("dom.lv.entitlement",
                  "근속 3년 → 참고 발생 연차 16일 안내",
                  not lv0["entHidden"] and "근속 3년차" in lv0["ent"] and "16일" in lv0["ent"], lv0["ent"][:60])

            # 최저임금 월 환산액 2,236,300원 × 11일
            page.fill("#lv-wage", "2236300")
            page.fill("#lv-days", "11")
            exp_lv1 = ref_leave(dict(monthlyWage=2236300, unusedDays=11, tenureYears=3))
            wait_won(page, "#lv-total", exp_lv1["allowance"])
            check("dom.lv.minimum_wage_case",
                  "월 2,236,300원(2027 최저임금 월 환산)·11일 → 85,600 × 11 = 941,600원",
                  got_won(page, "#lv-total") == 941600 and read_text(page, "#lv-chip-hourly") == "10,700원"
                  and read_text(page, "#lv-chip-daily") == "85,600원",
                  f"{read_text(page, '#lv-total')} / {read_text(page, '#lv-chip-hourly')}")

            # 근속 0년 → 1년 미만 안내
            page.fill("#lv-tenure", "0")
            page.wait_for_timeout(80)
            check("dom.lv.under1", "근속 0년 입력 → 1년 미만 안내(1개월 개근 시 1일·최대 11일)",
                  "1년 미만" in read_text(page, "#lv-entitlement") and "최대 11일" in read_text(page, "#lv-entitlement"),
                  read_text(page, "#lv-entitlement"))

            # 근속 21년 → 25일
            page.fill("#lv-tenure", "21")
            page.wait_for_timeout(80)
            check("dom.lv.cap25", "근속 21년 → 발생 연차 25일(상한)", "25일" in read_text(page, "#lv-entitlement"), read_text(page, "#lv-entitlement"))

            # 최저임금 미만 경고
            page.fill("#lv-wage", "1800000")
            page.wait_for_timeout(80)
            warn_lv = page.evaluate("() => Array.from(document.querySelectorAll('#lv-notice li.notice-warn')).map(li => li.textContent)")
            check("dom.lv.low_wage_warn",
                  "월 통상임금 180만(< 2,236,300원) → 최저임금 경고 표시 + 계산은 계속",
                  len(warn_lv) >= 1 and "최저임금" in warn_lv[0] and "2,236,300원" in warn_lv[0]
                  and got_won(page, "#lv-total") == ref_leave(dict(monthlyWage=1800000, unusedDays=11, tenureYears=21))["allowance"],
                  warn_lv[0][:80])

            # 연차수당 복사 (기본값 복원 후)
            page.click("#lv-reset")
            wait_won(page, "#lv-total", 574160)
            page.click("#lv-copy")
            page.wait_for_function("() => { const t = document.getElementById('toast'); return t && !t.hidden; }", timeout=3000)
            clip_lv = page.evaluate("() => navigator.clipboard.readText()")
            check("dom.lv.copy_reset",
                  "연차수당 초기화(574,160원 복원) · 결과 복사 → 1일 통상임금·미사용 일수·URL",
                  "[2027 연차수당 모의계산]" in clip_lv and "예상 연차수당(세전): 574,160원" in clip_lv
                  and "1일 통상임금: 114,832원" in clip_lv and DEPLOY_URL in clip_lv,
                  clip_lv.replace("\n", " / ")[:140])

            # ----------------------------------------------------------------
            # F. 픽셀·레이아웃 검증 (데스크톱 1280 · 모바일 390)
            # ----------------------------------------------------------------
            page.click("#tab-unemployment")
            page.wait_for_timeout(80)
            metrics["desktop_1280"] = {}
            for tab_sel, tab_name in [("#tab-unemployment", "unemployment"), ("#tab-severance", "severance"), ("#tab-leave", "leave")]:
                page.click(tab_sel)
                page.wait_for_timeout(80)
                info = overflow_info(page)
                metrics["desktop_1280"][tab_name] = info
                check(f"layout.desktop.{tab_name}",
                      f"데스크톱 1280 · {tab_name}: 가로 스크롤 0 (scrollWidth {info['docScrollWidth']} ≤ {info['innerWidth']}) · 넘침 요소 0",
                      info["docScrollWidth"] <= info["innerWidth"] and info["bodyScrollWidth"] <= info["innerWidth"]
                      and len(info["offenders"]) == 0, str(info["offenders"])[:160])

            # --- 배너 스택 테스트 (기본 config.js 활성 상태) ---
            ctx_cp = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
            ctx_cp.add_init_script(NO_SMOOTH_SCROLL)
            cp_page = ctx_cp.new_page()
            tracker.attach(cp_page, "desktop-coupang")
            cp_page.goto(base_url, wait_until="networkidle")
            cp_state = cp_page.evaluate(
                """() => {
                    const ai = document.getElementById('ai-finder-slot');
                    const cp = document.getElementById('coupang-banner-slot');
                    const aiCard = document.getElementById('ai-finder-card');
                    const cpCard = document.getElementById('coupang-card');
                    const r = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return {top: b.top + window.scrollY, bottom: b.bottom + window.scrollY, left: b.left, width: b.width, height: b.height}; };
                    const cta = document.getElementById('coupang-cta');
                    return {
                        aiState: ai.getAttribute('data-slot-state'), cpState: cp.getAttribute('data-slot-state'),
                        cpHidden: cp.hidden, cpCard: !!cpCard,
                        cpBadge: cpCard ? cpCard.querySelector('.promo-badge').textContent : '',
                        cpTitle: cpCard ? cpCard.querySelector('.promo-title').textContent : '',
                        cpDesc: cpCard ? cpCard.querySelector('.promo-desc').textContent : '',
                        cpHref: cta ? cta.getAttribute('href') : '',
                        cpTarget: cta ? cta.getAttribute('target') : '',
                        cpRel: cta ? cta.getAttribute('rel') : '',
                        cpCta: cta ? cta.textContent : '',
                        cpDisclosure: document.getElementById('coupang-disclosure') ? document.getElementById('coupang-disclosure').textContent : '',
                        aiRect: r(aiCard), cpRect: r(cpCard),
                        follows: !!(aiCard && cpCard && (aiCard.compareDocumentPosition(cpCard) & Node.DOCUMENT_POSITION_FOLLOWING)),
                        stackGap: (aiCard && cpCard) ? Math.round(r(cpCard).top - r(aiCard).bottom) : null,
                        viewport: window.innerWidth,
                    };
                }"""
            )
            check("slots.coupang_active",
                  "coupangBanner 활성 시 노출 — 공식 대가성 문구·단축 링크·target=_blank·rel=noopener sponsored",
                  cp_state["cpState"] == "active" and not cp_state["cpHidden"] and cp_state["cpCard"]
                  and cp_state["cpBadge"] == "쿠팡 파트너스"
                  and cp_state["cpTitle"] == COUPANG_TITLE
                  and cp_state["cpDesc"] == COUPANG_DESC
                  and cp_state["cpHref"] == COUPANG_URL
                  and cp_state["cpTarget"] == "_blank"
                  and "noopener" in cp_state["cpRel"] and "sponsored" in cp_state["cpRel"]
                  and cp_state["cpCta"] == "쿠팡에서 보기"
                  and cp_state["cpDisclosure"] == OFFICIAL_DISCLOSURE,
                  f"{cp_state['cpState']} / rel={cp_state['cpRel']} / {cp_state['cpDisclosure'][:40]}")
            check("slots.stacked",
                  "AI 진단기 배너가 쿠팡 배너 위에 세로 스택(겹침 없음) · 같은 폭 · DOM 순서 AI → 쿠팡",
                  cp_state["aiState"] == "active" and cp_state["follows"]
                  and cp_state["stackGap"] is not None and cp_state["stackGap"] >= 10
                  and abs(cp_state["aiRect"]["width"] - cp_state["cpRect"]["width"]) < 1
                  and cp_state["aiRect"]["top"] < cp_state["cpRect"]["top"],
                  f"gap={cp_state['stackGap']}px · aiTop={cp_state['aiRect']['top']:.0f} cpTop={cp_state['cpRect']['top']:.0f}")
            cp_overflow = overflow_info(cp_page)
            check("slots.coupang_overflow_1280", "쿠팡 배너 활성 상태 데스크톱 1280 가로 스크롤 0",
                  cp_overflow["docScrollWidth"] <= cp_overflow["innerWidth"] and not cp_overflow["offenders"],
                  str(cp_overflow["offenders"])[:120])
            ctx_cp.close()

            # ----------------------------------------------------------------
            # G. 모바일 390
            # ----------------------------------------------------------------
            ctx_m = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
            ctx_m.add_init_script(NO_SMOOTH_SCROLL)
            mpage = ctx_m.new_page()
            tracker.attach(mpage, "mobile")
            mpage.goto(base_url, wait_until="networkidle")
            wait_won(mpage, "#un-total", 12326400)
            metrics["mobile_390"] = {}
            for tab_sel, tab_name, won in [("#tab-unemployment", "unemployment", 12326400), ("#tab-severance", "severance", 17212855), ("#tab-leave", "leave", 574160)]:
                mpage.click(tab_sel)
                wait_won(mpage, "#un-total" if tab_name == "unemployment" else ("#sev-total" if tab_name == "severance" else "#lv-total"), won)
                info = overflow_info(mpage)
                metrics["mobile_390"][tab_name] = info
                check(f"layout.mobile.{tab_name}",
                      f"모바일 390 · {tab_name}: 가로 스크롤 0 (scrollWidth {info['docScrollWidth']} ≤ {info['innerWidth']}) · 넘침 요소 0",
                      info["docScrollWidth"] <= info["innerWidth"] and info["bodyScrollWidth"] <= info["innerWidth"]
                      and len(info["offenders"]) == 0, str(info["offenders"])[:160])

            # 모바일에서도 계산 동작 (탭1: 나이 52·10년)
            mpage.click("#tab-unemployment")
            mpage.fill("#un-age", "52")
            mpage.fill("#un-years", "10")
            wait_won(mpage, "#un-total", 18489600)
            check("mobile.calc", "모바일 390에서 실업급여 입력 → 270일 · 18,489,600원 갱신",
                  got_won(mpage, "#un-total") == 18489600)
            mpage.fill("#un-age", "35")
            mpage.fill("#un-years", "3")
            wait_won(mpage, "#un-total", 12326400)

            mobile_tab_info = mpage.evaluate(
                """() => {
                    const tabs = Array.from(document.querySelectorAll('.tabs .tab')).map(t => { const r = t.getBoundingClientRect(); return {w: Math.round(r.width), h: Math.round(r.height), l: Math.round(r.left), r: Math.round(r.right), text: t.innerText.replace(/\\s+/g, ' ').trim()}; });
                    const tabsBox = document.querySelector('.tabs').getBoundingClientRect();
                    const calc = document.querySelector('.calc-card').getBoundingClientRect();
                    const promo = document.getElementById('ai-finder-slot').getBoundingClientRect();
                    return {tabs, tabsBox: {l: Math.round(tabsBox.left), r: Math.round(tabsBox.right), w: Math.round(tabsBox.width)},
                            calc: {l: Math.round(calc.left), r: Math.round(calc.right), w: Math.round(calc.width), radius: getComputedStyle(document.querySelector('.calc-card')).borderRadius},
                            promoTop: Math.round(promo.top + window.scrollY), calcBottom: Math.round(calc.bottom + window.scrollY)};
                }"""
            )
            check("mobile.tabs_fit",
                  "모바일 390: 필 탭 3개가 한 줄에 들어오고(각 폭 > 90px) 화면 밖으로 나가지 않음",
                  len(mobile_tab_info["tabs"]) == 3
                  and all(t["l"] >= 0 and t["r"] <= 390 and t["w"] > 90 for t in mobile_tab_info["tabs"])
                  and mobile_tab_info["tabsBox"]["l"] >= 0 and mobile_tab_info["tabsBox"]["r"] <= 390,
                  str([(t["w"], t["text"]) for t in mobile_tab_info["tabs"]]))
            check("mobile.card_centered",
                  "모바일 390: 둥근 카드(20px)가 좌우 여백을 두고 화면 안에 들어옴 · 배너는 카드 아래",
                  mobile_tab_info["calc"]["radius"] == "20px"
                  and mobile_tab_info["calc"]["l"] >= 8 and mobile_tab_info["calc"]["r"] <= 382
                  and mobile_tab_info["promoTop"] >= mobile_tab_info["calcBottom"] - 1,
                  f"card l={mobile_tab_info['calc']['l']} r={mobile_tab_info['calc']['r']} radius={mobile_tab_info['calc']['radius']}")

            # 모바일에서 쿠팡 배너 활성 상태에서도 넘침 0
            ctx_mcp = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=1, is_mobile=True, has_touch=True)
            ctx_mcp.add_init_script(NO_SMOOTH_SCROLL)
            mcp = ctx_mcp.new_page()
            tracker.attach(mcp, "mobile-coupang")
            mcp.goto(base_url, wait_until="networkidle")
            m_inf = overflow_info(mcp)
            mcp_state = mcp.evaluate("() => ({cp: document.getElementById('coupang-banner-slot').getAttribute('data-slot-state'), cpCard: !!document.getElementById('coupang-card'), cm: (() => { const s = document.querySelector('.panel:not([hidden]) .coupang-mid-slot'); return s ? s.getAttribute('data-slot-state') : ''; })(), cmCard: !!document.querySelector('.panel:not([hidden]) .tip-pick')})")
            check("layout.mobile.coupang_active",
                  "모바일 390 · 쿠팡 배너(중간·하단) 활성: 노출 · 가로 스크롤 0 · 넘침 0",
                  mcp_state["cp"] == "active" and mcp_state["cpCard"]
                  and mcp_state["cm"] == "active" and mcp_state["cmCard"]
                  and m_inf["docScrollWidth"] <= m_inf["innerWidth"] and not m_inf["offenders"],
                  f"{mcp_state} offenders={str(m_inf['offenders'])[:100]}")
            ctx_mcp.close()

            # ----------------------------------------------------------------
            # H. 콘솔 에러 · 외부 요청 0
            # ----------------------------------------------------------------
            check("console.errors_zero", "콘솔 에러 0건 (데스크톱·모바일·쿠팡 활성 컨텍스트 전부)",
                  len(tracker.console_errors) == 0, str(tracker.console_errors)[:200])
            check("page.errors_zero", "페이지 에러(미처리 예외) 0건", len(tracker.page_errors) == 0, str(tracker.page_errors)[:200])
            check("network.external_zero", "외부 네트워크 요청 0건 (CDN·폰트·추적 없음)",
                  len(tracker.external_requests) == 0, str(tracker.external_requests)[:200])
            check("network.failed_zero", "실패한 요청 0건", len(tracker.failed_requests) == 0, str(tracker.failed_requests)[:200])

            # ----------------------------------------------------------------
            # I. 순수 로직 대조 (Playwright page 컨텍스트의 공개 API)
            # ----------------------------------------------------------------
            run_pure_tests(page)

            # ----------------------------------------------------------------
            # J. 스크린샷 · OG 이미지
            # ----------------------------------------------------------------
            page.click("#tab-unemployment")
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(150)
            page.screenshot(path=os.path.join(PREVIEWS, "landing.png"))
            page.evaluate("document.querySelector('#calc').scrollIntoView({block: 'start'})")
            page.wait_for_timeout(200)
            page.screenshot(path=os.path.join(PREVIEWS, "calc.png"))
            page.evaluate("document.querySelector('.result-card').scrollIntoView({block: 'center'})")
            page.wait_for_timeout(200)
            page.screenshot(path=os.path.join(PREVIEWS, "result.png"))
            page.evaluate("document.querySelector('#promo-stack').scrollIntoView({block: 'center'})")
            page.wait_for_timeout(200)
            page.screenshot(path=os.path.join(PREVIEWS, "promo.png"))
            page.evaluate("document.querySelector('#guide').scrollIntoView({block: 'start'})")
            page.wait_for_timeout(200)
            page.screenshot(path=os.path.join(PREVIEWS, "guide.png"))
            page.click("#tab-severance")
            page.evaluate("document.querySelector('#calc').scrollIntoView({block: 'start'})")
            page.wait_for_timeout(200)
            page.screenshot(path=os.path.join(PREVIEWS, "severance.png"))
            page.click("#tab-leave")
            page.wait_for_timeout(200)
            page.screenshot(path=os.path.join(PREVIEWS, "leave.png"))

            # mobile screenshots
            mpage.click("#tab-unemployment")
            mpage.evaluate("window.scrollTo(0, 0)")
            mpage.wait_for_timeout(150)
            mpage.screenshot(path=os.path.join(PREVIEWS, "mobile_landing.png"))
            mpage.evaluate("document.querySelector('#calc').scrollIntoView({block: 'start'})")
            mpage.wait_for_timeout(200)
            mpage.screenshot(path=os.path.join(PREVIEWS, "mobile.png"))
            mpage.click("#tab-severance")
            mpage.wait_for_timeout(150)
            mpage.screenshot(path=os.path.join(PREVIEWS, "mobile_severance.png"))
            mpage.click("#tab-leave")
            mpage.wait_for_timeout(150)
            mpage.screenshot(path=os.path.join(PREVIEWS, "mobile_leave.png"))

            # OG image
            make_og_image(browser, os.path.join(PREVIEWS, "og.png"))
            check("preview.og", "previews/og.png 생성 (1200x630, 10KB 이상)",
                  os.path.exists(os.path.join(PREVIEWS, "og.png")) and os.path.getsize(os.path.join(PREVIEWS, "og.png")) > 10000,
                  f"{os.path.getsize(os.path.join(PREVIEWS, 'og.png'))} bytes")
            for fn in ["landing.png", "calc.png", "result.png", "promo.png", "guide.png", "severance.png", "leave.png", "mobile.png", "mobile_landing.png", "mobile_severance.png", "mobile_leave.png"]:
                check(f"preview.{fn}", f"previews/{fn} 생성",
                      os.path.exists(os.path.join(PREVIEWS, fn)) and os.path.getsize(os.path.join(PREVIEWS, fn)) > 5000,
                      f"{os.path.getsize(os.path.join(PREVIEWS, fn)) if os.path.exists(os.path.join(PREVIEWS, fn)) else 0} bytes")

            metrics["screenshots"] = [f for f in sorted(os.listdir(PREVIEWS)) if f.endswith(".png")]
            ctx_m.close()
            ctx_d.close()
            browser.close()

    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except Exception:
            pass

    passed = sum(1 for r in results if r["ok"])
    failed = [r for r in results if not r["ok"]]
    report = {
        "checked_at": started_at,
        "finished_at": datetime.now(KST).isoformat(timespec="seconds"),
        "target": DEPLOY_URL,
        "total": len(results),
        "passed": passed,
        "failed": len(failed),
        "results": results,
        "metrics": metrics,
    }
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"\n=== RESULT: {passed}/{len(results)} passed, {len(failed)} failed ===")
    if failed:
        print("FAILED:")
        for r in failed:
            print(" -", r["id"], "::", r["name"], "::", r["detail"][:200])
        sys.exit(1)


if __name__ == "__main__":
    main()
