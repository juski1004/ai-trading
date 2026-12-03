"""인스타그램 공식 API로 직접 올리기 (미라 대신, 무료).

사이트(GitHub Pages)에 이미 공개된 카드·릴스 파일 주소를 인스타에 넘겨 게시한다.
토큰: 환경변수 IG_ACCESS_TOKEN
 - 통합 로그인(시스템 사용자 토큰, 만료 없음) → graph.facebook.com + 인스타 계정 ID (IG_USER_ID, 없으면 자동으로 찾음)
 - Instagram 로그인 토큰(IG로 시작) → graph.instagram.com + me

사용:
  python tools/ig_publish.py check                 # 토큰·계정 확인, 남은 기간 표시 (게시 안 함)
  python tools/ig_publish.py cards  [--tags "#a #b"] # 오늘 장마감 카드 5장 (캐러셀)
  python tools/ig_publish.py cardsreel [--tags ..]  # 장마감 카드로 만든 릴스 (목: 어제 퀴즈 정답 줄 추가)
  python tools/ig_publish.py quiz                    # 토 12:00 주간 차트 퀴즈 릴스 (2026-11-12 일정 재편)
  python tools/ig_publish.py term [--date YYYY-MM-DD]  # 주말 용어 카드
  python tools/ig_publish.py reel                   # 목 12:00 앱 홍보 릴스
공통: --force (날짜가 오늘이 아니어도, 이미 올린 것 같아도 올림)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT_DIR = __import__("pathlib").Path(__file__).resolve().parents[1]
TOKEN = os.environ.get("IG_ACCESS_TOKEN", "")
IG_API = "https://graph.instagram.com/v23.0"
FB_API = "https://graph.facebook.com/v23.0"
IGLOGIN = TOKEN.startswith("IG")
API = IG_API if IGLOGIN else FB_API
_UID: list[str] = []


def pick_api() -> None:
    """토큰 종류를 앞글자로만 판단하면 틀릴 수 있어(인스타 로그인으로 만든 EAA 토큰 등),
    인스타 주소에서 먼저 확인해 보고 되면 그쪽을 쓴다. 안 되면 페이스북 주소 그대로."""
    global IGLOGIN, API
    q = urllib.parse.urlencode({"fields": "user_id,username", "access_token": TOKEN})
    try:
        with urllib.request.urlopen(f"{IG_API}/me?{q}", timeout=30) as r:
            if json.loads(r.read()).get("username"):
                IGLOGIN, API = True, IG_API
                return
    except (urllib.error.URLError, ValueError):
        pass
    IGLOGIN, API = False, FB_API


def uid() -> str:
    """게시할 인스타 계정 ID. Instagram 로그인 토큰은 me, 통합 로그인은 실제 ID."""
    if IGLOGIN: return "me"
    if not _UID:
        u = os.environ.get("IG_USER_ID", "").strip()
        if not u:  # 토큰에 연결된 페이지 → 인스타 비즈니스 계정 순으로 찾기
            for pg in call("GET", "me/accounts", fields="instagram_business_account{id,username}").get("data", []):
                ib = pg.get("instagram_business_account")
                if ib: u = ib["id"]; break
        if not u:
            raise SystemExit("인스타 계정 ID를 못 찾음 → GitHub 비밀값 IG_USER_ID 에 넣어 주세요")
        _UID.append(u)
    return _UID[0]
SITE = os.environ.get("SITE_BASE", "https://juski1004.github.io/ai-trading/data/")
KST = dt.timezone(dt.timedelta(hours=9))


def today() -> str:
    return dt.datetime.now(KST).strftime("%Y-%m-%d")


def call(method: str, path: str, **params) -> dict:
    params["access_token"] = TOKEN
    url = path if path.startswith("http") else f"{API}/{path}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            # 토큰은 절대 출력하지 않음
            if e.code >= 500 and attempt < 2:
                time.sleep(5 * (attempt + 1)); continue
            raise SystemExit(f"[인스타 API 오류 {e.code}] {body[:500]}")
    raise SystemExit("[인스타 API] 재시도 실패")


ROOT = SITE.rsplit("data/", 1)[0]  # 사이트 맨 위 (미리 만든 content/ 가 여기 있음)


def fetch_json(rel: str, base: str = "") -> dict:
    with urllib.request.urlopen((base or SITE) + rel + f"?v={int(time.time())}", timeout=30) as r:
        return json.loads(r.read())


def try_json(rel: str, base: str = "") -> dict:
    """없을 수도 있는 파일 (그날 새로 만든 릴스·용어 카드): 없으면 빈 값."""
    try:
        return fetch_json(rel, base)
    except (urllib.error.URLError, ValueError):
        return {}


def url(rel: str) -> str:
    """rel: data/ 기준 경로, 또는 http 로 시작하는 전체 주소.
    인스타 API는 JPEG만 받으므로 .png 는 데이터 실행이 같이 만든 .jpg 사본을 쓴다."""
    if rel.endswith(".png"): rel = rel[:-4] + ".jpg"
    base = "" if rel.startswith("http") else SITE
    return base + rel + f"?v={int(time.time())}"  # 인스타가 옛 파일(캐시)을 가져가지 않게


def wait_ready(cid: str, minutes: int = 8) -> None:
    end = time.time() + minutes * 60
    while time.time() < end:
        st = call("GET", cid, fields="status_code,status").get("status_code")
        if st == "FINISHED": return
        if st in ("ERROR", "EXPIRED"): raise SystemExit(f"[인스타] 미디어 처리 실패: {st}")
        time.sleep(6)
    raise SystemExit("[인스타] 미디어 처리 시간 초과")


def already_posted(caption: str, reel: bool = False) -> bool:
    """20시간 안에 같은 첫 줄 + 같은 종류(릴스/피드)로 올린 게 있으면 True.
    카드(캐러셀)와 카드 릴스는 캡션이 같아도 서로 다른 게시물이라 종류까지 본다."""
    first = caption.strip().splitlines()[0].strip()
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=20)
    for m in call("GET", f"{uid()}/media", fields="caption,timestamp,media_product_type", limit=10).get("data", []):
        ts = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        is_reel = m.get("media_product_type") == "REELS"
        if ts >= since and is_reel == reel and (m.get("caption") or "").strip().splitlines()[:1] == [first]:
            return True
    return False


# 첫 댓글: 팔로우·댓글 참여 유도 (2026-10-30 사용자 지시). '연구소'는 넣지 않음 → 우리 댓글이 DM 자동화를 건드리지 않게
COMMENTS = {
    "cards": "📌 매일 장마감 현황이 궁금하면 팔로우해 두세요! 평일 17시 50분, 1분 요약으로 정리해 드려요\n💬 내일 코스피는 오를까요, 내릴까요? 댓글로 ↑ 또는 ↓ 남겨 주세요",
    "term": "📌 주말마다 주식 용어 하나씩! 팔로우하고 저장해 두면 헷갈릴 때 바로 꺼내 볼 수 있어요\n💬 다음에 알고 싶은 용어를 댓글로 남겨 주세요",
    "quiz": "💬 1(오른다) 또는 2(내린다)로 골라 주세요! 정답은 다음 주 토요일 12시 퀴즈 릴스에서 공개해요\n📌 팔로우해 두면 정답 릴스를 놓치지 않아요",
    "reel": "🧩 퀴즈 정답은 댓글로 1 또는 2! 토요일 12시에 정답 공개해요\n📌 팔로우하면 차트 퀴즈와 투자 공부 릴스를 받아볼 수 있어요\n💬 모의투자 앱이 궁금하면 캡션의 키워드를 댓글로 남겨 주세요, DM으로 보내 드려요",
}
# 2026-11-22: 인스타를 '그날의 기록 | 1분 실화'(유튜브 쇼츠와 같은 영상)로 바꿈
COMMENTS["history"] = ("🎬 본편이 궁금하면 👉 프로필(@geunal.record.kr)을 눌러 유튜브 링크로 이동하세요! 「그날의 기록 | 1분 실화」 채널에 전체 이야기가 있어요\n"
                       "📌 매주 월·수·금 저녁 5시 30분, 기록에 남은 실화를 올려요. 팔로우해 두면 놓치지 않아요\n"
                       "💬 다음에 듣고 싶은 사건이나 전설을 댓글로 알려 주세요")  # 2026-11-30 사용자: 본편은 이미 공개 → 프로필 눌러 이동 유도
# 2026-11-27 사용자: 쇼츠·릴스 설명·댓글에 본편 시간·채널 안내가 없음 → 이미 올린 릴스에 본편 안내 댓글
HISTORY_CTA = os.environ.get("HISTORY_CTA_TEXT") or "🎬 본편이 궁금하면 👉 프로필(@geunal.record.kr)을 눌러 유튜브 링크로 이동하세요! 「그날의 기록 | 1분 실화」 채널에 전체 이야기가 있어요"
OLD_CTA = ("토요일 낮 12시", "프로필에 있는 유튜브 링크를 눌러")  # 예전 본편 안내 문구
WHAT = ""


LAST_CAPTION = ""  # 방금 올린 게시물 캡션 → 첫 댓글에도 같은 해시태그 8개를 붙임


def tags_of(caption: str) -> str:
    """캡션 맨 끝 해시태그 줄(큰4+작은4) 그대로"""
    for l in reversed((caption or "").strip().splitlines()):
        if l.strip().startswith("#"): return " ".join(re.findall(r"#\S+", l))
    return ""


def comment(mid: str, kind: str, caption: str = "") -> None:
    text = COMMENTS.get(kind)
    if not text: return
    tg = tags_of(caption or LAST_CAPTION)  # 2026-11-01 사용자 지시: 본문과 댓글 모두 해시태그 8개
    if tg and tg not in text: text = f"{text}\n\n{tg}"
    try:
        mine = call("GET", f"{mid}/comments", fields="username,text").get("data", [])
        if any(c.get("text") == text for c in mine): print("[댓글] 이미 있음"); return
        call("POST", f"{mid}/comments", message=text); print("[댓글] 팔로우 유도 댓글 달았음")
    except SystemExit as e:  # 댓글이 실패해도 게시는 성공으로
        print(f"[댓글 실패] {e}")


def publish(container: str) -> str:
    wait_ready(container)
    mid = call("POST", f"{uid()}/media_publish", creation_id=container)["id"]
    link = call("GET", mid, fields="permalink").get("permalink", "")
    print(f"게시 완료: {link}")
    comment(mid, "cards" if WHAT in ("cards", "cardsreel") else "term" if WHAT in ("termreel", "study") else WHAT)
    return link


def _threads(caption: str, **media) -> None:
    """인스타에 올린 것을 스레드에도 (토큰 없거나 실패해도 인스타 게시는 성공으로 둠)."""
    try:
        import threads_publish as T
        print(T.mirror(caption, **media))
    except Exception as e:
        print(f"[스레드 건너뜀] {e}")


def post_carousel(images: list[str], caption: str) -> str:
    global LAST_CAPTION; LAST_CAPTION = caption
    kids = [call("POST", f"{uid()}/media", image_url=url(p), is_carousel_item="true")["id"] for p in images]
    for k in kids: wait_ready(k, 3)
    c = call("POST", f"{uid()}/media", media_type="CAROUSEL", children=",".join(kids), caption=caption)["id"]
    link = publish(c)
    _threads(caption, images=[url(p) for p in images])
    return link


def post_reel(video: str, cover: str | None, caption: str) -> str:
    global LAST_CAPTION; LAST_CAPTION = caption
    p = dict(media_type="REELS", video_url=url(video), caption=caption, share_to_feed="true")
    if cover: p["cover_url"] = url(cover)
    for n in range(2):  # 11/6: 인스타 쪽 '처리 실패(ERROR)'로 장마감 릴스가 빠짐 → 새로 한 번 더 (2026-11-09)
        try:
            link = publish(call("POST", f"{uid()}/media", **p)["id"]); break
        except SystemExit as e:
            if n or "처리 실패" not in str(e): raise
            print(f"{e} → 1분 뒤 다시 올림"); time.sleep(60); p["video_url"] = url(video)
    _threads(caption, video=url(video))
    return link


def gh(method: str, path: str, body: dict | None = None) -> dict:
    """GitHub API (Actions 안에서만: GH_TOKEN·GITHUB_REPOSITORY)."""
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        t = r.read()
        return json.loads(t) if t else {}


def ensure_today_cards(j: dict, wait_min: int = 45) -> dict:
    """오늘 카드가 아직 없을 때 (미라 예약 작업이 하던 일):
    오늘 15:30 이후 데이터 실행이 없으면 trade.yml(data)을 직접 실행시키고, 카드가 나올 때까지 기다린다."""
    if not (os.environ.get("GH_TOKEN") and os.environ.get("GITHUB_REPOSITORY")):
        return j
    now = dt.datetime.now(KST)
    if now.weekday() >= 5 or now.hour < 16:  # 주말이거나 장마감 데이터 시간 전이면 그대로
        return j
    since = now.replace(hour=15, minute=30, second=0, microsecond=0).astimezone(dt.timezone.utc)
    runs = gh("GET", "actions/workflows/trade.yml/runs?per_page=10").get("workflow_runs", [])
    recent = [r for r in runs if dt.datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc) >= since]
    # 끝난 실행이 있는데도 카드가 오늘 날짜가 아니면 그건 데이터 실행이 아니었던 것(예: 늦게 돈 낮 cycle) → 지금 도는 게 없으면 직접 실행 (2026-11-02)
    recent = [r for r in recent if r["status"] in ("queued", "in_progress", "waiting", "pending")]
    if not recent:
        print("[데이터] 오늘 장마감 데이터 실행이 없어 직접 실행시킴")
        gh("POST", "actions/workflows/trade.yml/dispatches", {"ref": "main", "inputs": {"command": "data"}})
    else:
        print(f"[데이터] 오늘 데이터 실행 {len(recent)}건 있음 (상태: {', '.join(r['status'] for r in recent)}) → 카드 기다림")
    end = time.time() + wait_min * 60
    while time.time() < end:
        time.sleep(120)
        j = fetch_json("cards/cards.json")
        if j["date"] == today():
            print("[데이터] 오늘 카드 준비됨")
            time.sleep(60)  # JPG 사본까지 사이트에 다 올라가게 잠깐 더
            return j
    return j


def skip(msg: str) -> None:
    """올릴 게 없을 때(휴장일·이미 올림 등): 실패가 아니므로 정상 종료 → 실패 알림 이슈가 안 생김."""
    print(msg)
    sys.exit(0)


def mover_tags() -> str:
    """그날 가장 많이 오른·내린 종목 이름 해시태그 2개 (미라 예약 작업이 하던 것)."""
    try:
        st = [s for s in fetch_json("scores.json").get("stocks", {}).values() if s.get("chg") is not None]
        st.sort(key=lambda s: s["chg"])
        return " ".join("#" + s["name"].replace(" ", "") for s in (st[-1], st[0])) if st else ""
    except Exception:  # 태그가 없어도 게시는 계속
        return ""


def with_tags(caption: str, tags: str) -> str:
    tags = " ".join(t for t in tags.split() if t.startswith("#") and t not in caption)
    return f"{caption} {tags}".rstrip() if tags else caption


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["check", "cards", "cardsreel", "term", "reel", "termreel", "quiz", "study", "stats", "comment", "history", "history-cta"])
    ap.add_argument("--tags", default="")
    ap.add_argument("--date", default="")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    global WHAT; WHAT = a.what
    if not os.environ.get("IG_ACCESS_TOKEN"):
        raise SystemExit("IG_ACCESS_TOKEN 비밀값이 없습니다 (GitHub 저장소 Settings → Secrets 에 넣어 주세요)")
    pick_api()
    print("연결 방식:", "Instagram 로그인 (graph.instagram.com)" if IGLOGIN else "Facebook 통합 로그인 (graph.facebook.com)")

    if a.what == "comment":  # 최근 24시간 게시물에 팔로우 유도 댓글이 없으면 달기
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
        for m in call("GET", f"{uid()}/media", fields="id,caption,timestamp,permalink", limit=10).get("data", []):
            if dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z") < since: continue
            c = m.get("caption") or ""; kind = "cards" if "장마감" in c.splitlines()[1:2] or "장마감" in c[:120] else "term" if "용어" in c[:80] else "reel"
            print(m.get("permalink"), kind); comment(m["id"], kind, c)
        return

    if a.what == "history-cta":  # 최근 7일 릴스 중 본편 안내 댓글이 없는 것에 달기
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=int(os.environ.get("CTA_DAYS", "7")))
        for m in call("GET", f"{uid()}/media", fields="id,caption,timestamp,permalink,media_product_type", limit=12).get("data", []):
            if dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z") < since or m.get("media_product_type") != "REELS": continue
            mine = call("GET", f"{m['id']}/comments", fields="id,text").get("data", [])
            for c in mine:  # 2026-11-30 사용자: '토요일 낮 12시 본편' 옛 안내 댓글은 지움 (본편은 이미 공개)
                if any(k in (c.get("text") or "") for k in OLD_CTA):
                    try: call("DELETE", c["id"]); print(m.get("permalink"), "옛 안내 댓글 지움")
                    except SystemExit as e: print(f"[지우기 실패] {e}")
            mine = [c for c in mine if not any(k in (c.get("text") or "") for k in OLD_CTA)]
            if any("프로필(@geunal.record.kr)을 눌러" in (c.get("text") or "") for c in mine): print(m.get("permalink"), "이미 있음"); continue
            tg = os.environ.get("CTA_TAGS") or tags_of(m.get("caption") or ""); text = HISTORY_CTA + (f"\n\n{tg}" if tg else "")
            try: call("POST", f"{m['id']}/comments", message=text); print(m.get("permalink"), "본편 안내 댓글 달았음")
            except SystemExit as e: print(m.get("permalink"), f"[댓글 실패] {e}")
        return

    if a.what == "history":  # 그날의 기록 쇼츠를 릴스로 (영상은 history-reel.yml 이 사이트 history/<날짜>/ 에 올려 둠)
        day = a.date or today(); base = os.environ.get("HISTORY_BASE", ROOT + "history/")
        j = try_json(f"{day}/reel.json", base)
        if not j.get("caption"): skip(f"{day} 그날의 기록 릴스 없음")
        if not a.force and already_posted(j["caption"], reel=True): skip("이미 올림")
        # 12/2 사용자: 인스타 목록 첫 화면에 제목이 크게 보이게 → 표지 그림(reel.jpg)이 있으면 같이 올림
        post_reel(f"{base}{day}/reel.mp4", f"{base}{day}/reel.jpg" if j.get("cover") else None, j["caption"])
        return

    if a.what == "check":
        # 진단: 토큰 종류(앞 4글자만)와 토큰이 볼 수 있는 계정 (토큰 값은 출력하지 않음)
        print(f"토큰 종류: {TOKEN[:4]}… ({'Instagram 로그인' if IGLOGIN else '페이스북/통합 로그인'})")
        KNOWN = "17841447147919785"  # ai.tooja.lab 인스타 계정 ID (메타 대시보드 표시값, 비밀 아님)
        print(f"[진단] IG_USER_ID 가 ai.tooja.lab ID와 같음: {os.environ.get('IG_USER_ID', '').strip() == KNOWN}")
        q = urllib.parse.urlencode({"fields": "user_id,username", "access_token": TOKEN})
        try:
            with urllib.request.urlopen(f"{IG_API}/me?{q}", timeout=30) as r: print(f"[진단] 인스타 주소 /me: {r.read()[:200]!r}")
        except urllib.error.HTTPError as e: print(f"[진단] 인스타 주소 /me 실패: {e.read()[:250]!r}")
        q = urllib.parse.urlencode({"fields": "username", "access_token": TOKEN})
        try:
            with urllib.request.urlopen(f"{FB_API}/{KNOWN}?{q}", timeout=30) as r: print(f"[진단] 페이스북 주소 /{KNOWN}: {r.read()[:200]!r}")
        except urllib.error.HTTPError as e: print(f"[진단] 페이스북 주소 /{KNOWN} 실패: {e.read()[:250]!r}")
        for path, f in (("me", "id,name"), ("me/accounts", "name,instagram_business_account{id,username}")):
            try: print(f"[진단] {path}: {json.dumps(call('GET', path, fields=f), ensure_ascii=False)[:400]}")
            except SystemExit as e: print(f"[진단] {path} 실패: {str(e)[:200]}")
        try:
            import threads_publish as T; msg = T.refresh(); print(msg)
            import re as _re
            m = _re.search(r"약 (\d+)일", msg)
            if m and int(m.group(1)) < 15:  # 연장이 안 되고 있으면 만료 2주 전에 실패로 알림(이슈)
                raise SystemExit(f"[스레드 토큰 곧 만료] {m.group(1)}일 남음 → 집 PC방에서 스레드 '사용자 토큰 생성기'로 새로 발급해 THREADS_TOKEN 교체")
        except ImportError as e: print(f"[스레드 확인 건너뜀] {e}")
        me = call("GET", uid(), fields="username,followers_count,media_count")
        print(f"연결된 계정: @{me.get('username')} · 팔로워 {me.get('followers_count')} · 게시물 {me.get('media_count')}")
        if IGLOGIN:  # Instagram 로그인 토큰: 60일 만료 → 여기서 연장
            r = call("GET", "https://graph.instagram.com/refresh_access_token", grant_type="ig_refresh_token")
            print(f"토큰 연장 완료 · 남은 기간 약 {int(r.get('expires_in', 0)) // 86400}일")
            return
        # 페이스북 사용자 토큰(그래프 API 탐색기 → 장기 토큰): 60일 만료, 자동 연장 불가 → 14일 전부터 실패로 알림
        exp = int(call("GET", "debug_token", input_token=TOKEN).get("data", {}).get("expires_at") or 0)
        if not exp:
            print("토큰 만료 없음")
            return
        left = (exp - time.time()) / 86400
        print(f"토큰 만료: {dt.datetime.fromtimestamp(exp, KST):%Y-%m-%d} (남은 {left:.0f}일)")
        if left < 14:
            raise SystemExit(f"[토큰 곧 만료] {left:.0f}일 남음 → 그래프 API 탐색기에서 토큰을 새로 만들어 "
                             "장기 토큰으로 연장한 뒤 GitHub 비밀값 IG_ACCESS_TOKEN 을 바꿔 주세요")
        return

    if a.what == "stats":
        # 최근 게시물 성과 (읽기만). 조회·도달은 insights 권한이 있을 때만 나옴
        me = call("GET", uid(), fields="username,followers_count,media_count")
        print(f"@{me.get('username')} · 팔로워 {me.get('followers_count')} · 게시물 {me.get('media_count')}")
        since = dt.datetime.now(KST) - dt.timedelta(days=int(a.date or 14))
        items = call("GET", f"{uid()}/media", limit=50,
                     fields="id,timestamp,media_type,media_product_type,like_count,comments_count,caption,permalink,thumbnail_url").get("data", [])
        print("날짜(KST)|종류|좋아요|댓글|조회|도달|저장|공유|캡션")
        for m in items:
            t = dt.datetime.strptime(m["timestamp"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc).astimezone(KST)
            if t < since: break
            ins = {}
            try:
                q = urllib.parse.urlencode({"metric": "views,reach,saved,shares", "access_token": TOKEN})
                with urllib.request.urlopen(f"{API}/{m['id']}/insights?{q}", timeout=30) as r:
                    ins = {d["name"]: d["values"][0]["value"] for d in json.loads(r.read()).get("data", [])}
            except (urllib.error.URLError, ValueError, KeyError, IndexError):
                pass
            cap = (m.get("caption") or "").replace("\n", " ")[:28]
            print(f"{t:%m-%d %H:%M}|{m.get('media_product_type') or m.get('media_type')}|{m.get('like_count')}|"
                  f"{m.get('comments_count')}|{ins.get('views','-')}|{ins.get('reach','-')}|{ins.get('saved','-')}|"
                  f"{ins.get('shares','-')}|{cap}")
            if m.get("thumbnail_url"): print(f"   표지: {m['thumbnail_url']}")   # 12/3: 표지가 제대로 바뀌었는지 확인용
        return

    if a.what in ("cards", "cardsreel"):
        j = fetch_json("cards/cards.json")
        if j["date"] != today() and not a.force:
            j = ensure_today_cards(j)
        if j["date"] != today() and not a.force:
            skip(f"[건너뜀] 카드 날짜 {j['date']} 가 오늘({today()})이 아님 → 데이터 실행 먼저")
        cap = with_tags(j["caption"], a.tags)  # 태그는 캡션에 8개(큰 4·작은 4)로 이미 들어 있음 (2026-10-31)
        q = try_json("quiz/quiz.json")
        if a.what == "cardsreel" and q.get("answer_date") == j["date"] and q.get("answer_line"):  # 목: 어제 퀴즈 정답 (영상에도 장면 있음)
            ls = cap.splitlines(); cap = "\n".join(ls[:2] + ["", q["answer_line"]] + ls[2:])
        if not a.force and already_posted(cap, reel=a.what == "cardsreel"): print("[건너뜀] 오늘 이미 올림"); return
        if a.what == "cards": post_carousel(j["images"], cap)
        else: post_reel("cards/reel.mp4", "cards/reel_cover.jpg", cap)
    elif a.what == "term":
        # 그날 데이터 실행이 새로 만든 것(data/termcards) → 없으면 미리 만든 것(content/termcards)
        d = a.date or today()
        # 다른 곳(메타 비즈니스 스위트 등)에 이미 예약해 둔 날은 건너뜀 → 같은 시각 두 번 올라가는 것 방지
        manual = ROOT_DIR / "tools" / "manual_posts.txt"
        if not a.force and manual.exists() and f"term {d}" in manual.read_text(encoding="utf-8"):
            print(f"[건너뜀] {d} 용어 카드는 다른 곳에 예약됨 (tools/manual_posts.txt)"); return
        item = next((i for i in try_json("termcards/termcards.json").get("items", []) if i["date"] == d), None)
        if not item:
            item = next((i for i in try_json("content/termcards/termcards.json", ROOT).get("items", []) if i["date"] == d), None)
            if item: item = {**item, "images": [ROOT + p for p in item["images"]]}
        if not item: skip(f"[건너뜀] {d} 용어 카드 없음")
        cap = with_tags(item["caption"], a.tags)
        if not a.force and already_posted(cap): print("[건너뜀] 오늘 이미 올림"); return
        post_carousel(item["images"], cap)
    elif a.what == "study":
        # 토 12:00 주식 공부(용어) + 그 주 퀴즈 정답: 금요일 데이터 실행 때 토요일 날짜로 만들어 둔 것(data/study) (2026-11-17)
        d = a.date or today()
        j = try_json("study/reel.json")
        if j.get("date") != d and not a.force: skip(f"[건너뜀] {d} 주식 공부 릴스 없음 (만들어 둔 것 {j.get('date')})")
        cap = with_tags(j["caption"], a.tags)
        if not a.force and already_posted(cap, reel=True): print("[건너뜀] 오늘 이미 올림"); return
        post_reel(j["video"], j.get("cover"), cap)
    elif a.what == "termreel":
        # 일요일 용어 릴스: 금요일 데이터 실행 때 그 일요일 날짜로 만들어 둔 것(data/reel_sun)
        d = a.date or today()
        j = try_json("reel_sun/reel.json")
        if j.get("date") != d and not a.force: skip(f"[건너뜀] {d} 용어 릴스 없음 (만들어 둔 것 {j.get('date')})")
        cap = with_tags(j["caption"], a.tags)
        if not a.force and already_posted(cap, reel=True): print("[건너뜀] 오늘 이미 올림"); return
        post_reel(j["video"], j.get("cover"), cap)
    elif a.what == "quiz":
        # 수 12:00 주간 차트 퀴즈: 화요일 데이터 실행 때 수요일 날짜로 만들어 둔 것(data/quiz) (2026-11-05)
        d = a.date or today()
        j = try_json("quiz/quiz.json")
        if j.get("date") != d and not a.force: skip(f"[건너뜀] {d} 퀴즈 없음 (만들어 둔 것 {j.get('date')})")
        cap = with_tags(j["caption"], a.tags)
        if not a.force and already_posted(cap, reel=True): print("[건너뜀] 오늘 이미 올림"); return
        post_reel(j["video"], j.get("cover"), cap)
    elif a.what == "reel":
        # 금요일 앱 광고 릴스: 그날 새로 만든 것(data/reel) → 없으면 미리 만든 것(content/reels)
        d = a.date or today()
        j = try_json("reel/reel.json")
        if j.get("date") != d:
            pre = next((i for i in try_json("content/reels/reels.json", ROOT).get("items", []) if i["date"] == d), None)
            if pre: j = {**pre, "video": ROOT + pre["video"], "cover": ROOT + pre["cover"] if pre.get("cover") else None}
            elif j.get("date") == (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat():
                j = {**j, "date": d}  # 미리 만든 게 없으면 금요일 데이터 실행 때 만든 앱 소개 릴스를 토요일에 (2026-11-01)
        if j.get("date") != d and not (a.force and j.get("video")):
            skip(f"[건너뜀] {d} 릴스 없음 (새로 만든 것 {j.get('date')})")
        cap = with_tags(j["caption"], a.tags)
        if not a.force and already_posted(cap, reel=True): print("[건너뜀] 오늘 이미 올림"); return
        post_reel(j["video"], j.get("cover"), cap)


if __name__ == "__main__":
    main()
