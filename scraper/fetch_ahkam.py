"""
دانلود متن عین مسائل رساله توضیح المسائل آیت‌الله مکارم شیرازی از makarem.ir

قاعده اصلی: متن مسائل دست نمی‌خورد. فقط تگ‌های HTML حذف و فاصله‌های اول و آخر
هر خط برداشته می‌شود. هیچ حرفی (مثلاً ي/ى عربی) به فارسی تبدیل نمی‌شود.
HTML خام هر مسئله هم برای بازبینی در خروجی نگه داشته می‌شود.

فقط از کتابخانه استاندارد پایتون استفاده می‌کند (نیاز به نصب چیزی نیست).

اجرا (از پوشه Makarem):
    python scraper/fetch_ahkam.py              # همه فصل‌های config.json
    python scraper/fetch_ahkam.py --limit 20   # آزمایش با ۲۰ صفحه اول
    python scraper/fetch_ahkam.py --ids 17402 26110

صفحه‌های دانلودشده در data/cache ذخیره می‌شوند؛ اگر اجرا قطع شد، دوباره اجرا
کنید تا از همان‌جا ادامه دهد. برای دانلود دوباره یک صفحه، فایلش را از cache پاک کنید.

خروجی‌ها:
    data/tree.json        درخت کامل فهرست رساله (همان‌طور که سایت می‌دهد)
    data/ahkam_raw.json   متن عین مسائل با شماره، مسیر موضوعی و لینک
    data/report.txt       گزارش: تعداد، صفحه‌های خالی، خطاها، شماره‌های ناجور
"""

import argparse
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = Path(__file__).resolve().parent / "config.json"
DATA = ROOT / "data"
CACHE = DATA / "cache"

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
# شماره مسئله در متن: «مسأله 10ـ» یا «مسئله ۱۰ -»
MASALEH_RE = re.compile(r"مس[أئا]ل[هة]\s*([0-9۰-۹٠-٩]+)")
# شماره در عنوان درخت: «معنى تقليد (2)» یا «نشانه های بلوغ(1909)»
TITLE_NUM_RE = re.compile(r"\(\s*([0-9۰-۹٠-٩]+)\s*\)\s*$")


def log(msg):
    sys.stdout.buffer.write((msg + "\n").encode("utf-8"))
    sys.stdout.flush()


def http_get(url, cfg):
    """با هر خطا، فاصله بین درخواست‌ها (cfg['delay_seconds']) دو برابر می‌شود."""
    req = urllib.request.Request(url, headers={"User-Agent": cfg["user_agent"]})
    last = None
    for attempt in range(1, cfg["retries"] + 1):
        try:
            with urllib.request.urlopen(req, timeout=cfg["timeout_seconds"]) as r:
                return r.read().decode("utf-8")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            cfg["delay_seconds"] = min(max(cfg["delay_seconds"] * 2, 0.5), cfg["max_delay_seconds"])
            wait = cfg["delay_seconds"] * 3 * attempt
            log(f"  ! خطا ({attempt}/{cfg['retries']}): {e} — فاصله جدید {cfg['delay_seconds']:.2f} ثانیه، {wait:.1f} ثانیه صبر")
            time.sleep(wait)
    raise RuntimeError(f"دانلود نشد: {url} ({last})")


def load_tree(cfg):
    path = DATA / "tree.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    log("دانلود فهرست رساله ...")
    tree = json.loads(http_get(cfg["tree_url"], cfg))
    path.write_text(json.dumps(tree, ensure_ascii=False, indent=1), encoding="utf-8")
    return tree


def index_tree(tree):
    """id -> (node, path of titles from the chapter down to this node)"""
    idx = {}

    def walk(node, path):
        p = path + [node["text"].strip()]
        idx[node["id"]] = (node, p)
        for c in node["children"]:
            walk(c, p)

    for n in tree:
        walk(n, [])
    return idx


def select_nodes(tree, idx, cfg, only_ids=None):
    """همه گره‌های فصل‌های انتخاب‌شده (برگ و غیربرگ) به ترتیب درخت."""
    if only_ids:
        return [i for i in only_ids if i in idx]
    if cfg.get("all_chapters"):
        # کل رساله؛ فهرست chapters فقط وقتی all_chapters خاموش باشد به کار می‌رود
        cfg = {**cfg, "chapters": [n["text"].strip() for n in tree]}
    wanted = set(cfg["chapters"])
    found = {n["text"].strip() for n in tree}
    missing = wanted - found
    if missing:
        log("هشدار: این فصل‌ها در درخت پیدا نشدند: " + "، ".join(sorted(missing)))
    ids = []

    def walk(node):
        ids.append(node["id"])
        for c in node["children"]:
            walk(c)

    for n in tree:
        if n["text"].strip() in wanted:
            walk(n)
    for extra in cfg.get("extra_node_ids", []):
        if extra in idx and extra not in ids:
            ids.append(extra)
    return ids


def cached(node_id):
    """صفحه از cache، فقط اگر کامل ذخیره شده باشد."""
    path = CACHE / f"{node_id}.html"
    if path.exists():
        page = path.read_text(encoding="utf-8")
        if "</html>" in page:
            return page
    return None


def fetch_page(node_id, cfg):
    page = cached(node_id)
    if page is not None:
        return page, False
    page = http_get(cfg["page_url"].format(id=node_id), cfg)
    tmp = CACHE / f"{node_id}.tmp"
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(CACHE / f"{node_id}.html")  # نوشتن اتمی: فایل نیمه‌کاره نمی‌ماند
    time.sleep(cfg["delay_seconds"])
    return page, True


def prefetch(ids, idx, cfg):
    """دانلود موازی صفحه‌هایی که در cache نیستند."""
    todo = [i for i in ids if cached(i) is None]
    workers = cfg.get("workers", 1)
    log(f"{len(ids) - len(todo)} صفحه در cache، {len(todo)} صفحه برای دانلود با {workers} اتصال همزمان")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_page, i, cfg): i for i in todo}
        for fut in as_completed(futures):
            done += 1
            node_id = futures[fut]
            try:
                fut.result()
                log(f"[{done}/{len(todo)}] {node_id} {idx[node_id][1][-1]}")
            except RuntimeError as e:
                log(f"[{done}/{len(todo)}] ✗ {e}")


def extract(page, node_id):
    """بخش متن مسئله را از صفحه جدا می‌کند. خروجی: (html خام، متن)"""
    start = re.search(r'<div[^>]*data-id="%d"[^>]*>' % node_id, page)
    if not start:
        return None, None
    rest = page[start.end():]
    h = rest.find("</header>")
    body = rest[h + len("</header>"):] if h != -1 else rest
    end = body.find("</article>")
    if end == -1:
        return None, None
    body = body[:end]
    # حذف بستن divهای ردیف و ستون انتهای article
    body = re.sub(r"(\s*</div>\s*)+$", "", body).strip()
    return body, html_to_text(body)


def html_to_text(fragment):
    t = re.sub(r"(?i)<br\s*/?>", "\n", fragment)
    t = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", t)
    t = re.sub(r"(?i)</t[dh]>", "\t", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t).replace("\r", "")
    # خطای تایپی سایت: «¬» به‌جای نیم‌فاصله (مثل «نشانه¬ی») — اصلاح علامت، نه متن
    t = t.replace("¬", "‌")
    lines = [ln.strip() for ln in t.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def to_int(s):
    return int(s.translate(PERSIAN_DIGITS))


def main():
    ap = argparse.ArgumentParser(description="دانلود متن عین مسائل رساله از makarem.ir")
    ap.add_argument("--limit", type=int, help="فقط N صفحه اول (برای آزمایش)")
    ap.add_argument("--ids", type=int, nargs="+", help="فقط این شناسه‌ها")
    args = ap.parse_args()

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    CACHE.mkdir(parents=True, exist_ok=True)

    tree = load_tree(cfg)
    idx = index_tree(tree)
    ids = select_nodes(tree, idx, cfg, args.ids)
    if args.limit:
        ids = ids[: args.limit]
    log(f"{len(ids)} صفحه برای پردازش")
    prefetch(ids, idx, cfg)

    items, empty, failed, mismatch = [], [], [], []
    for node_id in ids:
        node, path = idx[node_id]
        page = cached(node_id)
        if page is None:
            failed.append(f"{node_id} {' > '.join(path)} :: دانلود نشد")
            continue
        raw_html, text = extract(page, node_id)
        if text and text.strip().lower() == "null":
            text = None  # صفحه‌های سرفصل در سایت به‌جای متن، کلمه null دارند
        if not text:
            # گره‌های غیربرگ معمولاً متن ندارند؛ فقط برگ خالی مشکل است
            if not node["children"]:
                empty.append(f"{node_id} {' > '.join(path)}")
            continue

        numbers = [to_int(m) for m in MASALEH_RE.findall(text)]
        number_source = "text" if numbers else None
        tm = TITLE_NUM_RE.search(path[-1])
        if tm and numbers and to_int(tm.group(1)) not in numbers:
            mismatch.append(f"{node_id} عنوان={tm.group(1)} متن={numbers} :: {path[-1]}")
        if not numbers and tm:
            # بعضی مسائل در سایت بدون «مسأله N» آمده‌اند؛ شماره از عنوان گرفته می‌شود
            numbers, number_source = [to_int(tm.group(1))], "title"

        items.append({
            "id": node_id,
            "title": path[-1],
            "chapter": path[0],
            "path": path,
            "masaleh_numbers": numbers,
            "number_source": number_source,
            "is_leaf": not node["children"],
            "url": cfg["page_url"].format(id=node_id).replace("/x", ""),
            "text": text,
            "html": raw_html,
        })

    # یک مسئله گاهی زیر دو عنوان آمده (مثلاً مسئله 1)؛ تکراری‌ها علامت می‌خورند
    seen, duplicates = {}, []
    for it in items:
        first = seen.setdefault(it["text"], it["id"])
        it["duplicate_of"] = first if first != it["id"] else None
        if it["duplicate_of"]:
            duplicates.append(f"{it['id']} همان متن {first} :: {it['title']}")

    out = {
        "source": "رساله توضیح المسائل آیت‌الله العظمی مکارم شیرازی — makarem.ir/ahkam/fa/treatise",
        "license_note": "استفاده از مطالب با ذکر منبع بلامانع است (به نقل از سایت)",
        "text_policy": "متن عین سایت؛ فقط تگ‌های HTML حذف، فاصله‌های اول و آخر هر خط برداشته و علامت ¬ به نیم‌فاصله تبدیل شده است",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(items),
        "items": items,
    }
    target = DATA / ("ahkam_raw.json" if not (args.limit or args.ids) else "ahkam_sample.json")
    target.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    report = [
        f"زمان: {out['generated_at']}",
        f"صفحه‌های پردازش‌شده: {len(ids)}",
        f"مسئله‌های دارای متن: {len(items)}",
        f"برگ‌های بدون متن: {len(empty)}",
        f"خطای دانلود: {len(failed)}",
        f"ناهمخوانی شماره عنوان و متن: {len(mismatch)}",
        f"مسئله‌های تکراری (یک متن زیر چند عنوان): {len(duplicates)}",
        f"فاصله نهایی بین درخواست‌ها: {cfg['delay_seconds']:.2f} ثانیه",
        "",
        "== تکراری ==", *duplicates,
        "",
        "== برگ‌های بدون متن ==", *empty,
        "", "== خطای دانلود ==", *failed,
        "", "== ناهمخوانی شماره ==", *mismatch,
    ]
    (DATA / "report.txt").write_text("\n".join(report), encoding="utf-8")
    log("\n".join(report[:8]))
    log(f"خروجی: {target}")


if __name__ == "__main__":
    main()
