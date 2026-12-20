/* ==========================================================================
   2027 실업급여·퇴직금·연차수당 모의계산기 — 계산 로직 + UI
   --------------------------------------------------------------------------
   기준일: 2026-12-20
   - 고용노동부 고시 제2026-60호 「2027년 적용 최저임금 고시」(2026.8.5)
     시간급 10,700원 (월 환산 2,236,300원, 209시간 기준)
   - 고용보험법 제45조(기초일액)·제46조(구직급여일액)·제50조·별표 1(소정급여일수)
   - 고용보험법 시행령 제68조 (기초일액 상한 113,500원 → 구직급여 상한 68,100원,
     2026.9.18. 시행 대통령령 제36588호)
   - 2027년 이직자: 최저임금 10,700원 기준 하한액 68,480원(8시간)이
     현행 상한액 68,100원보다 높아 고용보험법 제46조 제2항에 따라 하한액 적용.
     상한 연동 시행령 개정안(입법예고 2026.9.22, 공포 전) 계산값 70,568원은 안내만 표시.
   - 근로기준법 제2조·근로자퇴직급여 보장법 제4조·제8조 (퇴직금)
   - 근로기준법 제60조·시행령 제6조 (연차수당·통상임금)
   - 소득세법 제48조·제55조, 시행령 제105조, 지방세법 제103조의13 (퇴직소득세)
   ========================================================================== */
(function () {
  'use strict';

  /* ------------------------------------------------------------------ *
   *  POLICY — 기준 데이터 (금액 단위: 원)
   * ------------------------------------------------------------------ */
  var POLICY = {
    standardDate: '2026-12-20',
    minWage: { 2026: 10320, 2027: 10700 },
    minWageMonthly: { 2026: 2156880, 2027: 2236300 },
    baseDailyCap: 113500,       // 고용보험법 시행령 제68조 (현행)
    capDaily: 68100,            // 113,500 × 60%
    pendingCapDaily2027: 70568, // 2026.9.22 입법예고안 계산값 (공포 전)
    monthlyHours209: 209,       // 주 40시간 + 주휴 8시간 기준 월 소정근로시간
    defaultDays3m: 91,          // 퇴직 전 3개월 역일수 기본값 (89~92일)

    refundBrackets: [
      { key: 'lt1', label: '1년 미만', monthsMin: 0, under50: 120, over50: 120 },
      { key: '1to3', label: '1년 이상 3년 미만', monthsMin: 12, under50: 150, over50: 180 },
      { key: '3to5', label: '3년 이상 5년 미만', monthsMin: 36, under50: 180, over50: 210 },
      { key: '5to10', label: '5년 이상 10년 미만', monthsMin: 60, under50: 210, over50: 240 },
      { key: 'ge10', label: '10년 이상', monthsMin: 120, under50: 240, over50: 270 }
    ],

    severanceTaxBrackets: [
      { max: 14000000, rate: 0.06, prog: 0 },
      { max: 50000000, rate: 0.15, prog: 1260000 },
      { max: 88000000, rate: 0.24, prog: 5760000 },
      { max: 150000000, rate: 0.35, prog: 15440000 },
      { max: 300000000, rate: 0.38, prog: 19940000 },
      { max: 500000000, rate: 0.40, prog: 25940000 },
      { max: 1000000000, rate: 0.42, prog: 35940000 },
      { max: Infinity, rate: 0.45, prog: 65940000 }
    ],

    standardDisclosure: '이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.'
  };

  /* ------------------------------------------------------------------ *
   *  유틸
   * ------------------------------------------------------------------ */
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function numOf(v) {
    var n = Number(String(v == null ? '' : v).replace(/[^0-9.\-]/g, ''));
    return isFinite(n) ? n : 0;
  }

  function clampInt(v, min, max) {
    v = Math.round(Number(v));
    if (!isFinite(v)) return min;
    return Math.max(min, Math.min(max, v));
  }

  function floorWon(x) {
    if (!isFinite(x)) return 0;
    return Math.floor(x + 1e-6);
  }

  function fmtNum(n) {
    return Math.round(Number(n) || 0).toLocaleString('ko-KR');
  }

  function fmtWon(n) {
    return fmtNum(n) + '원';
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function notice(text, warn) {
    return { text: text, warn: !!warn };
  }

  function parseYMD(str) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(str || ''));
    if (!m) return null;
    var y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
    var utc = Date.UTC(y, mo - 1, d);
    var dt = new Date(utc);
    if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
    return { y: y, m: mo, d: d, utc: utc };
  }

  /* ------------------------------------------------------------------ *
   *  순수 계산 로직 (DOM과 무관)
   * ------------------------------------------------------------------ */

  /* 실업급여 — 소정급여일수 (고용보험법 별표 1) */
  function refundDaysFor(age, disabled, totalMonths) {
    var over50 = !!disabled || Number(age) >= 50;
    var row = POLICY.refundBrackets[0];
    for (var i = POLICY.refundBrackets.length - 1; i >= 0; i--) {
      if (totalMonths >= POLICY.refundBrackets[i].monthsMin) { row = POLICY.refundBrackets[i]; break; }
    }
    return {
      days: over50 ? row.over50 : row.under50,
      over50: over50,
      bracketKey: row.key,
      bracketLabel: row.label
    };
  }

  function calcUnemployment(raw) {
    raw = raw || {};
    var year = Number(raw.year) === 2026 ? 2026 : 2027;
    var age = clampInt(raw.age, 15, 80);
    var disabled = !!raw.disabled;
    var years = clampInt(raw.years, 0, 50);
    var monthsPart = clampInt(raw.months, 0, 11);
    var totalMonths = years * 12 + monthsPart;
    var hours = clampInt(raw.hours, 1, 8);
    var monthlyWage = Math.max(0, Math.round(numOf(raw.monthlyWage)));
    var days3m = clampInt(raw.days3m, 89, 92);
    if (!raw.days3m) days3m = POLICY.defaultDays3m;

    var rd = refundDaysFor(age, disabled, totalMonths);
    var total3m = monthlyWage * 3;
    var avgDailyRaw = days3m > 0 ? total3m / days3m : 0;
    var avgDaily = floorWon(avgDailyRaw);
    var capped = avgDailyRaw > POLICY.baseDailyCap;
    var baseDaily = Math.min(avgDailyRaw, POLICY.baseDailyCap);
    var sixtyRaw = baseDaily * 0.6;
    var sixty = floorWon(sixtyRaw);

    var minWage = POLICY.minWage[year];
    var floorDaily = Math.round(minWage * hours * 0.8);
    var capDaily = POLICY.capDaily;

    var daily, reason, reasonLabel;
    if (sixty < floorDaily) {
      daily = floorDaily; reason = 'floor'; reasonLabel = '하한액 적용';
    } else if (capped) {
      daily = sixty; reason = 'cap'; reasonLabel = '상한액 적용';
    } else {
      daily = sixty; reason = 'rate'; reasonLabel = '평균임금 60% 적용';
    }
    var total = daily * rd.days;
    var periodMonths = Math.round((rd.days / 30) * 10) / 10;

    var appliedNote = year === 2027
      ? '2027년 최저임금 10,700원 · 하한 68,480원 · 현행 상한 68,100원'
      : '2026년 최저임금 10,320원 · 하한 66,048원 · 상한 68,100원';

    var notices = [];
    if (year === 2027) {
      notices.push(notice('2027년 1월 1일 이후 이직자 기준입니다. 2027년 최저임금 시간급 10,700원으로 하루 8시간 하한액은 68,480원입니다.'));
      if (hours === 8) {
        notices.push(notice('현행 시행령 상한액 68,100원보다 하한액 68,480원이 380원 높아, 고용보험법 제46조 제2항에 따라 8시간 근로자는 하한액 68,480원이 적용됩니다.'));
      }
      notices.push(notice('상한액을 하한액의 103%로 연동하는 고용보험법 시행령 개정안(1일 약 70,568원)은 2026. 9. 22. 입법예고됐고 2026. 12. 20. 기준 공포 전입니다. 시행되면 상한액이 달라질 수 있어요.'));
    } else {
      notices.push(notice('2026년 이직자 기준입니다. 2026년 최저임금 10,320원으로 하루 8시간 하한액은 66,048원, 상한액은 68,100원입니다.'));
    }
    if (hours < 8) {
      notices.push(notice('하한액은 최저임금 ' + fmtNum(minWage) + '원 × ' + hours + '시간 × 80% = ' + fmtWon(floorDaily) + '으로 계산했어요. 상한액 68,100원과 비교해 더 큰 금액이 적용됩니다.'));
    }
    if (totalMonths < 12) {
      notices.push(notice('고용보험 가입기간이 1년 미만이라 소정급여일수는 120일이 적용됩니다. 피보험단위기간 180일 요건도 함께 확인하세요.'));
    }
    if (age >= 65) {
      notices.push(notice('만 65세 이후 고용보험에 새로 가입한 경우에는 실업급여가 적용되지 않을 수 있습니다.', true));
    }
    notices.push(notice('수급자격은 이직 전 18개월 중 피보험단위기간 180일 이상, 비자발적 이직, 재취업 활동 등의 요건을 충족해야 합니다. 실업 신고일부터 7일간은 대기기간이며, 구직급여는 이직일 다음 날부터 12개월 안에 실업인정을 받은 날에 지급됩니다.'));

    return {
      year: year, age: age, disabled: disabled, years: years, months: monthsPart, totalMonths: totalMonths,
      hours: hours, monthlyWage: monthlyWage, days3m: days3m, total3m: total3m,
      avgDailyRaw: avgDailyRaw, avgDaily: avgDaily, capped: capped, baseDaily: floorWon(baseDaily),
      sixtyRaw: sixtyRaw, sixty: sixty, floorDaily: floorDaily, capDaily: capDaily,
      daily: daily, reason: reason, reasonLabel: reasonLabel,
      days: rd.days, over50: rd.over50, bracketKey: rd.bracketKey, bracketLabel: rd.bracketLabel,
      periodMonths: periodMonths, total: total, appliedNote: appliedNote,
      notices: notices.map(function (n) { return n.text; }),
      noticeItems: notices
    };
  }

  /* 퇴직금 — 세법상 근속연수(1년 미만 올림) 계산용 근속월수 */
  function serviceMonthsOf(start, end) {
    var m = (end.y - start.y) * 12 + (end.m - start.m);
    if (end.d > start.d) m += 1; // 1개월 미만의 일수는 1개월로
    return Math.max(1, m);
  }

  function calcSeveranceTax(severance, taxYears) {
    var n = Math.max(1, Math.round(Number(taxYears) || 1));
    var amount = Math.max(0, Math.round(Number(severance) || 0));

    var deduction;
    if (n <= 5) deduction = 1000000 * n;
    else if (n <= 10) deduction = 5000000 + 2000000 * (n - 5);
    else if (n <= 20) deduction = 15000000 + 2500000 * (n - 10);
    else deduction = 40000000 + 3000000 * (n - 20);

    var afterDeduction = Math.max(0, amount - deduction);
    var converted = afterDeduction * 12 / n;

    var convertedDeduction;
    if (converted <= 8000000) convertedDeduction = converted;
    else if (converted <= 70000000) convertedDeduction = 8000000 + (converted - 8000000) * 0.6;
    else if (converted <= 100000000) convertedDeduction = 45200000 + (converted - 70000000) * 0.55;
    else if (converted <= 300000000) convertedDeduction = 61700000 + (converted - 100000000) * 0.45;
    else convertedDeduction = 151700000 + (converted - 300000000) * 0.35;

    var taxBase = Math.max(0, converted - convertedDeduction);
    var b = POLICY.severanceTaxBrackets[POLICY.severanceTaxBrackets.length - 1];
    for (var i = 0; i < POLICY.severanceTaxBrackets.length; i++) {
      if (taxBase <= POLICY.severanceTaxBrackets[i].max) { b = POLICY.severanceTaxBrackets[i]; break; }
    }
    var convertedTax = Math.max(0, taxBase * b.rate - b.prog);
    var incomeTax = floorWon(convertedTax * n / 12);
    var localTax = floorWon(incomeTax * 0.1);

    return {
      taxYears: n,
      deduction: deduction,
      afterDeduction: afterDeduction,
      converted: converted,
      convertedDeduction: convertedDeduction,
      taxBase: taxBase,
      ratePct: Math.round(b.rate * 100),
      progressive: b.prog,
      convertedTax: convertedTax,
      incomeTax: incomeTax,
      localTax: localTax,
      totalTax: incomeTax + localTax,
      net: amount - incomeTax - localTax
    };
  }

  function calcSeverance(raw) {
    raw = raw || {};
    var s = parseYMD(raw.start), e = parseYMD(raw.end);
    if (!s || !e) {
      return { ok: false, error: '입사일과 퇴사일을 모두 올바르게 입력해 주세요.' };
    }
    if (e.utc < s.utc) {
      return { ok: false, error: '퇴사일이 입사일보다 빨라요. 날짜를 다시 확인해 주세요.' };
    }

    var workDays = Math.round((e.utc - s.utc) / 86400000) + 1; // 입사일·퇴사일 모두 포함
    var monthlyWage = Math.max(0, Math.round(numOf(raw.monthlyWage)));
    var days3m = clampInt(raw.days3m, 89, 92);
    if (!raw.days3m) days3m = POLICY.defaultDays3m;
    var weekly15 = raw.weekly15 !== false;

    var total3m = monthlyWage * 3;
    var avgDailyRaw = total3m / days3m;
    var avgDaily = floorWon(avgDailyRaw);
    var severanceRaw = avgDailyRaw * 30 * workDays / 365;
    var severance = floorWon(severanceRaw);

    var eligible = workDays >= 365 && weekly15;
    var monthsTotal = serviceMonthsOf(s, e);
    var taxYears = Math.max(1, Math.ceil(monthsTotal / 12));
    var tax = calcSeveranceTax(severance, taxYears);

    var notices = [];
    if (workDays < 365) {
      notices.push(notice('계속근로기간이 1년(365일) 미만이라 법정 퇴직금 지급 대상이 아닙니다. 입사일·퇴사일을 다시 확인해 보세요.', true));
    }
    if (!weekly15) {
      notices.push(notice('4주를 평균해 1주 소정근로시간이 15시간 미만이면 법정 퇴직금 지급 대상이 아닙니다.', true));
    }
    notices.push(notice('퇴직금은 원칙적으로 퇴직일부터 14일 이내에 지급해야 하며, 당사자 합의로 연장할 수 있습니다. 상시근로자 5명 미만 사업장에도 퇴직금 제도가 적용됩니다.'));
    notices.push(notice('1일 평균임금이 1일 통상임금보다 적으면 통상임금을 기준으로 산정합니다. 상여금·연차수당 가산과 평균임금 제외기간은 회사 규정에 따라 달라질 수 있어요.'));
    notices.push(notice('퇴직소득세는 간이 추정입니다. 퇴직급여 구성, 중간정산 합산, 임원 퇴직금 한도, IRP 과세이연 등에 따라 실제 세액이 달라질 수 있습니다.'));

    return {
      ok: true,
      start: s, end: e, workDays: workDays, monthsTotal: monthsTotal,
      monthlyWage: monthlyWage, days3m: days3m, total3m: total3m,
      avgDailyRaw: avgDailyRaw, avgDaily: avgDaily,
      severanceRaw: severanceRaw, severance: severance,
      eligible: eligible, weekly15: weekly15, taxYears: taxYears, tax: tax,
      notices: notices.map(function (n) { return n.text; }),
      noticeItems: notices
    };
  }

  function calcLeave(raw) {
    raw = raw || {};
    var monthlyWage = Math.max(0, Math.round(numOf(raw.monthlyWage)));
    var unusedDays = Math.max(0, Math.min(60, Number(raw.unusedDays) || 0));
    var tenureYears = clampInt(raw.tenureYears, 0, 40);

    var hourlyWage = floorWon(monthlyWage / POLICY.monthlyHours209);
    var dailyWage = hourlyWage * 8;
    var allowance = floorWon(dailyWage * unusedDays);

    var entitlement = null;
    var entitlementText;
    if (tenureYears >= 1) {
      entitlement = Math.min(25, 15 + Math.floor((tenureYears - 1) / 2));
      entitlementText = '근속 ' + tenureYears + '년차 참고 발생 연차: ' + entitlement + '일 (1년간 80% 이상 출근 기준, 3년 이상은 2년마다 1일 가산·최대 25일)';
    } else {
      entitlementText = '근속 1년 미만: 1개월 개근할 때마다 1일 발생 (최대 11일)';
    }

    var notices = [];
    if (monthlyWage > 0 && monthlyWage < POLICY.minWageMonthly[2027]) {
      notices.push(notice('월 통상임금이 2027년 최저임금 월 환산액(209시간 기준 ' + fmtWon(POLICY.minWageMonthly[2027]) + ')보다 낮습니다. 최저임금 이상인지 확인해 보세요.', true));
    }
    notices.push(notice('연차수당은 통상임금(기본급·고정수당) 기준으로 계산했어요. 취업규칙이나 단체협약에서 평균임금 등 다른 기준을 정하면 달라질 수 있습니다.'));
    notices.push(notice('상시근로자 5명 미만 사업장에는 연차 유급휴가 규정이 적용되지 않으며, 법에서 정한 절차대로 연차 사용을 촉진한 경우 수당 지급 의무가 없을 수 있어요.'));
    notices.push(notice('연차수당은 근로소득으로 과세됩니다(근로소득세·4대보험료 부과 대상).'));

    return {
      monthlyWage: monthlyWage, unusedDays: unusedDays, tenureYears: tenureYears,
      hourlyWage: hourlyWage, dailyWage: dailyWage, allowance: allowance,
      entitlement: entitlement, entitlementText: entitlementText,
      notices: notices.map(function (n) { return n.text; }),
      noticeItems: notices
    };
  }

  /* ------------------------------------------------------------------ *
   *  DOM 렌더링
   * ------------------------------------------------------------------ */
  var state = { un: null, sev: null, lv: null };
  var SITE_URL = '';

  function noticeHtml(items) {
    return (items || []).map(function (n) {
      var text = typeof n === 'string' ? n : n.text;
      var warn = typeof n === 'object' && n && n.warn;
      return '<li' + (warn ? ' class="notice-warn"' : '') + '>' + escapeHtml(text) + '</li>';
    }).join('');
  }

  function setText(sel, text) {
    var el = $(sel);
    if (el) el.textContent = text;
  }

  function setTotal(sel, won) {
    var el = $(sel);
    if (!el) return;
    el.textContent = fmtWon(won);
    el.setAttribute('data-won', String(Math.round(won)));
  }

  function renderUnemployment(r) {
    setTotal('#un-total', r.total);
    var badge = $('#un-reason-badge');
    badge.textContent = r.reasonLabel;
    badge.className = 'badge ' + (r.reason === 'floor' ? 'badge-coral' : (r.reason === 'cap' ? 'badge-slate' : 'badge-green'));
    setText('#un-applied-note', r.appliedNote);

    setText('#un-chip-daily', fmtWon(r.daily));
    setText('#un-chip-days', r.days + '일');
    setText('#un-chip-period', '약 ' + r.periodMonths + '개월');

    setText('#un-b-total3m', fmtWon(r.total3m));
    setText('#un-b-avg', fmtWon(r.avgDaily));
    setText('#un-b-base', fmtWon(r.baseDaily) + (r.capped ? ' (상한 적용)' : ''));
    setText('#un-b-sixty', fmtWon(r.sixty));
    setText('#un-b-floor', fmtWon(r.floorDaily));
    setText('#un-b-floor-note', '(최저임금 ' + fmtNum(POLICY.minWage[r.year]) + '원 × ' + r.hours + '시간 × 80%)');
    setText('#un-b-cap', fmtWon(r.capDaily));
    setText('#un-b-daily', fmtWon(r.daily));
    setText('#un-b-days', r.days + '일 (' + r.bracketLabel + ', ' + (r.over50 ? '50세 이상 기준' : '50세 미만 기준') + ')');
    setText('#un-b-total', fmtWon(r.total));

    var noticeEl = $('#un-notice');
    if (noticeEl) noticeEl.innerHTML = noticeHtml(r.noticeItems);
    state.un = r;
  }

  function clearSeveranceResult() {
    setTotal('#sev-total', 0);
    var badge = $('#sev-badge');
    badge.textContent = '날짜 확인 필요';
    badge.className = 'badge badge-coral';
    setText('#sev-net-note', '세후 약 —');
    ['#sev-chip-days', '#sev-chip-avg', '#sev-chip-years', '#sev-b-avg', '#sev-b-workdays', '#sev-b-formula',
      '#sev-t-years', '#sev-t-deduction', '#sev-t-converted', '#sev-t-cded', '#sev-t-base', '#sev-t-rate',
      '#sev-t-ctax', '#sev-t-income', '#sev-t-local', '#sev-t-net'].forEach(function (sel) { setText(sel, '—'); });
  }

  function renderSeverance(r) {
    var noticeEl = $('#sev-notice');
    if (!r.ok) {
      clearSeveranceResult();
      if (noticeEl) noticeEl.innerHTML = noticeHtml([notice(r.error, true)]);
      state.sev = r;
      return;
    }
    setTotal('#sev-total', r.severance);
    var badge = $('#sev-badge');
    badge.textContent = r.eligible ? '지급 대상' : '지급 대상 아님';
    badge.className = 'badge ' + (r.eligible ? 'badge-green' : 'badge-coral');
    setText('#sev-net-note', '세후 약 ' + fmtWon(r.tax.net));

    setText('#sev-chip-days', fmtNum(r.workDays) + '일');
    setText('#sev-chip-avg', fmtWon(r.avgDaily));
    setText('#sev-chip-years', r.taxYears + '년');

    setText('#sev-b-avg', fmtWon(r.avgDaily));
    setText('#sev-b-workdays', fmtNum(r.workDays) + '일 (약 ' + (r.workDays / 365).toFixed(2) + '년)');
    setText('#sev-b-formula', fmtWon(r.severance));

    var t = r.tax;
    setText('#sev-t-years', r.taxYears + '년');
    setText('#sev-t-deduction', fmtWon(t.deduction));
    setText('#sev-t-converted', fmtWon(floorWon(t.converted)));
    setText('#sev-t-cded', fmtWon(floorWon(t.convertedDeduction)));
    setText('#sev-t-base', fmtWon(floorWon(t.taxBase)));
    setText('#sev-t-rate', t.ratePct + '% (누진공제 ' + fmtWon(t.progressive) + ')');
    setText('#sev-t-ctax', fmtWon(floorWon(t.convertedTax)));
    setText('#sev-t-income', fmtWon(t.incomeTax));
    setText('#sev-t-local', fmtWon(t.localTax));
    setText('#sev-t-net', fmtWon(t.net));

    if (noticeEl) noticeEl.innerHTML = noticeHtml(r.noticeItems);
    state.sev = r;
  }

  function renderLeave(r) {
    setTotal('#lv-total', r.allowance);
    setText('#lv-chip-hourly', fmtWon(r.hourlyWage));
    setText('#lv-chip-daily', fmtWon(r.dailyWage));
    setText('#lv-chip-days', (Math.round(r.unusedDays * 10) / 10) + '일');

    setText('#lv-b-hourly', fmtWon(r.hourlyWage));
    setText('#lv-b-daily', fmtWon(r.dailyWage));
    setText('#lv-b-days', (Math.round(r.unusedDays * 10) / 10) + '일');
    setText('#lv-b-total', fmtWon(r.allowance));

    var ent = $('#lv-entitlement');
    if (ent) {
      ent.hidden = false;
      ent.textContent = r.entitlementText;
    }
    var noticeEl = $('#lv-notice');
    if (noticeEl) noticeEl.innerHTML = noticeHtml(r.noticeItems);
    state.lv = r;
  }

  /* ------------------------------------------------------------------ *
   *  입력 읽기 / 다시 계산
   * ------------------------------------------------------------------ */
  function readUnemploymentInput() {
    var yearEl = $('input[name="un-year"]:checked');
    return {
      year: yearEl ? Number(yearEl.value) : 2027,
      age: numOf($('#un-age').value),
      disabled: $('#un-disabled').checked,
      years: numOf($('#un-years').value),
      months: numOf($('#un-months').value),
      hours: numOf($('#un-hours').value),
      monthlyWage: numOf($('#un-wage').value),
      days3m: numOf($('#un-days').value)
    };
  }

  function readSeveranceInput() {
    return {
      start: $('#sev-start').value,
      end: $('#sev-end').value,
      weekly15: $('#sev-weekly15').checked,
      monthlyWage: numOf($('#sev-wage').value),
      days3m: numOf($('#sev-days').value)
    };
  }

  function readLeaveInput() {
    return {
      monthlyWage: numOf($('#lv-wage').value),
      unusedDays: numOf($('#lv-days').value),
      tenureYears: numOf($('#lv-tenure').value)
    };
  }

  function recalcUnemployment() { renderUnemployment(calcUnemployment(readUnemploymentInput())); }
  function recalcSeverance() { renderSeverance(calcSeverance(readSeveranceInput())); }
  function recalcLeave() { renderLeave(calcLeave(readLeaveInput())); }

  /* ------------------------------------------------------------------ *
   *  공유 텍스트 / 복사 / 토스트
   * ------------------------------------------------------------------ */
  function buildUnemploymentShareText(r) {
    return '[2027 실업급여 모의계산]\n' +
      '· 예상 총 수급액: ' + fmtWon(r.total) + '\n' +
      '· 1일 구직급여: ' + fmtWon(r.daily) + ' (' + r.reasonLabel + ')\n' +
      '· 소정급여일수: ' + r.days + '일 (' + r.bracketLabel + ', ' + (r.over50 ? '50세 이상 기준' : '50세 미만 기준') + ')\n' +
      '· 기준: ' + r.appliedNote + '\n' +
      '· 참고용 모의계산 · ' + SITE_URL;
  }

  function buildSeveranceShareText(r) {
    if (!r || !r.ok) return '';
    return '[2027 퇴직금 모의계산]\n' +
      '· 예상 퇴직금(세전): ' + fmtWon(r.severance) + '\n' +
      '· 1일 평균임금: ' + fmtWon(r.avgDaily) + ' · 재직일수 ' + fmtNum(r.workDays) + '일 · 근속 ' + r.taxYears + '년\n' +
      '· 퇴직소득세: ' + fmtWon(r.tax.incomeTax) + ' · 지방소득세: ' + fmtWon(r.tax.localTax) + '\n' +
      '· 예상 세후 실수령액: ' + fmtWon(r.tax.net) + '\n' +
      '· 참고용 모의계산 · ' + SITE_URL;
  }

  function buildLeaveShareText(r) {
    return '[2027 연차수당 모의계산]\n' +
      '· 예상 연차수당(세전): ' + fmtWon(r.allowance) + '\n' +
      '· 1일 통상임금: ' + fmtWon(r.dailyWage) + ' (통상시급 ' + fmtWon(r.hourlyWage) + ' × 8시간)\n' +
      '· 미사용 연차: ' + (Math.round(r.unusedDays * 10) / 10) + '일\n' +
      '· 참고용 모의계산 · ' + SITE_URL;
  }

  var toastTimer = null;
  function showToast(msg) {
    var el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 2800);
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    ta.style.left = '0';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  function copyAndToast(text) {
    if (!text) { showToast('복사할 계산 결과가 없어요.'); return; }
    copyText(text).then(function (ok) {
      showToast(ok ? '결과가 복사되었습니다.' : '복사에 실패했어요. 직접 선택해 복사해 주세요.');
    });
  }

  /* ------------------------------------------------------------------ *
   *  사이트 메타 · 배너 슬롯
   * ------------------------------------------------------------------ */
  function applySiteMeta() {
    var cfg = window.SEVERANCE_CALC_CONFIG || {};
    var siteUrl = String(cfg.siteUrl || '').trim();
    if (!siteUrl) {
      siteUrl = (location.origin && location.pathname) ? (location.origin + location.pathname) : '';
    }
    if (siteUrl && siteUrl.slice(-1) !== '/') siteUrl += '/';
    SITE_URL = siteUrl;
    if (!siteUrl) return;
    var canonical = $('link[rel="canonical"]'); if (canonical) canonical.setAttribute('href', siteUrl);
    var ogUrl = $('meta[property="og:url"]'); if (ogUrl) ogUrl.setAttribute('content', siteUrl);
    var ogImage = $('meta[property="og:image"]'); if (ogImage) ogImage.setAttribute('content', siteUrl + 'previews/og.png');
    var twImage = $('meta[name="twitter:image"]'); if (twImage) twImage.setAttribute('content', siteUrl + 'previews/og.png');
  }

  function renderAiFinderSlot(cfg) {
    var slot = $('#ai-finder-slot');
    if (!slot) return;
    var b = (cfg && cfg.aiFinderBanner) || {};
    if (!b.enabled || !b.url) {
      slot.hidden = true;
      slot.setAttribute('data-slot-state', 'disabled');
      slot.innerHTML = '';
      return;
    }
    var rel = b.rel || 'noopener';
    slot.innerHTML =
      '<div class="promo-card promo-ai" id="ai-finder-card">' +
        '<div class="promo-ai-head">' +
          '<span class="promo-mark" aria-hidden="true">' +
            '<svg viewBox="0 0 24 24" width="28" height="28"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z" fill="#B9A7E8"/><circle cx="18.5" cy="17.5" r="2" fill="#E6815A"/><circle cx="6" cy="16" r="1.4" fill="#F2C9B8"/></svg>' +
          '</span>' +
          '<div class="promo-ai-copy">' +
            '<span class="promo-badge">' + escapeHtml(b.badge || '') + '</span>' +
            '<h3 class="promo-title">' + escapeHtml(b.title || '') + '</h3>' +
            '<p class="promo-desc">' + escapeHtml(b.description || '') + '</p>' +
            (b.note ? '<p class="promo-note">' + escapeHtml(b.note) + '</p>' : '') +
          '</div>' +
        '</div>' +
        '<a class="btn btn-lg promo-cta" id="ai-finder-cta" href="' + escapeHtml(b.url) + '" target="_blank" rel="' + escapeHtml(rel) + '">' + escapeHtml(b.ctaLabel || '자세히 보기') + '</a>' +
      '</div>';
    slot.hidden = false;
    slot.setAttribute('data-slot-state', 'active');
  }

  function renderCoupangSlot(cfg) {
    var slot = $('#coupang-banner-slot');
    if (!slot) return;
    var c = (cfg && cfg.coupangBanner) || {};
    if (!c.enabled || !c.url) {
      slot.hidden = true;
      slot.setAttribute('data-slot-state', 'disabled');
      slot.innerHTML = '';
      return;
    }
    var disclosure = c.disclosure || POLICY.standardDisclosure;
    slot.innerHTML =
      '<div class="promo-card promo-coupang" id="coupang-card">' +
        '<div class="promo-body">' +
          '<span class="promo-badge">' + escapeHtml(c.badge || '쿠팡 파트너스') + '</span>' +
          '<h3 class="promo-title">' + escapeHtml(c.title || '') + '</h3>' +
          (c.description ? '<p class="promo-desc">' + escapeHtml(c.description) + '</p>' : '') +
          '<p class="promo-disclosure" id="coupang-disclosure">' + escapeHtml(disclosure) + '</p>' +
        '</div>' +
        '<a class="btn btn-lg promo-cta" id="coupang-cta" href="' + escapeHtml(c.url) + '" target="_blank" rel="noopener sponsored">' + escapeHtml(c.ctaLabel || '쿠팡에서 보기') + '</a>' +
      '</div>';
    slot.hidden = false;
    slot.setAttribute('data-slot-state', 'active');
  }

  /* 중간 쿠팡 추천 카드 — 사이트 톤의 '팁 카드' (입력 폼 바로 아래 · 첫 로드부터 항상 노출)
     탭 패널마다 같은 슬롯이 있어, 활성 탭의 폼 바로 아래에 카드 전체가 링크인 팁 카드로 표시한다.
     쿠팡 파트너스 고지는 카드 하단의 작은 회색 주석(쿠팡 파트너스 + 공식 문구)으로 조용히 표시한다. */
  function renderCoupangMidSlot(cfg) {
    var slots = $all('.coupang-mid-slot');
    if (!slots.length) return;
    var c = (cfg && cfg.coupangMidBanner) || {};
    if (!c.enabled || !c.url) {
      slots.forEach(function (slot) {
        slot.hidden = true;
        slot.setAttribute('data-slot-state', 'disabled');
        slot.innerHTML = '';
      });
      return;
    }
    var disclosure = c.disclosure || POLICY.standardDisclosure;
    var html =
      '<a class="tip-pick" data-coupang-mid="card" href="' + escapeHtml(c.url) + '" target="_blank" rel="noopener sponsored" aria-label="' + escapeHtml(c.title || '쿠팡 파트너스 추천') + '">' +
        (c.kicker ? '<span class="tip-pick-kicker">' + escapeHtml(c.kicker) + '</span>' : '') +
        '<span class="tip-pick-title">' + escapeHtml(c.title || '') + '</span>' +
        (c.description ? '<span class="tip-pick-desc">' + escapeHtml(c.description) + '</span>' : '') +
        '<span class="tip-pick-more" data-coupang-mid="cta">' + escapeHtml(c.ctaLabel || '자세히 보기') + ' <span aria-hidden="true">→</span></span>' +
        '<span class="tip-pick-foot"><span class="tip-pick-partner">쿠팡 파트너스</span><span data-coupang-mid="disclosure">' + escapeHtml(disclosure) + '</span></span>' +
      '</a>';
    slots.forEach(function (slot) {
      slot.innerHTML = html;
      slot.hidden = false;
      slot.setAttribute('data-slot-state', 'active');
    });
  }

  function renderSlots() {
    var cfg = window.SEVERANCE_CALC_CONFIG || {};
    renderAiFinderSlot(cfg);
    renderCoupangSlot(cfg);
    renderCoupangMidSlot(cfg);
  }

  /* ------------------------------------------------------------------ *
   *  입력 보조
   * ------------------------------------------------------------------ */
  function attachMoneyInput(el) {
    if (!el) return;
    el.addEventListener('blur', function () {
      if (el.value.trim() === '') return;
      el.value = fmtNum(numOf(el.value));
    });
  }

  function wireTabs() {
    var tabs = $all('[role="tab"]');
    var panels = $all('[role="tabpanel"]');
    function activate(tab) {
      tabs.forEach(function (t) {
        var on = t === tab;
        t.classList.toggle('is-active', on);
        t.setAttribute('aria-selected', on ? 'true' : 'false');
        t.setAttribute('tabindex', on ? '0' : '-1');
      });
      panels.forEach(function (p) {
        p.hidden = p.id !== tab.getAttribute('aria-controls');
      });
    }
    tabs.forEach(function (tab, idx) {
      tab.addEventListener('click', function () { activate(tab); });
      tab.addEventListener('keydown', function (ev) {
        var target = null;
        if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') target = tabs[(idx + 1) % tabs.length];
        else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') target = tabs[(idx - 1 + tabs.length) % tabs.length];
        else if (ev.key === 'Home') target = tabs[0];
        else if (ev.key === 'End') target = tabs[tabs.length - 1];
        if (target) { ev.preventDefault(); activate(target); target.focus(); }
      });
    });
  }

  /* ------------------------------------------------------------------ *
   *  초기화
   * ------------------------------------------------------------------ */
  function init() {
    applySiteMeta();
    renderSlots();
    wireTabs();

    ['#un-wage', '#sev-wage', '#lv-wage'].forEach(function (sel) { attachMoneyInput($(sel)); });

    var unForm = $('#unemployment-form');
    if (unForm) {
      unForm.addEventListener('input', recalcUnemployment);
      unForm.addEventListener('change', recalcUnemployment);
    }
    var sevForm = $('#severance-form');
    if (sevForm) {
      sevForm.addEventListener('input', recalcSeverance);
      sevForm.addEventListener('change', recalcSeverance);
    }
    var lvForm = $('#leave-form');
    if (lvForm) {
      lvForm.addEventListener('input', recalcLeave);
      lvForm.addEventListener('change', recalcLeave);
    }

    var unReset = $('#un-reset');
    if (unReset) unReset.addEventListener('click', function () { unForm.reset(); recalcUnemployment(); });
    var sevReset = $('#sev-reset');
    if (sevReset) sevReset.addEventListener('click', function () { sevForm.reset(); recalcSeverance(); });
    var lvReset = $('#lv-reset');
    if (lvReset) lvReset.addEventListener('click', function () { lvForm.reset(); recalcLeave(); });

    var unCopy = $('#un-copy');
    if (unCopy) unCopy.addEventListener('click', function () { copyAndToast(state.un ? buildUnemploymentShareText(state.un) : ''); });
    var sevCopy = $('#sev-copy');
    if (sevCopy) sevCopy.addEventListener('click', function () { copyAndToast(state.sev ? buildSeveranceShareText(state.sev) : ''); });
    var lvCopy = $('#lv-copy');
    if (lvCopy) lvCopy.addEventListener('click', function () { copyAndToast(state.lv ? buildLeaveShareText(state.lv) : ''); });

    recalcUnemployment();
    recalcSeverance();
    recalcLeave();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  /* 검증·재사용을 위한 공개 API (DOM과 무관한 순수 함수) */
  window.SeveranceCalcAPI = {
    POLICY: POLICY,
    refundDaysFor: refundDaysFor,
    calcUnemployment: calcUnemployment,
    calcSeverance: calcSeverance,
    calcSeveranceTax: calcSeveranceTax,
    calcLeave: calcLeave,
    serviceMonthsOf: serviceMonthsOf,
    parseYMD: parseYMD
  };
})();
