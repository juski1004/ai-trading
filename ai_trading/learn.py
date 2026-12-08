"""주간 추천 스스로 학습 (2026-12-08 사용자: "다른 종목을 들어갔으면 어땠는지, 수익·손실이 어떤 조건에서 났는지
차트·지표 분석 총동원해서 스스로 학습해 수익 나는 방법을 발전시키고, 월요일 추천 종목을 신중하게").

  python -m ai_trading.learn study            앱 점수 종목 전부 × 약 4년 주간(월 시가 진입 → 금 종가) 가상 매매로
                                              규칙 후보를 시험 → 가장 나은 규칙을 PICKS/study.json 에 저장 + 요약 출력
  python -m ai_trading.learn pick             저장된 규칙으로 지금(직전 거래일 종가 기준) 추천 후보 출력

금요일 오후 보고가 study 를 다시 돌린다(그 주 결과까지 넣어 다시 학습). 월요일 오전 보고의 picks 가 이 규칙을 쓴다.
배운 것(2022-12~2026-11, 78종목, 208주): 단기로 많이 오른 종목(전날 급등·볼린저 위쪽·RSI 높음)은 다음 주 성적이 나쁘고,
장기 상승(120일선 위) 중 잠깐 눌린 종목이 좋았다. 눌린 날 거래량이 터진 종목(진짜 악재)은 나빴다.
주의: 지금 종목 목록으로 과거를 본 것이라 사라진 종목은 빠져 있다(생존 편향). 수수료·세금(주 0.25%쯤) 별도. 참고용.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path

import pandas as pd

from .report import PICKS, SITE, KST, UA

COST = 0.25          # 한 주 사고팔 때 수수료·세금 대략 (%)
STOP, TARGET = -5.0, 10.0
RECENT = 104          # 최근 2년(주)으로 규칙 고르기


def _get(url: str):
    for k in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r: return json.loads(r.read())
        except Exception:
            time.sleep(1 + k)
    return []


def universe() -> dict:
    s = _get(SITE + "scores.json").get("stocks", {})
    return {v["code"]: v.get("name") or v["code"] for v in s.values()}


def bars(code: str, kind: str = "item") -> pd.DataFrame:
    end = dt.datetime.now(KST).strftime("%Y%m%d")
    d = _get(f"https://api.stock.naver.com/chart/domestic/{kind}/{code}/day?startDateTime=20220601&endDateTime={end}")
    df = pd.DataFrame([{"d": pd.Timestamp(x["localDate"]), "o": x["openPrice"], "h": x["highPrice"], "l": x["lowPrice"],
                        "c": x["closePrice"], "v": x.get("accumulatedTradingVolume") or 0} for x in d if x.get("closePrice")])
    return df.set_index("d") if len(df) else df


def feats(df: pd.DataFrame) -> pd.DataFrame:
    c = df.c; f = pd.DataFrame(index=df.index)
    ma20, ma120 = c.rolling(20).mean(), c.rolling(120).mean()
    f["r1"] = c.pct_change() * 100; f["r5"] = c.pct_change(5) * 100; f["r20"] = c.pct_change(20) * 100
    f["d20"] = (c / ma20 - 1) * 100; f["d120"] = (c / ma120 - 1) * 100
    f["slope20"] = (ma20 / ma20.shift(5) - 1) * 100
    f["ma_up"] = ((c.rolling(5).mean() > ma20) & (ma20 > c.rolling(60).mean())).astype(int)
    dl = c.diff(); up = dl.clip(lower=0).ewm(alpha=1 / 14).mean(); dn = (-dl.clip(upper=0)).ewm(alpha=1 / 14).mean()
    f["rsi"] = 100 - 100 / (1 + up / dn)
    macd = c.ewm(span=12).mean() - c.ewm(span=26).mean(); f["macd_pos"] = (macd > 0).astype(int)
    tr = pd.concat([df.h - df.l, (df.h - c.shift()).abs(), (df.l - c.shift()).abs()], axis=1).max(axis=1)
    f["atr"] = tr.rolling(14).mean() / c * 100
    f["vol1"] = df.v / df.v.rolling(20).mean()
    f["bb"] = (c - ma20) / (c.rolling(20).std() * 2)
    return f


def _rank(g):  # 눌림 점수: 전날 덜 오르고 · 볼린저 아래쪽 · RSI 낮을수록 높음
    return -g.r1.rank() - g.bb.rank() - g.rsi.rank()


RULES = {
    "추세 따라가기 (예전 방식)": (lambda g: (g.ma_up == 1) & (g.macd_pos == 1) & g.rsi.between(50, 70) & g.d20.between(0, 6) & (g.atr < 4) & (g.r1 < 5),
                           lambda g: g.slope20),
    "장기 상승 중 눌림": (lambda g: g.d120 > 0, _rank),
    "장기 상승 중 눌림 · 거래량 터진 종목 제외": (lambda g: (g.d120 > 0) & (g.vol1 < 1.3), _rank),
    "장기 상승 중 눌림 · 거래량 터짐·너무 잠잠 제외": (lambda g: (g.d120 > 0) & (g.vol1 < 1.3) & (g.atr >= 3), _rank),
}
DEFAULT = "장기 상승 중 눌림 · 거래량 터진 종목 제외"


def dataset(n_names: dict | None = None):
    names = n_names or universe(); K = bars("KOSPI", "index")
    days = K.index; iso = days.isocalendar()
    weeks = [(g.iloc[0], g.iloc[-1]) for _, g in pd.Series(days, index=days).groupby([iso.year.values, iso.week.values])]
    kvol = (K.c.pct_change().rolling(20).std() * 100)
    rows, latest = [], []
    for code, name in names.items():
        df = bars(code)
        if len(df) < 200: continue
        f = feats(df)
        last = f.iloc[-1].to_dict() | {"code": code, "name": name, "close": float(df.c.iloc[-1]), "day": str(df.index[-1].date())}
        latest.append(last)
        for ent, ex in weeks:
            if ent not in df.index or ex not in df.index: continue
            i = df.index.get_loc(ent)
            if i < 130: continue
            w = df.loc[ent:ex]; o = w.o.iloc[0]
            if not o: continue
            x = f.iloc[i - 1].to_dict()
            r = (w.c.iloc[-1] / o - 1) * 100; rs = r
            for _, b in w.iterrows():
                if (b.l / o - 1) * 100 <= STOP: rs = min(STOP, (b.o / o - 1) * 100); break
                if (b.h / o - 1) * 100 >= TARGET: rs = TARGET; break
            x.update({"code": code, "name": name, "wk": ent, "ret": r, "ret_st": rs, "done": ex < days[-1] or days[-1].weekday() == 4})
            rows.append(x)
    D = pd.DataFrame(rows); D = D[D.done]
    return D, pd.DataFrame(latest), float(kvol.iloc[-1]), K


def backtest(D, rule, n=3, col="ret_st"):
    filt, rank = RULES[rule]; out = []
    for wk, g in D.groupby("wk"):
        g = g[filt(g)]
        out.append((wk, g.assign(sc=rank(g)).nlargest(n, "sc")[col].mean() - COST if len(g) else 0.0))
    return pd.Series(dict(out)).sort_index()


def _stat(r: pd.Series) -> dict:
    if not len(r): return {}
    e = (1 + r / 100).cumprod()
    return {"weeks": len(r), "avg": round(r.mean(), 2), "win": round((r > 0).mean() * 100), "cum": round((e.iloc[-1] - 1) * 100, 1),
            "mdd": round((e / e.cummax() - 1).min() * 100, 1)}


def review(D) -> list[str]:
    """우리가 실제로 추천한 종목: 그 주 진입 때 지표가 어땠는지 (수익·손실 조건)."""
    out = []
    for f in sorted(PICKS.glob("????-??-??.json")):
        wk = pd.Timestamp(f.stem); g = D[D.wk == wk]
        if not len(g): continue
        g = g.assign(sc=_rank(g)); g["pct"] = g.sc.rank(pct=True)
        for p in json.loads(f.read_text(encoding="utf-8"))["picks"]:
            r = g[g.code == p["code"]]
            if not len(r): continue
            r = r.iloc[0]
            tag = "단기 과열 쪽(학습상 불리)" if r.pct < 0.4 else "눌림 쪽(학습상 유리)" if r.pct > 0.7 else "중간"
            out.append(f"{f.stem} {p['name']}: 주간 {r.ret:+.1f}% · 전날 {r.r1:+.1f}% · RSI {r.rsi:.0f} · 20일선 {r.d20:+.1f}% · 거래량 {r.vol1:.1f}배 → {tag}")
    return out


def study() -> str:
    D, L, kv, _ = dataset()
    wks = sorted(D.wk.unique()); cut = wks[-RECENT] if len(wks) > RECENT else wks[0]
    res = {}
    for name in RULES:
        r = backtest(D, name)
        res[name] = {"recent": _stat(r[r.index >= cut]), "early": _stat(r[r.index < cut]), "all": _stat(r)}
    allr = D.groupby("wk").ret.mean() - COST
    res["78종목 똑같이 사기 (기준)"] = {"recent": _stat(allr[allr.index >= cut]), "early": _stat(allr[allr.index < cut]), "all": _stat(allr)}
    ok = [k for k in RULES if res[k]["early"].get("avg", -9) > 0 and res[k]["recent"].get("avg", -9) > 0]
    best = max(ok, key=lambda k: (res[k]["recent"]["avg"], -abs(res[k]["recent"]["mdd"]))) if ok else DEFAULT
    j = {"made": dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "rule": best, "weeks": len(wks), "stocks": int(D.code.nunique()),
         "kospi_vol20": round(kv, 2), "results": res, "review": review(D),
         "note": "월 시가 진입 → 금 종가(손절 -5%·익절 +10% 먼저 닿으면 그때), 3종목 똑같이, 수수료·세금 0.25%/주 뺀 값. 지금 종목 목록 기준(생존 편향)."}
    PICKS.mkdir(parents=True, exist_ok=True); (PICKS / "study.json").write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
    return study_md(j)


def study_md(j: dict) -> str:
    out = [f"## 스스로 학습 ({j['stocks']}종목 × {j['weeks']}주 가상 매매)"]
    for k, v in j["results"].items():
        r = v["recent"]
        if r: out.append(f"- {k}: 최근 2년 주평균 {r['avg']:+.2f}% · 수익 주 {r['win']}% · 누적 {r['cum']:+.0f}% · 최대 낙폭 {r['mdd']:.0f}%")
    out.append(f"- 이번 주부터 쓰는 규칙: **{j['rule']}**")
    if j["kospi_vol20"] >= 2.5: out.append(f"- 코스피 변동성 경보(20일 하루 평균 흔들림 {j['kospi_vol20']:.1f}%): 계획 금액의 절반만 권장")
    if j["review"]: out += ["- 지난 추천 돌아보기:"] + [f"  - {x}" for x in j["review"][-6:]]
    return "\n".join(out)


def load_study() -> dict:
    f = PICKS / "study.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def pick_rows(n: int = 3) -> tuple[list[dict], dict]:
    """저장된 규칙(없으면 기본)으로 직전 거래일 종가 기준 추천. 진입가 = 그 종가, 손절 -5%, 익절 +10%."""
    st = load_study(); rule = st.get("rule") or DEFAULT
    names = universe(); rows = []
    for code, name in names.items():
        df = bars(code)
        if len(df) < 200: continue
        rows.append(feats(df).iloc[-1].to_dict() | {"code": code, "name": name, "close": float(df.c.iloc[-1])})
    L = pd.DataFrame(rows); L["pct"] = _rank(L).rank(pct=True); filt, rank = RULES[rule]; g = L[filt(L)]
    g = g.assign(sc=rank(g)).nlargest(n, "sc")
    sc = {v["code"]: v for v in (_get(SITE + "scores.json").get("stocks", {}) or {}).values()}
    out = []
    for _, r in g.iterrows():
        e = r.close; v = verdict(r.to_dict(), sc.get(r.code), float(r.pct))
        out.append({"code": r.code, "name": r["name"], "entry": e, "target": round(e * (1 + TARGET / 100), -1), "stop": round(e * (1 + STOP / 100), -1),
                    "score": round(float(r.sc), 3), "label": "학습 규칙", "risk": "보통" if r.atr < 5 else "높음", "expect": "상승", "rule": rule,
                    "verdict": v, "why": [verdict_line(v)]})
    return out, st


# ---------- 한눈에 판정 (2026-12-08 사용자: "어느 규칙 몇 개 적합·몇 개 부적합, 최종 진입 타이밍, 현재 점수를 한눈에") ----------
def _op(s: dict, agent: str) -> float:
    return next((o["score"] for o in s.get("opinions", []) if o["agent"] == agent), 0.0)


def verdict(f: dict, s: dict | None, pct: float | None) -> dict:
    """f = feats 마지막 줄, s = 앱 scores.json 종목, pct = 이번 눌림 순위(0~1, 1이 가장 좋음).
    규칙 9개(학습 3 + 앱 분석 6)를 적합/부적합으로, 진입 타이밍 한 줄."""
    s = s or {}; chk = []
    add = lambda name, ok, why: chk.append({"r": name, "ok": bool(ok), "why": why})
    add("장기 상승", f["d120"] > 0, f"120일선 {f['d120']:+.1f}%")
    hot = f["rsi"] >= 60 or f["d20"] >= 3 or f["r1"] >= 2
    add("눌림 자리", not hot, f"RSI {f['rsi']:.0f} · 20일선 {f['d20']:+.1f}% · 전날 {f['r1']:+.1f}%")
    add("거래량 정상", f["vol1"] < 1.3, f"평소의 {f['vol1']:.1f}배")
    if s:
        add("시장 흐름", _op(s, "JOY") >= 0, "코스피 흐름")
        add("수급", _op(s, "OSCAR") >= 0, "거래량·수급 의견")
        add("추세", _op(s, "RAY") >= 0, "이동평균·MACD")
        add("재무", (s.get("fin_score") if s.get("fin_score") is not None else 2.5) >= 3, f"재무 {s.get('fin_score') if s.get('fin_score') is not None else '-'}/5")
        add("위험도", s.get("risk", {}).get("level") != "높음", f"위험 {s.get('risk', {}).get('level', '-')}")
    add("변동성 적당", 2 <= f["atr"] <= 8, f"하루 흔들림 {f['atr']:.1f}%")
    ok = sum(c["ok"] for c in chk)
    if f["d120"] <= 0: t, tone = "보류 · 장기 하락 추세 (120일선 아래)", "neg"
    elif f["vol1"] >= 1.3 and f["r1"] < 0: t, tone = "기다리기 · 거래량 터진 매도, 하루 이틀 지켜보기", "neu"
    elif hot: t, tone = "기다리기 · 단기 과열, 20일선 근처로 눌릴 때", "neu"
    elif pct is not None and pct >= 0.85:
        t, tone = ("진입 적기 · 위험 높음이라 비중 작게, 손절 -5%" if s.get("risk", {}).get("level") == "높음" else "진입 적기 · 다음 장 시가 근처, 손절 -5%"), "pos"
    else: t, tone = "관심 · 조금 더 눌리면 진입", "neu"
    pts = round((s.get("score", 0) + 1) / 2 * 100) if s else None
    return {"ok": ok, "no": len(chk) - ok, "checks": chk, "timing": t, "tone": tone, "pts": pts,
            "rank": None if pct is None else round(pct * 100)}


def verdict_line(v: dict) -> str:
    return f"규칙 적합 {v['ok']} · 부적합 {v['no']} · 진입: {v['timing']}" + (f" · 점수 {v['pts']}점" if v.get("pts") is not None else "")


def rules_file(out: str, scores_path: str | None = None) -> str:
    """앱용 data/rules.json: 종목마다 한눈에 판정."""
    sc = json.load(open(scores_path, encoding="utf-8")) if scores_path else _get(SITE + "scores.json")
    stocks = sc.get("stocks", {}); rows = []
    for sym, s in stocks.items():
        df = bars(s["code"])
        if len(df) < 200: continue
        rows.append(feats(df).iloc[-1].to_dict() | {"sym": sym})
    L = pd.DataFrame(rows); L["pct"] = _rank(L).rank(pct=True)
    st = load_study()
    res = {r.sym: verdict(r.to_dict(), stocks[r.sym], float(r.pct)) for _, r in L.iterrows()}
    j = {"date": sc.get("date"), "rule": st.get("rule") or DEFAULT, "stocks": res}
    Path(out).parent.mkdir(parents=True, exist_ok=True); Path(out).write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
    return f"rules: {len(res)}종목 → {out}"


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "study"
    if cmd == "study": print(study())
    elif cmd == "rules": print(rules_file(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None))
    else:
        rows, st = pick_rows()
        for r in rows: print(r["name"], r["code"], f"{r['entry']:,.0f}", r["why"])
