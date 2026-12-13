"""
即時網路優惠情報抓取模組 (Live Web Deals Scraper)
透過台灣公開 RSS 來源即時抓取最新「速食、飲料、便利商店、火鍋餐廳、甜點冰品、超市咖啡」優惠情報，
嚴格依新聞發布時間（由新到舊）排序，並自動分類與萃取優惠代碼寫入 LiveDealNews 資料表。
"""
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from extensions import db
from models import LiveDealNews
from utils import TAIPEI_TZ, tw_now

COMBINED_QUERY = (
    '(肯德基 OR 漢堡王 OR 麥當勞 OR 摩斯 OR 必勝客 OR 7-11 OR 全家 OR '
    '星巴克 OR 迷客夏 OR 可不可 OR 王品 OR 爭鮮 OR 全聯 OR 酷聖石) '
    '(優惠代碼 OR 買一送一 OR 優惠券 OR 特價) when:14d'
)

CATEGORY_RULES = [
    ('便利商店', ('7-11', '7-eleven', '全家', '超商', '萊爾富', 'ok超商', '酷聖霜', '雪淋霜', 'fami!ce')),
    ('火鍋餐廳', ('王品', '火鍋', '燒肉', '築間', '爭鮮', '壽司', '牛排', '餐廳', '青花驕', '聚日式', '拿坡里')),
    ('甜點冰品', ('donut', '酷聖石', 'cold stone', '甜甜圈', '蛋糕', '甜點', '冰淇淋', '冰品', 'we sweet')),
    ('超市咖啡', ('全聯', '家樂福', '路易莎', 'cama', '濾掛', '咖啡豆', '量販', '超市')),
    ('飲料', ('飲料', '手搖', '星巴克', '迷客夏', '麻古', 'coco', '50嵐', '可不可', '清心', '珍奶', '拿鐵', '咖啡', '紅茶', '綠茶')),
]

CODE_PATTERN = re.compile(r'\b(P\d{4}|122\d{3}|[1-5]\d{4})\b')


def _classify_category(title: str) -> str:
    lower_title = title.lower()
    for category_name, keywords in CATEGORY_RULES:
        if any(kw in lower_title for kw in keywords):
            return category_name
    return '速食'


def _parse_pub_date(pub_raw: str):
    """將 RSS pubDate 解析為 (台北時間 naive datetime, 顯示字串)。"""
    if not pub_raw:
        return None, ''
    try:
        dt = parsedate_to_datetime(pub_raw)
        if dt.tzinfo is not None:
            dt = dt.astimezone(TAIPEI_TZ).replace(tzinfo=None)
        return dt, dt.strftime('%Y/%m/%d %H:%M')
    except Exception:
        return None, pub_raw[:16]


def fetch_and_sync_live_deals(limit_per_query: int = 18, timeout: int = 6) -> dict:
    """
    從網路抓取最新台灣各類生活消費優惠快訊，依發布時間由新到舊排序後更新資料庫。
    """
    fetched_items = []
    seen_titles = set()
    errors = []

    encoded_q = urllib.parse.quote(COMBINED_QUERY)
    rss_url = f'https://news.google.com/rss/search?q={encoded_q}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant'
    req = urllib.request.Request(
        rss_url,
        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
        items = root.findall('./channel/item')
        for item in items:
            raw_title = (item.findtext('title') or '').strip()
            link = (item.findtext('link') or '').strip()
            pub_raw = (item.findtext('pubDate') or '').strip()
            source_el = item.find('source')
            source_name = source_el.text.strip() if (source_el is not None and source_el.text) else ''

            clean_title = raw_title
            if ' - ' in raw_title:
                parts = raw_title.rsplit(' - ', 1)
                clean_title = parts[0].strip()
                if not source_name:
                    source_name = parts[1].strip()

            if not clean_title or not link or clean_title in seen_titles:
                continue
            seen_titles.add(clean_title)

            pub_dt, pub_str = _parse_pub_date(pub_raw)
            codes = CODE_PATTERN.findall(clean_title)
            fetched_items.append({
                'title': clean_title[:250],
                'source_name': (source_name or '網路情報')[:100],
                'category_tag': _classify_category(clean_title),
                'link': link[:600],
                'published_at': pub_dt,
                'published_str': pub_str,
                'extracted_codes': ', '.join(dict.fromkeys(codes))[:120],
            })
    except Exception as exc:
        errors.append(str(exc))

    # 嚴格依發布時間由新到舊排序後取前 N 筆
    now = tw_now()
    fetched_items.sort(key=lambda x: x['published_at'] or now, reverse=True)
    fetched_items = fetched_items[:limit_per_query]

    inserted = 0
    updated = 0

    if fetched_items:
        for data in fetched_items:
            existing = LiveDealNews.query.filter_by(link=data['link']).first()
            if existing:
                existing.title = data['title']
                existing.source_name = data['source_name']
                existing.category_tag = data['category_tag']
                existing.published_at = data['published_at']
                existing.published_str = data['published_str']
                existing.extracted_codes = data['extracted_codes']
                existing.fetched_at = now
                updated += 1
            else:
                dup_title = LiveDealNews.query.filter_by(title=data['title']).first()
                if dup_title:
                    dup_title.published_at = data['published_at'] or dup_title.published_at
                    dup_title.published_str = data['published_str'] or dup_title.published_str
                    dup_title.fetched_at = now
                    continue
                news = LiveDealNews(
                    title=data['title'],
                    source_name=data['source_name'],
                    category_tag=data['category_tag'],
                    link=data['link'],
                    published_at=data['published_at'],
                    published_str=data['published_str'],
                    extracted_codes=data['extracted_codes'],
                    fetched_at=now
                )
                db.session.add(news)
                inserted += 1

        all_rows = LiveDealNews.query.order_by(
            LiveDealNews.published_at.desc().nullslast(),
            LiveDealNews.fetched_at.desc(),
            LiveDealNews.id.desc()
        ).all()
        for old_row in all_rows[30:]:
            db.session.delete(old_row)

        db.session.commit()

    return {
        'success': len(fetched_items) > 0,
        'fetched': len(fetched_items),
        'inserted': inserted,
        'updated': updated,
        'errors': errors,
        'synced_at': now.strftime('%Y-%m-%d %H:%M')
    }
