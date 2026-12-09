"""
پیدا کردن ویدئوهای «موشن گرافیک آموزش احکام» در video.makarem.ir.
صفحه‌های ویدئو را در بازه‌های شناسه پیمایش می‌کند و عنوان، فایل mp4 و تصویر را برمی‌دارد.
خروجی: data/videos.json
اجرا:  python -I scraper/fetch_videos.py
"""
import json
import re
import sys
import html as H
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RANGES = [(418600, 418900), (420590, 420730)]
UA = {"User-Agent": "Mozilla/5.0 (ahkam-app research)"}


def get(vid):
    url = f"https://video.makarem.ir/fa/video/index/x?id={vid}"
    for _ in range(3):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode("utf-8", "ignore")
        except Exception:
            pass
    return ""


def parse(vid):
    p = get(vid)
    m = re.search(r"<title>(.*?)</title>", p, re.S)
    if not m:
        return None
    title = H.unescape(m.group(1)).strip()
    if "موشن گرافیک آموزش احکام" not in title or "زبان اشاره" in title:
        return None
    mp4 = re.findall(r"https?://[^\"' ]*\.mp4", p)
    img = re.findall(r"https?://cdn\.makarem\.ir/[^\"' ]*LogoImages[^\"' ]*\.(?:jpg|png)", p)
    return {"id": vid, "title": title, "url": f"https://video.makarem.ir/fa/video/index/x?id={vid}",
            "mp4": mp4[0] if mp4 else None, "image": img[0] if img else None}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ids = [i for a, b in RANGES for i in range(a, b)]
    with ThreadPoolExecutor(6) as ex:
        res = [r for r in ex.map(parse, ids) if r]
    res.sort(key=lambda r: r["id"])
    out = ROOT / "data" / "videos.json"
    out.write_text(json.dumps({"source": "video.makarem.ir", "videos": res}, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in res:
        print(r["id"], r["title"])
    print(len(res), "ویدئو ->", out)


if __name__ == "__main__":
    main()
