# -*- coding: utf-8 -*-
"""TV 대시보드 라디오 방송 목록(순수 데이터) — tv_dash.py(중계·곡 정보), tv_cast.py(선택), 텔레그램 버튼이 같이 쓴다.

11-29 Pi에서 시험:
- 클래식: 곡 정보(ICY StreamTitle)를 주는 곳은 WQXR·Venice Classic·Radio Classique. KBS 클래식 FM은 곡 정보가 없어
  편성표의 프로그램 이름만. Radio Swiss Classic·Klassik Radio는 ICY에 방송 이름만 실려 뺐다. BBC Radio 3는 국내 접속 불가.
- 뉴스·시사: KBS 1라디오(API, 192kbps)·MBC 표준FM(API, 64kbps)·YTN·CBS 표준FM(고정 주소) 재생 확인.
  경제: Bloomberg = WBBR 1130 streamtheworld 직접 노드(주소 찾는 API playerservices는 이 회선에서 접속 불가 →
        노드 주소를 적고 예비 주소 alt로 다른 노드·Bloomberg 960(iHeart, 주말·밤엔 다른 프로그램)),
        CNBC International(TuneIn MP3 128kbps).
  미국: WNYC-FM(NPR, MP3 96kbps, ICY에 프로그램 이름) 추가. NPR 프로그램 스트림은 제목 없음, 1010 WINS는 접속 불가.
  SBS 러브FM은 주소는 받지만 ffprobe 재생 실패(추가 조건 추정) → 뺌.
종류(kind): kbs = KBS API로 서명 주소(code=채널), mbc = MBC API(ch), hls = 고정 HLS 주소, icy = Icecast MP3(곡 정보).
"""

STATIONS = {   # 넣은 순서 = 번호(1부터)
    "kbs":       {"name": "KBS 클래식 FM", "group": "클래식", "kind": "kbs", "code": 24, "fmt": "aac", "btn": "KBS클래식",
                  "note": "KBS 공영, 우리말 진행 · 프로그램 이름 · 약 85MB/시간"},
    "wqxr":      {"name": "WQXR 뉴욕", "group": "클래식", "kind": "icy", "fmt": "mp3", "btn": "WQXR",
                  "url": "https://stream.wqxr.org/wqxr",
                  "note": "뉴욕 공영 클래식(청취자 후원), 영어 진행 · 곡 제목 · 약 58MB/시간"},
    "venice":    {"name": "Venice Classic", "group": "클래식", "kind": "icy", "fmt": "mp3", "btn": "Venice",
                  "url": "https://uk2.streamingpulse.com/ssl/vcr1",
                  "note": "이탈리아 클래식 전문, 진행 거의 없음 · 곡 제목·연주자 · 약 58MB/시간"},
    "classique": {"name": "Radio Classique", "group": "클래식", "kind": "icy", "fmt": "mp3", "btn": "Classique",
                  "url": "https://radioclassique.ice.infomaniak.ch/radioclassique-high.mp3",
                  "note": "프랑스 민영(광고·뉴스 있음), 프랑스어 · 곡 제목 · 약 58MB/시간"},
    "kbs1":      {"name": "KBS 1라디오", "group": "뉴스", "kind": "kbs", "code": 21, "fmt": "aac", "btn": "KBS1라디오",
                  "note": "KBS 공영 뉴스·시사 · 프로그램 이름 · 약 90MB/시간"},
    "mbc":       {"name": "MBC 표준FM", "group": "뉴스", "kind": "mbc", "ch": "sfm", "fmt": "aac", "btn": "MBC표준",
                  "note": "MBC 시사·교양 · 약 30MB/시간"},
    "ytn":       {"name": "YTN 라디오", "group": "뉴스", "kind": "hls", "fmt": "aac", "btn": "YTN",
                  "url": "https://radiolive.ytn.co.kr/radio/_definst_/20211118_fmlive/playlist.m3u8",
                  "note": "뉴스 전문 · 약 58MB/시간"},
    "cbs":       {"name": "CBS 표준FM", "group": "뉴스", "kind": "hls", "fmt": "aac", "btn": "CBS표준",
                  "url": "https://m-aac.cbs.co.kr/mweb_cbs981/_definst_/cbs981.stream/playlist.m3u8",
                  "note": "시사·교양 · 약 45MB/시간"},
    "wnyc":      {"name": "WNYC 뉴욕 (NPR)", "group": "뉴스", "kind": "icy", "fmt": "mp3", "btn": "WNYC",
                  "url": "https://fm939.wnyc.org/wnycfm",
                  "note": "미국 공영 NPR 뉴스·시사(Morning Edition 등), 영어 · 프로그램 이름 · 약 43MB/시간"},
    "bloomberg": {"name": "Bloomberg Radio", "group": "경제", "kind": "icy", "fmt": "aac", "btn": "Bloomberg",
                  "url": "http://29318.live.streamtheworld.com:3690/WBBRAMAAC_SC",
                  "alt": ["http://18003.live.streamtheworld.com:3690/WBBRNYAAC_SC",
                          "https://stream.revma.ihrhls.com/zc301"],
                  "note": "WBBR 1130 뉴욕, 미국 경제·증권 시황(장중 실시간), 영어 · 약 15MB/시간(HE-AAC 32kbps)"},
    "cnbc":      {"name": "CNBC International", "group": "경제", "kind": "icy", "fmt": "mp3", "btn": "CNBC",
                  "url": "https://tunein.cdnstream1.com/6288_128.mp3",
                  "note": "CNBC 경제 뉴스·시장(TV 오디오), 영어 · 약 58MB/시간"},
    # 11-29 추가: 일본 국내 NHK 라디오 1(simul*.nhk)은 해외 403 → 해외용 NHK WORLD 라디오 일본(라디오 1 뉴스 동시 방송 포함)
    "nhk":       {"name": "NHK WORLD 라디오 일본", "group": "아시아", "kind": "hls", "fmt": "aac", "btn": "NHK",
                  "url": "https://masterpl.hls.nhkworld.jp/hls/r1/live/master.m3u8",
                  "note": "일본 NHK 해외 일본어 방송(라디오 1 뉴스 동시 방송), 일본어 · 약 21MB/시간"},
    "cnr":       {"name": "中国之声 (CNR)", "group": "아시아", "kind": "hls", "fmt": "aac", "btn": "中国之声",
                  "url": "http://ngcdn001.cnr.cn/live/zgzs/index.m3u8",
                  "note": "중국 중앙인민방송 뉴스 채널, 중국어(보통화) · 약 21MB/시간"},
}
DEFAULT = "kbs"
# 번호 순서 = 성격별 묶음(사용자 11-29): 클래식 1~4 · 한국 뉴스 5~8 · 해외 뉴스 9~11 · 경제 12~13
ORDER = ["kbs", "wqxr", "venice", "classique",
         "kbs1", "mbc", "ytn", "cbs",
         "wnyc", "nhk", "cnr",
         "bloomberg", "cnbc"]
for _k in ("wnyc", "nhk", "cnr"):
    STATIONS[_k]["group"] = "해외 뉴스"
for _k in ("kbs1", "mbc", "ytn", "cbs"):
    STATIONS[_k]["group"] = "한국 뉴스"
STATIONS = {k: STATIONS[k] for k in ORDER}
ICON = {"클래식": "🎻", "한국 뉴스": "📻", "해외 뉴스": "🌏", "경제": "📈"}

ALIASES = {
    "kbs": "kbs", "케이비에스": "kbs", "클래식fm": "kbs", "1fm": "kbs", "kbs클래식": "kbs",
    "wqxr": "wqxr", "뉴욕": "wqxr", "뉴욕클래식": "wqxr",
    "venice": "venice", "베니스": "venice", "베네치아": "venice", "이탈리아": "venice",
    "classique": "classique", "프랑스": "classique", "클라시크": "classique",
    "kbs1": "kbs1", "kbs1라디오": "kbs1", "1라디오": "kbs1", "케이비에스1": "kbs1",
    "mbc": "mbc", "엠비씨": "mbc", "mbc표준": "mbc", "표준fm": "mbc",
    "ytn": "ytn", "와이티엔": "ytn",
    "cbs": "cbs", "씨비에스": "cbs", "cbs표준": "cbs",
    "wnyc": "wnyc", "npr": "wnyc", "미국뉴스": "wnyc", "엔피알": "wnyc", "미국": "wnyc",
    "bloomberg": "bloomberg", "블룸버그": "bloomberg", "증권": "bloomberg", "시황": "bloomberg",
    "cnbc": "cnbc", "씨엔비씨": "cnbc", "경제": "cnbc",
    "nhk": "nhk", "엔에이치케이": "nhk", "일본": "nhk", "일본어": "nhk", "일본뉴스": "nhk",
    "cnr": "cnr", "중국": "cnr", "중국어": "cnr", "중국뉴스": "cnr", "중국지성": "cnr", "中国之声": "cnr",
}


def resolve(word):
    """방송 번호·이름·별칭 → id 또는 None (순수). '3', '3 Venice'(버튼 글자)도 받는다."""
    w = (word or "").strip().lower()
    first = w.split(" ", 1)[0] if w else ""
    if first.isdigit() and 1 <= int(first) <= len(ORDER):
        return ORDER[int(first) - 1]
    return ALIASES.get(w.replace(" ", "")) or ALIASES.get(first)


def step(cur, d):
    """다음(d=1)/이전(d=-1) 방송 id (순수)."""
    i = ORDER.index(cur) if cur in ORDER else -1
    return ORDER[(i + d) % len(ORDER)]


def label(sid):
    return "%d %s" % (ORDER.index(sid) + 1, STATIONS[sid]["btn"])


def list_text(cur=None):
    out, grp = [], None
    for k in ORDER:
        s = STATIONS[k]
        if s["group"] != grp:
            grp = s["group"]; out.append("%s %s" % (ICON.get(grp, ""), grp))
        out.append("%s %d. %s — %s" % ("▶" if k == cur else " ", ORDER.index(k) + 1, s["name"], s["note"]))
    return "\n".join(out)


def keyboard():
    """텔레그램 버튼판(ReplyKeyboardMarkup): 누르면 '라디오 3 Venice' 같은 글자가 보내진다."""
    rows, row = [], []
    for k in ORDER:
        row.append({"text": "라디오 " + label(k)})
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([{"text": "🔉 V−"}, {"text": "🔊 V+"}])        # 지금 방송 음량 보정 ∓1 dB(방송마다 저장, 사용자 11-29)
    rows.append([{"text": "라디오 다음"}, {"text": "라디오 끔"}, {"text": "⌨ 버튼 닫기"}])
    return {"keyboard": rows, "resize_keyboard": True}


def parse_flag(text):
    """tv_radio_on 내용 → 방송 id (첫 줄이 방송 id, 아니면 기본값 — 예전 형식은 시각만 적혀 있었음)."""
    first = (text or "").strip().split("\n", 1)[0].strip()
    return first if first in STATIONS else DEFAULT


def icy_title(meta):
    """ICY 메타데이터 문자열 → 곡 제목 또는 None (순수). 방송 이름만 실린 경우는 None."""
    if not meta:
        return None
    i = meta.find("StreamTitle='")
    if i < 0:
        return None
    rest = meta[i + 13:]
    j = rest.find("';")
    t = (rest[:j] if j >= 0 else rest.rstrip("'")).strip()
    k = t.rfind(" {")                       # Venice: 끝의 '{+info: ...}' 안내 떼기
    if k > 0 and t.endswith("}"):
        t = t[:k].strip()
    t = t.rstrip("-").strip()               # WNYC: 프로그램 이름 끝에 붙는 하이픈 떼기
    return t or None
