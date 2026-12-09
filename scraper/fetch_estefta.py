"""
دانلود متن عین استفتائات آیت‌الله مکارم شیرازی از makarem.ir/ahkam

روش: فهرست «همه گره‌های» درختواره فقه (حدود ۱۴۸۰ موضوع) صفحه‌به‌صفحه (۱۲ استفتا در هر
صفحه، با مرتب‌سازی پایدار sortby=1) خوانده می‌شود. فهرست گروه‌های اصلی همه زیرموضوع‌ها
را نمی‌آورد و ترتیب پیش‌فرض بین صفحه‌ها ثابت نیست؛ برای همین تک‌تک گره‌ها خوانده و
استفتائات با شناسه یکی می‌شوند. فهرست‌ها متن کامل سؤال و جواب را دارند؛ پس لازم نیست
صفحه تک‌تک استفتائات باز شود.
برای اطمینان، با --verify تعدادی استفتای تصادفی با صفحه اصلی‌شان مقایسه می‌شوند.

قاعده متن: مثل fetch_ahkam.py — فقط تگ‌ها حذف، فاصله‌های اول و آخر خط برداشته و
علامت ¬ به نیم‌فاصله تبدیل می‌شود. کلمات دست نمی‌خورند.

اجرا (از پوشه Makarem):
    python scraper/fetch_estefta.py                 # همه گروه‌ها + مقایسه ۵۰ نمونه
    python scraper/fetch_estefta.py --roots 48      # فقط یک گروه
    python scraper/fetch_estefta.py --verify 200    # مقایسه ۲۰۰ نمونه تصادفی

خروجی‌ها:
    data/fiqh_tree.json      درخت موضوعات استفتائات
    data/cache_estefta/      صفحه‌های فهرست (برای ادامه کار بعد از قطع)
    data/estefta_raw.json    استفتائات: عنوان، سؤال، جواب، موضوع‌ها، لینک
    data/estefta_report.txt  گزارش
"""

import argparse
import html
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_ahkam import CONFIG, DATA, html_to_text, http_get, log

CACHE = DATA / "cache_estefta"
TREE_URL = "https://makarem.ir/ahkam/fa/home/tree"
# ترتیب «جدیدترین» (sortby=1) ثابت است؛ ترتیب پیش‌فرض سایت بین صفحه‌ها جابه‌جا می‌شود
LIST_URL = "https://makarem.ir/ahkam/fa/category/index/{cat}?page={page}&sortby=1&sort=1&view=1"
PAGE_SIZE = 12
ITEM_URL = "https://makarem.ir/ahkam/fa/home/istifta/{id}"

ITEM_START = re.compile(r'<div class="question"><article><div class="row px-3 pt-3"><div class="col-lg-12" data-id="(\d+)">')
BLOCK_END = re.compile(r'</div>\s*</div>\s*<div class="row">')
CAT_RE = re.compile(r'href="/ahkam/fa/category/index/(\d+)[^"]*">([^<]*)</a>')


def load_tree(cfg):
    path = DATA / "fiqh_tree.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    log("دانلود درختواره فقه ...")
    tree = json.loads(http_get(TREE_URL, cfg))
    path.write_text(json.dumps(tree, ensure_ascii=False, indent=1), encoding="utf-8")
    return tree


def tree_paths(tree):
    paths = {}

    def walk(n, p):
        q = p + [n["text"].strip()]
        paths[n["id"]] = q
        for c in n["children"]:
            walk(c, q)

    for n in tree:
        walk(n, [])
    return paths


def list_page(cat, page, cfg):
    path = CACHE / f"{cat}_{page}.html"
    if path.exists():
        t = path.read_text(encoding="utf-8")
        if "</html>" in t:
            return t
    t = http_get(LIST_URL.format(cat=cat, page=page), cfg)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(t, encoding="utf-8")
    tmp.replace(path)
    time.sleep(cfg["delay_seconds"])
    return t


def crawl_node(cat, cfg):
    """همه صفحه‌های فهرست یک موضوع؛ تا صفحه‌ای که کمتر از ۱۲ استفتا دارد."""
    pages, page = [], 1
    while True:
        t = list_page(cat, page, cfg)
        n = len(ITEM_START.findall(t))
        if n == 0:
            # صفحه خالی cache نمی‌ماند تا اجرای بعدی استفتائات تازه را هم بگیرد
            (CACHE / f"{cat}_{page}.html").unlink(missing_ok=True)
            return pages
        pages.append((page, t))
        if n < PAGE_SIZE:
            return pages
        page += 1


def parse_items(page_html):
    starts = list(ITEM_START.finditer(page_html))
    for k, m in enumerate(starts):
        chunk_end = starts[k + 1].start() if k + 1 < len(starts) else len(page_html)
        chunk = page_html[m.end():chunk_end]
        yield int(m.group(1)), parse_block(chunk)


def parse_block(chunk):
    h = chunk.find("</header>")
    header, body = chunk[:h], chunk[h + len("</header>"):]
    title = re.search(r"<h3>(.*?)</h3>", header, re.S)
    question = re.search(r"<h2>(.*?)</h2>", header, re.S)
    m_end = BLOCK_END.search(body)
    answer_html = body[: m_end.start()].strip() if m_end else body.strip()
    answer_html = re.sub(r"(\s*</div>\s*)+$", "", answer_html)
    # فقط لینک‌های بخش «دسته‌ها»ی همین استفتا (نه صفحه‌بندی و ستون کناری)
    cats_div = re.search(r'class="[^"]*\bcats">(.*?)</div>', body, re.S)
    cats = [(int(i), html.unescape(n).strip()) for i, n in CAT_RE.findall(cats_div.group(1))] if cats_div else []
    q_text = html_to_text(question.group(1)) if question else ""
    a_text = html_to_text(answer_html)
    # در سایت بعضی مسائل رساله در جای «سؤال» آمده‌اند و جواب ندارند
    kind = "resaleh_masaleh" if not a_text and re.match(r"مس[أئا]ل[هة]\s*[0-9۰-۹]", q_text) else "estefta"
    return {
        "title": html_to_text(title.group(1)) if title else "",
        "kind": kind,
        "question": q_text,
        "answer": a_text,
        "answer_html": answer_html,
        "categories": cats,
    }


def item_page_answer(item_id, cfg):
    t = http_get(ITEM_URL.format(id=item_id) + "/x", cfg)
    m = re.search(r'data-id="%d">' % item_id, t)
    if not m:
        return None
    return parse_block(t[m.end():])


def main():
    ap = argparse.ArgumentParser(description="دانلود استفتائات از makarem.ir")
    ap.add_argument("--roots", type=int, nargs="+", help="فقط این گروه‌ها (شناسه)")
    ap.add_argument("--verify", type=int, default=50, help="تعداد نمونه تصادفی برای مقایسه با صفحه اصلی")
    args = ap.parse_args()

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    CACHE.mkdir(parents=True, exist_ok=True)
    tree = load_tree(cfg)
    paths = tree_paths(tree)
    roots = [n for n in tree if not args.roots or n["id"] in args.roots]

    # فهرست گروه اصلی همه زیرموضوع‌ها را نمی‌آورد؛ پس همه گره‌های درخت خوانده می‌شوند
    nodes = []

    def walk(n, root_id):
        nodes.append((n["id"], root_id))
        for c in n["children"]:
            walk(c, root_id)

    for r in roots:
        walk(r, r["id"])
    log(f"{len(nodes)} موضوع برای خواندن")

    items, node_counts, done = {}, {}, 0
    with ThreadPoolExecutor(max_workers=cfg.get("workers", 4)) as pool:
        results = pool.map(lambda nr: (nr, crawl_node(nr[0], cfg)), nodes)
        for (node_id, root_id), pages in results:
            done += 1
            ids_here = set()
            for page_no, t in pages:
                for item_id, data in parse_items(t):
                    ids_here.add(item_id)
                    it = items.setdefault(item_id, {"id": item_id, **data, "roots": [], "listed_in": []})
                    if root_id not in it["roots"]:
                        it["roots"].append(root_id)
                    if node_id not in it["listed_in"]:
                        it["listed_in"].append(node_id)
            node_counts[node_id] = len(ids_here)
            if done % 50 == 0 or done == len(nodes):
                log(f"[{done}/{len(nodes)}] موضوع خوانده شد — {len(items)} استفتای غیرتکراری تا اینجا")

    # مسیر موضوعی هر دسته از روی درخت
    for it in items.values():
        it["categories"] = [
            {"id": cid, "name": name, "path": paths.get(cid, [name])} for cid, name in it["categories"]
        ]
        it["url"] = ITEM_URL.format(id=it["id"])

    # کنترل: جواب خالی، یا جوابی که شاید در فهرست کوتاه شده باشد
    empty = [i for i in items.values() if not i["answer"] and i["kind"] != "resaleh_masaleh"]
    resaleh_like = sum(1 for i in items.values() if i["kind"] == "resaleh_masaleh")
    leaked = [i for i in items.values() if "دسته‌ها:" in i["answer"]]
    suspicious = [i for i in items.values() if re.search(r"(\.\.\.|…)\s*$", i["answer"])]
    for it in suspicious:
        full = item_page_answer(it["id"], cfg)
        if full and full["answer"] != it["answer"]:
            it.update({k: full[k] for k in ("answer", "answer_html")})
            it["answer_from"] = "item_page"

    # مقایسه نمونه تصادفی با صفحه اصلی هر استفتا
    sample = random.sample(list(items.values()), min(args.verify, len(items)))
    with ThreadPoolExecutor(max_workers=cfg.get("workers", 4)) as pool:
        fulls = list(pool.map(lambda i: (i, item_page_answer(i["id"], cfg)), sample))
    mismatches = [
        f"{i['id']} {i['title']}"
        for i, f in fulls
        if not f or (f["answer"], f["question"], f["title"]) != (i["answer"], i["question"], i["title"])
    ]

    out_items = sorted(items.values(), key=lambda i: i["id"])
    out = {
        "source": "استفتائات آیت‌الله العظمی مکارم شیرازی — makarem.ir/ahkam",
        "license_note": "استفاده از مطالب با ذکر منبع بلامانع است (به نقل از سایت)",
        "text_policy": "متن عین سایت؛ فقط تگ‌های HTML حذف، فاصله‌های اول و آخر هر خط برداشته و علامت ¬ به نیم‌فاصله تبدیل شده است",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(out_items),
        "items": out_items,
    }
    suffix = "" if not args.roots else "_" + "_".join(map(str, args.roots))
    target = DATA / f"estefta_raw{suffix}.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    per_root = {r["text"]: sum(1 for i in out_items if r["id"] in i["roots"]) for r in roots}
    (DATA / "estefta_node_counts.json").write_text(
        json.dumps({str(k): v for k, v in node_counts.items()}, ensure_ascii=False, indent=0), encoding="utf-8"
    )
    report = [
        f"زمان: {out['generated_at']}",
        f"تعداد استفتائات: {len(out_items)}",
        *[f"  {k}: {v}" for k, v in per_root.items()],
        f"مسئله رساله در قالب استفتا (بدون جواب، متن در «سؤال»): {resaleh_like}",
        f"جواب خالی (غیر از مسائل رساله): {len(empty)}",
        f"جواب آلوده به «دسته‌ها:»: {len(leaked)}",
        f"جواب مشکوک به کوتاه‌شدن (با صفحه اصلی جایگزین شد اگر فرق داشت): {len(suspicious)}",
        f"مقایسه نمونه با صفحه اصلی: {len(sample)} نمونه، {len(mismatches)} ناهمخوان",
        f"فاصله نهایی بین درخواست‌ها: {cfg['delay_seconds']:.2f} ثانیه",
        "",
        "== جواب خالی ==", *[f"{i['id']} {i['title']}" for i in empty],
        "", "== ناهمخوان با صفحه اصلی ==", *mismatches,
    ]
    (DATA / "estefta_report.txt").write_text("\n".join(report), encoding="utf-8")
    log("\n".join(report[: 8 + len(per_root)]))
    log(f"خروجی: {target}")


if __name__ == "__main__":
    main()
