#!/usr/bin/env python3
"""
每日重要新聞語音播報產製腳本
- 輸入：中央通訊社、公視新聞網、BBC 中文公開 RSS
- 輸出：國內 4 則 + 國際 3 則，3～5 分鐘（180～300 秒）台灣繁體中文 MP3 與 JSON 資料
- 原則：
  1. 只採用來源 RSS 公開欄位提及的事實，每則保留原文連結與出處標示
  2. 先在暫存檔完成並驗證（篇數、連結、秒數、檔案大小），全數通過才原子替換正式檔
  3. 重複執行時若今日已存在合格檔案且未帶 --force，則沿用不重複覆蓋
  4. 失敗時停止並留下紀錄，不發布不合格成品
"""

from __future__ import annotations

import argparse
import asyncio
import calendar
import html
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import edge_tts
import feedparser
from mutagen.mp3 import MP3

TAIPEI_TZ = timezone(timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT_DIR / "docs"
DATA_DIR = DOCS_DIR / "data"
AUDIO_DIR = DOCS_DIR / "audio"
LATEST_JSON = DATA_DIR / "latest.json"
RUN_LOG_JSON = DATA_DIR / "run-log.json"
TODAY_MP3 = AUDIO_DIR / "today.mp3"

TARGET_DOMESTIC = 4
TARGET_INTERNATIONAL = 3
MIN_DURATION_SEC = 180.0
MAX_DURATION_SEC = 300.0
SAFE_MIN_SEC = 195.0
SAFE_MAX_SEC = 285.0
MIN_MP3_BYTES = 100_000
VOICE_NAME = "zh-TW-HsiaoChenNeural"

RSS_FEEDS = [
    # 國內主要來源
    {
        "id": "pts_all",
        "source_name": "公視新聞網",
        "category": "domestic",
        "url": "https://news.pts.org.tw/xml/newsfeed.xml",
        "max_quota": 2,
    },
    {
        "id": "cna_politics",
        "source_name": "中央通訊社",
        "category": "domestic",
        "url": "https://feeds.feedburner.com/rsscna/politics",
        "max_quota": 2,
    },
    {
        "id": "cna_lifehealth",
        "source_name": "中央通訊社",
        "category": "domestic",
        "url": "https://feeds.feedburner.com/rsscna/lifehealth",
        "max_quota": 2,
    },
    {
        "id": "cna_finance",
        "source_name": "中央通訊社",
        "category": "domestic",
        "url": "https://feeds.feedburner.com/rsscna/finance",
        "max_quota": 1,
    },
    # 國際主要來源
    {
        "id": "cna_intworld",
        "source_name": "中央通訊社",
        "category": "international",
        "url": "https://feeds.feedburner.com/rsscna/intworld",
        "max_quota": 2,
    },
    {
        "id": "bbc_trad",
        "source_name": "BBC 中文",
        "category": "international",
        "url": "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml",
        "max_quota": 2,
    },
]

# 排除不適合作為晨間重點新聞的條目（樂透、彙整文等）
SKIP_TITLE_PATTERNS = [
    r"今彩539",
    r"威力彩",
    r"大樂透",
    r"雙贏彩",
    r"早安世界》",
    r"開獎號碼",
    r"頭獎槓龜",
    r"【專訪】",
    r"一週大事",
]

# 判斷公視混合 feed 中是否偏向國際新聞的關鍵字（僅供分類輔助）
PTS_INTL_HINT_KEYWORDS = [
    "美國", "白宮", "川普", "拜登", "歐洲", "歐盟", "俄羅斯", "俄烏", "烏克蘭",
    "以色列", "加薩", "中東", "黎巴嫩", "伊朗", "日本首相", "南韓", "韓國總統",
    "北韓", "英國首相", "法國", "德國", "聯合國", "北約", "古巴", "委內瑞拉",
]
PTS_DOMESTIC_HINT_KEYWORDS = [
    "台灣", "臺灣", "台北", "新北", "桃園", "台中", "台南", "高雄", "屏東", "花蓮",
    "台東", "宜蘭", "基隆", "新竹", "彰化", "嘉義", "金門", "澎湖", "立法院",
    "行政院", "總統府", "國防部", "衛福部", "環境部", "交通部", "教育部", "經濟部",
    "金管會", "陸委會", "海巡署", "台鐵", "高鐵", "國道", "健保", "台股", "墾丁",
]

DOMESTIC_INTROS = [
    "首先看到國內第一則焦點，根據{source}報導，",
    "國內第二則消息，來自{source}，",
    "接著看到國內第三則動態，據{source}報導，",
    "國內最後一則重點，來自{source}，",
]

INTERNATIONAL_INTROS = [
    "國際第一則焦點，來自{source}，",
    "第二則國際消息，根據{source}報導，",
    "最後一則國際新聞，來自{source}，",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("daily_news")


@dataclass
class NewsItem:
    id: str
    category: str  # "domestic" | "international"
    category_label: str  # "國內" | "國際"
    source_name: str
    source_url: str
    original_title: str
    headline: str
    brief: str
    spoken: str
    published_at: str
    published_display: str


def clean_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\u3000", " ").replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def strip_cna_dateline(text: str) -> str:
    # 移除中央社開頭發稿訊頭，如（中央社記者呂佳蓉台北27日電）或（中央社貝魯特27日綜合外電報導）
    cleaned = re.sub(r"^[（(]\s*中央社[^）)]{0,40}[）)]\s*", "", text)
    # 移除尾端常見編輯註記（如：1151227）
    cleaned = re.sub(r"\s*\d{6,8}\s*$", "", cleaned)
    return cleaned.strip()


def clean_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url)
    # 清除追蹤參數（例如 BBC 的 at_medium/at_campaign）但保留核心路徑與查詢
    if parsed.query:
        qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        filtered = [(k, v) for k, v in qs if not k.startswith(("at_", "utm_"))]
        new_query = urllib.parse.urlencode(filtered)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, ""))
    return url


def parse_entry_datetime(entry: Any) -> datetime | None:
    struct_t = entry.get("published_parsed") or entry.get("updated_parsed")
    if struct_t:
        ts = calendar.timegm(struct_t)
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(TAIPEI_TZ)
    return None


def bigrams(text: str) -> set[str]:
    norm = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text.lower())
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def is_similar(text_a: str, text_b: str, threshold: float = 0.30) -> bool:
    bg_a = bigrams(text_a)
    bg_b = bigrams(text_b)
    if not bg_a or not bg_b:
        return False
    inter = len(bg_a & bg_b)
    union = len(bg_a | bg_b)
    return (inter / union) >= threshold


def format_headline(raw_title: str) -> str:
    title = clean_html(raw_title)
    # 中央社標題常以空格分隔主副標，轉為較易讀的中文逗號或頓號
    title = re.sub(r"\s{1,}", "，", title)
    title = re.sub(r"，{2,}", "，", title)
    title = title.strip("，。 ")
    return title


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?])", text)
    return [p.strip() for p in parts if p.strip()]


def build_brief_and_spoken(
    source_name: str,
    raw_title: str,
    raw_summary: str,
    intro_template: str,
    max_body_chars: int = 130,
) -> tuple[str, str, str]:
    headline = format_headline(raw_title)
    summary = strip_cna_dateline(clean_html(raw_summary))
    # 確保 summary 結尾有標點
    if summary and summary[-1] not in "。！？!?":
        summary += "。"

    # 依句子上限整理摘要，避免截斷在句子中間
    sentences = split_sentences(summary)
    kept: list[str] = []
    total = 0
    for s in sentences:
        if kept and total + len(s) > max_body_chars:
            break
        kept.append(s)
        total += len(s)
    brief = "".join(kept) if kept else summary
    if len(brief) > max_body_chars + 25:
        # 單句過長時在最近的逗號處優雅收尾
        cut = brief[:max_body_chars]
        last_comma = max(cut.rfind("，"), cut.rfind("；"), cut.rfind("、"))
        if last_comma > 45:
            brief = cut[:last_comma] + "。"
        else:
            brief = cut + "。"

    # 口語播報稿：若標題與摘要第一句高度重疊，避免重複唸兩次；否則用自然過場銜接
    intro = intro_template.format(source=source_name)
    first_sent = kept[0] if kept else brief
    if is_similar(headline, first_sent, threshold=0.38):
        spoken = f"{intro}{brief}"
    else:
        spoken_title = headline.rstrip("。！？")
        spoken = f"{intro}「{spoken_title}」。{brief}"

    # 清理不適合語音朗讀的連續符號
    spoken = re.sub(r"[「」]", "", spoken)
    spoken = re.sub(r"\s+", " ", spoken).strip()
    return headline, brief, spoken


def fetch_feed_with_retry(url: str, max_retries: int = 3) -> feedparser.FeedParserDict:
    delays = [3, 8]
    last_err: Exception | None = None
    headers = {
        "User-Agent": "DailyNewsBriefingBot/1.0 (+https://github.com/lpjhylcedutw-bot/daily-news-briefing)"
    }
    for attempt in range(1, max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw_bytes = resp.read()
            parsed = feedparser.parse(raw_bytes)
            if parsed.entries:
                return parsed
            raise RuntimeError(f"RSS 來源沒有回傳任何條目：{url}")
        except Exception as exc:
            last_err = exc
            logger.warning("抓取 RSS 失敗（第 %d/%d 次）%s：%s", attempt, max_retries, url, exc)
            if attempt < max_retries:
                time.sleep(delays[attempt - 1])
    raise RuntimeError(f"RSS 來源連續失敗：{url} ({last_err})")


def is_cna_international_url(url: str) -> bool:
    return "/news/aopl/" in url


def classify_pts_is_domestic(title: str, summary: str) -> bool:
    combined = f"{title} {summary}"
    if any(k in combined for k in PTS_DOMESTIC_HINT_KEYWORDS):
        return True
    if any(k in combined for k in PTS_INTL_HINT_KEYWORDS):
        return False
    return True


def collect_candidates(now_tw: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    domestic_pool: list[dict[str, Any]] = []
    intl_pool: list[dict[str, Any]] = []
    source_status: list[dict[str, str]] = []
    cutoff = now_tw - timedelta(hours=48)

    for feed_cfg in RSS_FEEDS:
        try:
            parsed = fetch_feed_with_retry(feed_cfg["url"])
            count_added = 0
            for idx, entry in enumerate(parsed.entries):
                raw_title = clean_html(entry.get("title", ""))
                raw_summary = strip_cna_dateline(clean_html(entry.get("summary", "") or entry.get("description", "")))
                link = clean_url(entry.get("link", ""))

                if not raw_title or not link or len(raw_summary) < 25:
                    continue
                if any(re.search(pat, raw_title) for pat in SKIP_TITLE_PATTERNS):
                    continue

                pub_dt = parse_entry_datetime(entry)
                if pub_dt and pub_dt < cutoff:
                    continue

                # 精細分類校準
                target_cat = feed_cfg["category"]
                if feed_cfg["source_name"] == "中央通訊社":
                    if target_cat == "domestic" and is_cna_international_url(link):
                        continue
                elif feed_cfg["id"] == "pts_all":
                    if not classify_pts_is_domestic(raw_title, raw_summary):
                        continue

                candidate = {
                    "feed_id": feed_cfg["id"],
                    "source_name": feed_cfg["source_name"],
                    "category": target_cat,
                    "raw_title": raw_title,
                    "raw_summary": raw_summary,
                    "link": link,
                    "published_dt": pub_dt or now_tw,
                    "rank_in_feed": idx,
                }
                if target_cat == "domestic":
                    domestic_pool.append(candidate)
                else:
                    intl_pool.append(candidate)
                count_added += 1

            source_status.append({
                "id": feed_cfg["id"],
                "name": feed_cfg["source_name"],
                "url": feed_cfg["url"],
                "status": "ok",
                "entries": str(count_added),
            })
            logger.info("來源 %s (%s) 可用候選：%d 則", feed_cfg["id"], feed_cfg["source_name"], count_added)
        except Exception as exc:
            logger.error("來源 %s 抓取失敗：%s", feed_cfg["id"], exc)
            source_status.append({
                "id": feed_cfg["id"],
                "name": feed_cfg["source_name"],
                "url": feed_cfg["url"],
                "status": "error",
                "error": str(exc),
            })

    return domestic_pool, intl_pool, source_status


def select_balanced_items(
    pool: list[dict[str, Any]],
    target_count: int,
    preferred_source_quotas: list[tuple[str, int]],
    already_selected: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    先依各來源配額輪流挑選最新、不重複的新聞；若有不足再從全池補足。
    """
    # 依發布時間新到舊排序（時間接近時保留原本 feed 順序）
    sorted_pool = sorted(
        pool,
        key=lambda x: (x["published_dt"].timestamp(), -x["rank_in_feed"]),
        reverse=True,
    )

    selected: list[dict[str, Any]] = []
    seen_links = {item["link"] for item in already_selected}
    seen_texts = [f"{item['raw_title']} {item['raw_summary']}" for item in already_selected]

    def can_add(cand: dict[str, Any]) -> bool:
        if cand["link"] in seen_links:
            return False
        cand_text = f"{cand['raw_title']} {cand['raw_summary']}"
        if any(is_similar(cand["raw_title"], t, threshold=0.34) for t in seen_texts):
            return False
        if any(is_similar(cand_text, t, threshold=0.30) for t in seen_texts):
            return False
        return True

    def add_item(cand: dict[str, Any]) -> None:
        selected.append(cand)
        seen_links.add(cand["link"])
        seen_texts.append(f"{cand['raw_title']} {cand['raw_summary']}")

    # 第一輪：照配額優先均衡挑選各媒體（盡量分散不同分類與來源）
    used_per_feed: dict[str, int] = {}
    for source_name, quota in preferred_source_quotas:
        picked_for_source = 0
        # 優先不同 feed_id 各取 1 則，避免全都是同一個分類
        for pass_round in (1, 2):
            for cand in sorted_pool:
                if len(selected) >= target_count or picked_for_source >= quota:
                    break
                if cand["source_name"] != source_name:
                    continue
                if pass_round == 1 and used_per_feed.get(cand["feed_id"], 0) >= 1:
                    continue
                if can_add(cand):
                    add_item(cand)
                    used_per_feed[cand["feed_id"]] = used_per_feed.get(cand["feed_id"], 0) + 1
                    picked_for_source += 1

    # 第二輪：若還未滿額，從剩餘候選補足
    for cand in sorted_pool:
        if len(selected) >= target_count:
            break
        if can_add(cand):
            add_item(cand)

    return selected


def build_script_and_items(
    domestic_raw: list[dict[str, Any]],
    intl_raw: list[dict[str, Any]],
    today_tw: datetime,
    max_body_chars: int = 135,
    verbose_transitions: bool = False,
) -> tuple[list[NewsItem], str]:
    items: list[NewsItem] = []

    for idx, cand in enumerate(domestic_raw):
        headline, brief, spoken = build_brief_and_spoken(
            source_name=cand["source_name"],
            raw_title=cand["raw_title"],
            raw_summary=cand["raw_summary"],
            intro_template=DOMESTIC_INTROS[idx],
            max_body_chars=max_body_chars,
        )
        pub_dt: datetime = cand["published_dt"]
        items.append(
            NewsItem(
                id=f"domestic-{idx + 1}",
                category="domestic",
                category_label="國內",
                source_name=cand["source_name"],
                source_url=cand["link"],
                original_title=cand["raw_title"],
                headline=headline,
                brief=brief,
                spoken=spoken,
                published_at=pub_dt.isoformat(),
                published_display=pub_dt.strftime("%Y/%m/%d %H:%M"),
            )
        )

    for idx, cand in enumerate(intl_raw):
        headline, brief, spoken = build_brief_and_spoken(
            source_name=cand["source_name"],
            raw_title=cand["raw_title"],
            raw_summary=cand["raw_summary"],
            intro_template=INTERNATIONAL_INTROS[idx],
            max_body_chars=max_body_chars,
        )
        pub_dt: datetime = cand["published_dt"]
        items.append(
            NewsItem(
                id=f"international-{idx + 1}",
                category="international",
                category_label="國際",
                source_name=cand["source_name"],
                source_url=cand["link"],
                original_title=cand["raw_title"],
                headline=headline,
                brief=brief,
                spoken=spoken,
                published_at=pub_dt.isoformat(),
                published_display=pub_dt.strftime("%Y/%m/%d %H:%M"),
            )
        )

    weekday_zh = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"][today_tw.weekday()]
    date_spoken = f"{today_tw.year}年{today_tw.month}月{today_tw.day}日，{weekday_zh}"

    if verbose_transitions:
        opening = (
            f"早安，歡迎收聽今日重點新聞。今天是{date_spoken}。"
            "接下來大約四分鐘的時間，為您整理今天四則台灣國內重點，以及三則國際重要焦點，"
            "讓您快速掌握今天值得留意的國內外大事。我們馬上先從國內新聞看起。"
        )
        mid_transition = (
            "以上就是今天四則國內重點新聞。接下來，我們把焦點轉向國際舞台，"
            "一起來關心今天三則重要的國際動態。"
        )
        closing = (
            f"以上就是{today_tw.month}月{today_tw.day}日的每日重點新聞播報，"
            "內容整理自中央通訊社、公視新聞網與BBC中文的公開新聞資訊。"
            "如果您想深入了解任一則報導的完整細節，可以直接點選網頁下方的原文來源連結。"
            "感謝您的收聽，祝您今天一切順心，我們明天早上見。"
        )
    else:
        opening = (
            f"早安，歡迎收聽今日重點新聞。今天是{date_spoken}，"
            "接下來為您整理四則國內焦點與三則國際新聞。先從國內消息開始。"
        )
        mid_transition = "以上是今天的國內重點，接著為您送上三則國際焦點。"
        closing = (
            f"以上就是今天{today_tw.month}月{today_tw.day}日的重點新聞，"
            "所有報導的原文連結都附在網頁下方可供查閱。感謝收聽，祝您有個順利的一天。"
        )

    domestic_blocks = [it.spoken for it in items if it.category == "domestic"]
    intl_blocks = [it.spoken for it in items if it.category == "international"]

    full_script = "\n\n".join([opening, *domestic_blocks, mid_transition, *intl_blocks, closing])
    return items, full_script


async def synthesize_mp3_with_retry(text: str, out_path: Path, rate: str, max_retries: int = 3) -> float:
    delays = [3, 8]
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            comm = edge_tts.Communicate(text=text, voice=VOICE_NAME, rate=rate)
            await comm.save(str(out_path))
            size = out_path.stat().st_size
            if size < MIN_MP3_BYTES:
                raise RuntimeError(f"生成的 MP3 檔案過小（{size} bytes）")
            audio = MP3(str(out_path))
            duration = float(audio.info.length)
            return duration
        except Exception as exc:
            last_err = exc
            logger.warning("Edge TTS 合成失敗（第 %d/%d 次，rate=%s）：%s", attempt, max_retries, rate, exc)
            if attempt < max_retries:
                await asyncio.sleep(delays[attempt - 1])
    raise RuntimeError(f"Edge TTS 連續失敗：{last_err}")


def synthesize_within_duration_bounds(
    domestic_raw: list[dict[str, Any]],
    intl_raw: list[dict[str, Any]],
    today_tw: datetime,
    tmp_mp3: Path,
) -> tuple[list[NewsItem], str, float, str]:
    """
    透過實際量測 MP3 秒數，自動調整字數與語速，確保最終音檔嚴格落在 180～300 秒（3～5 分鐘）。
    """
    # 嘗試策略依序：(max_body_chars, verbose_transitions, initial_rate)
    body_chars = 140
    verbose = True
    rate_pct = 0

    for attempt in range(1, 6):
        rate_str = f"{rate_pct:+d}%"
        items, script = build_script_and_items(
            domestic_raw=domestic_raw,
            intl_raw=intl_raw,
            today_tw=today_tw,
            max_body_chars=body_chars,
            verbose_transitions=verbose,
        )
        logger.info(
            "第 %d 次合成嘗試：script=%d 字，max_body_chars=%d，verbose=%s，rate=%s",
            attempt,
            len(script),
            body_chars,
            verbose,
            rate_str,
        )
        duration = asyncio.run(synthesize_mp3_with_retry(script, tmp_mp3, rate=rate_str))
        logger.info("實測音檔長度：%.2f 秒（%.2f 分鐘）", duration, duration / 60.0)

        if SAFE_MIN_SEC <= duration <= SAFE_MAX_SEC:
            return items, script, duration, rate_str
        if MIN_DURATION_SEC <= duration <= MAX_DURATION_SEC and attempt >= 3:
            return items, script, duration, rate_str

        if duration < SAFE_MIN_SEC:
            # 偏短：先展開文字上限與過場，再微降語速（最慢 -12%）
            body_chars = min(220, body_chars + 45)
            verbose = True
            deficit_ratio = (225.0 - duration) / 225.0
            rate_pct = max(-12, rate_pct - max(4, int(deficit_ratio * 25)))
        else:
            # 偏長：縮短每則上限並微調語速（最快 +12%）
            body_chars = max(85, body_chars - 25)
            verbose = False
            excess_ratio = (duration - 250.0) / 250.0
            rate_pct = min(12, rate_pct + max(4, int(excess_ratio * 25)))

    # 最後檢查是否落在容許區間 180～300 秒
    if MIN_DURATION_SEC <= duration <= MAX_DURATION_SEC:
        return items, script, duration, rate_str
    raise RuntimeError(
        f"音檔長度調整後仍超出 3～5 分鐘規範：{duration:.2f} 秒（要求 {MIN_DURATION_SEC:.0f}～{MAX_DURATION_SEC:.0f} 秒）"
    )


def existing_today_is_valid(today_str: str) -> bool:
    if not LATEST_JSON.exists() or not TODAY_MP3.exists():
        return False
    try:
        data = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
        if data.get("date") != today_str or data.get("status") != "ok":
            return False
        items = data.get("items", [])
        dom = [i for i in items if i.get("category") == "domestic"]
        intl = [i for i in items if i.get("category") == "international"]
        if len(dom) != TARGET_DOMESTIC or len(intl) != TARGET_INTERNATIONAL:
            return False
        if TODAY_MP3.stat().st_size < MIN_MP3_BYTES:
            return False
        audio = MP3(str(TODAY_MP3))
        if not (MIN_DURATION_SEC <= audio.info.length <= MAX_DURATION_SEC):
            return False
        return True
    except Exception:
        return False


def append_run_log(entry: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logs: list[dict[str, Any]] = []
    if RUN_LOG_JSON.exists():
        try:
            logs = json.loads(RUN_LOG_JSON.read_text(encoding="utf-8"))
            if not isinstance(logs, list):
                logs = []
        except Exception:
            logs = []
    logs.insert(0, entry)
    logs = logs[:14]
    tmp_log = DATA_DIR / ".run-log.json.tmp"
    tmp_log.write_text(json.dumps(logs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_log, RUN_LOG_JSON)


def format_duration_mmss(seconds: float) -> str:
    total = int(round(seconds))
    mins, secs = divmod(total, 60)
    return f"{mins}:{secs:02d}"


def main() -> int:
    parser = argparse.ArgumentParser(description="產製每日 3～5 分鐘重點新聞 MP3 與網頁資料")
    parser.add_argument("--force", action="store_true", help="即使今日已有合格成品，仍強制重新產製")
    parser.add_argument("--date", type=str, default=None, help="測試用指定日期 YYYY-MM-DD（預設為台灣今天）")
    args = parser.parse_args()

    now_tw = datetime.now(TAIPEI_TZ)
    if args.date:
        today_tw = datetime.strptime(args.date, "%Y-%m-%d").replace(
            hour=now_tw.hour, minute=now_tw.minute, second=now_tw.second, tzinfo=TAIPEI_TZ
        )
    else:
        today_tw = now_tw
    today_str = today_tw.strftime("%Y-%m-%d")

    logger.info("=== 開始每日重點新聞產製（台灣日期：%s）===", today_str)

    # 沿用前先檢查：避免重複執行覆蓋今日已驗證成功的成品
    if not args.force and existing_today_is_valid(today_str):
        logger.info("今日（%s）已存在完整驗證合格的新聞資料與 MP3，略過重複產製。", today_str)
        return 0

    try:
        domestic_pool, intl_pool, source_status = collect_candidates(today_tw)

        domestic_selected = select_balanced_items(
            pool=domestic_pool,
            target_count=TARGET_DOMESTIC,
            preferred_source_quotas=[("公視新聞網", 2), ("中央通訊社", 2)],
            already_selected=[],
        )
        intl_selected = select_balanced_items(
            pool=intl_pool,
            target_count=TARGET_INTERNATIONAL,
            preferred_source_quotas=[("中央通訊社", 2), ("BBC 中文", 1)],
            already_selected=domestic_selected,
        )

        if len(domestic_selected) < TARGET_DOMESTIC:
            raise RuntimeError(
                f"國內新聞數量不足：僅取得 {len(domestic_selected)} 則（需要 {TARGET_DOMESTIC} 則）"
            )
        if len(intl_selected) < TARGET_INTERNATIONAL:
            raise RuntimeError(
                f"國際新聞數量不足：僅取得 {len(intl_selected)} 則（需要 {TARGET_INTERNATIONAL} 則）"
            )

        with tempfile.TemporaryDirectory(prefix="briefing_") as tmpdir:
            tmp_dir = Path(tmpdir)
            tmp_mp3 = tmp_dir / "today.mp3"
            tmp_json = tmp_dir / "latest.json"

            items, script, duration_sec, used_rate = synthesize_within_duration_bounds(
                domestic_raw=domestic_selected,
                intl_raw=intl_selected,
                today_tw=today_tw,
                tmp_mp3=tmp_mp3,
            )

            # 嚴格最終檢查（先完成再取代）
            mp3_size = tmp_mp3.stat().st_size
            if mp3_size < MIN_MP3_BYTES:
                raise RuntimeError(f"MP3 檔案大小異常：{mp3_size} bytes")
            if not (MIN_DURATION_SEC <= duration_sec <= MAX_DURATION_SEC):
                raise RuntimeError(f"MP3 長度不符規範：{duration_sec:.2f} 秒")
            if any(not it.source_url.startswith("http") for it in items):
                raise RuntimeError("發現缺少合法原文來源連結的條目")

            generated_ts = int(now_tw.timestamp())
            weekday_zh = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"][today_tw.weekday()]

            payload = {
                "status": "ok",
                "date": today_str,
                "date_display": f"{today_tw.year} 年 {today_tw.month} 月 {today_tw.day} 日（{weekday_zh}）",
                "timezone": "Asia/Taipei",
                "generated_at": now_tw.isoformat(),
                "generated_display": now_tw.strftime("%Y/%m/%d %H:%M"),
                "counts": {
                    "total": len(items),
                    "domestic": TARGET_DOMESTIC,
                    "international": TARGET_INTERNATIONAL,
                },
                "audio": {
                    "path": "audio/today.mp3",
                    "version": f"{today_str}-{generated_ts}",
                    "duration_sec": round(duration_sec, 2),
                    "duration_display": format_duration_mmss(duration_sec),
                    "size_bytes": mp3_size,
                    "voice": VOICE_NAME,
                    "rate": used_rate,
                },
                "sources": [
                    {"name": "中央通訊社", "url": "https://www.cna.com.tw/"},
                    {"name": "公視新聞網", "url": "https://news.pts.org.tw/"},
                    {"name": "BBC 中文", "url": "https://www.bbc.com/zhongwen/trad"},
                ],
                "source_check": source_status,
                "script_chars": len(script),
                "items": [asdict(it) for it in items],
            }

            tmp_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            # 驗證通過，原子取代正式檔
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            AUDIO_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tmp_mp3, AUDIO_DIR / ".today.mp3.tmp")
            shutil.copy2(tmp_json, DATA_DIR / ".latest.json.tmp")
            os.replace(AUDIO_DIR / ".today.mp3.tmp", TODAY_MP3)
            os.replace(DATA_DIR / ".latest.json.tmp", LATEST_JSON)

        append_run_log({
            "date": today_str,
            "ran_at": now_tw.isoformat(),
            "status": "ok",
            "duration_sec": round(duration_sec, 2),
            "size_bytes": mp3_size,
            "items": len(items),
            "voice_rate": used_rate,
        })
        logger.info(
            "產製成功！日期=%s，篇數=%d（國內%d/國際%d），音檔=%s（%.1f KB）",
            today_str,
            len(items),
            TARGET_DOMESTIC,
            TARGET_INTERNATIONAL,
            format_duration_mmss(duration_sec),
            mp3_size / 1024.0,
        )
        return 0

    except Exception as exc:
        logger.error("產製失敗（不覆蓋既有成品）：%s", exc)
        append_run_log({
            "date": today_str,
            "ran_at": now_tw.isoformat(),
            "status": "failed",
            "error": str(exc),
        })
        return 1


if __name__ == "__main__":
    sys.exit(main())
