"""
ساخت فایل‌های HTML آفلاین app از روی db/، فهرست درس‌ها و بانک سؤال.

اجرا:  python scraper/build_app.py                       (پیش‌فرض: app/curriculum.json)
       python scraper/build_app.py app/curriculum.json

دو نوع خروجی از یک قالب (app/template.html):
1. فایل آفلاین: برای هر نسخه (پسران، دختران) یک فایل HTML تکی که داده‌ها و تصویرها داخلش است
   و بدون اینترنت و بدون نصب کار می‌کند (app/dist/ahkam_boys.html و ahkam_girls.html).
2. PWA یکپارچه (app/dist/pwa/): یک برنامه برای هر دو نسخه؛ بار اول می‌پرسد پسر است یا دختر.
   داده هر نسخه یک فایل JSON جداست و سرویس‌ورکر همه را برای کار بدون اینترنت نگه می‌دارد.
   این پوشه را می‌شود مستقیم روی هر میزبان HTTPS (مثلاً GitHub Pages) گذاشت.

داده هر نسخه: مسائل رساله و استفتائات مناسب نوجوان همان نسخه (برای «فهرست» و «جستجو»)
+ درس‌ها + سؤال‌های آزمون.
"""

import base64
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "db"

# رنگ اصلی هر نسخه (رنگ‌های کامل در خود قالب است؛ این فقط برای theme-color مرورگر)
THEME_COLOR = {"male": "#0f6e6a", "female": "#8a3c7c"}
APP_NAME = "احکام نوجوانان"
APP_DESC = "آموزش قدم‌به‌قدم احکام ضروری برای نوجوانان تازه‌مکلف، با درس، آزمون، مرور هوشمند و جستجو؛ بر اساس رساله و استفتائات آیت‌الله العظمی مکارم شیرازی"
ASSETS = ROOT / "app" / "assets"
ICONS = ASSETS / "icons"        # ساخته‌شده با scraper/make_icons.ps1
LEVEL_CODE = {"essential": "e", "important": "i", "useful": "u", "reference": "r"}

# مترادف‌های جستجو (فقط برای پیدا کردن؛ روی متن احکام اثری ندارد)
SYNONYMS = {
    "ادرار": ["بول"], "پیشاب": ["بول"], "مدفوع": ["غائط"], "دستشویی": ["تخلی", "مستراح"], "توالت": ["تخلی", "مستراح"],
    "پریود": ["حیض", "عادت"], "قاعدگی": ["حیض", "عادت"], "خودارضایی": ["استمناء", "استمنا"], "احتلام": ["منی", "جنابت"],
    "شکسته": ["قصر", "مسافر"], "حجاب": ["پوشش"], "روسری": ["حجاب", "پوشش"], "آرایش": ["زینت"], "ریش": ["محاسن"],
    "سیگار": ["دخانیات"], "قلیان": ["دخانیات"], "آهنگ": ["موسیقی", "غنا"], "ترانه": ["موسیقی", "غنا"], "طهارت": ["تطهیر"],
    "لاک": ["مانع"], "صوم": ["روزه"], "صلاه": ["نماز"], "جنب": ["جنابت"], "بین": ["میان"], "میان": ["بین"],
}


VIDEO_GROUPS = ["وضو", "غسل", "تیمم", "نماز"]


def video_names(title):
    """«موشن گرافیک آموزش احکام وضو؛ انواع وضو» → ("وضو", "انواع وضو")"""
    rest = title.split("آموزش احکام", 1)[-1].strip(" ؛-–")
    if "آموزش احکام" not in title:          # «رونمایی از مجموعه موشن گرافیک ...»
        return "نماز", "معرفی مجموعه احکام نماز"
    parts = re.split(r"\s*[؛]\s*|\s+[-–]\s+", rest, maxsplit=1)
    g = parts[0].replace("ّ", "").strip()
    t = parts[1].strip() if len(parts) > 1 else rest
    return g, re.sub(r"\s+", " ", t.replace("–", "-"))


def video_group_order(title):
    g = video_names(title)[0]
    return VIDEO_GROUPS.index(g) if g in VIDEO_GROUPS else len(VIDEO_GROUPS)


MIME = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml"}


def find_sprite(gender):
    if not (ASSETS / "sprite.json").exists():
        return None
    for ext in (".webp", ".png", ".jpg", ".svg"):
        f = ASSETS / f"sprite_{gender}{ext}"
        if f.exists():
            return f
    return None


def sprite_grid():
    if not (ASSETS / "sprite.json").exists():
        return None
    smap = json.loads((ASSETS / "sprite.json").read_text(encoding="utf-8"))
    return {"cols": smap["cols"], "rows": smap["rows"], "cells": smap["cells"]}


def sprite_rule(gender, url):
    # تصویر نسخه فعلی (روی <html data-g>) + تصویر هر نسخه در صفحه ورود (کلاس g-male / g-female)
    return f':root[data-g="{gender}"] .spr, :root .spr.g-{gender}.g-{gender} {{ background-image: url({url}); }}\n'


def js(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def fill(template, cfg_js, embed, sprite_css, head, title):
    html = template.replace("__BUILD_CFG__", js(cfg_js)).replace("__EMBED_DATA__", js(embed) if embed else "null")
    html = html.replace("/*__SPRITE_CSS__*/", sprite_css).replace("<!--__HEAD__-->", head)
    return html.replace("__TITLE__", title)


def short_hash(b):
    return hashlib.sha256(b).hexdigest()[:10]


def build_pwa(template, built, ids, out_rel, stats):
    """پوشه PWA: index.html، داده هر نسخه، تصویرها، آیکون‌ها، manifest و سرویس‌ورکر.
    نام فایل‌های بزرگ (داده و تصویر) هَش محتوا را دارد؛ پس فقط وقتی عوض شوند دوباره بارگیری می‌شوند."""
    out = ROOT / out_rel
    if out.exists():
        shutil.rmtree(out)
    (out / "data").mkdir(parents=True)
    genders = [v["gender"] for v, _ in built.values()]
    data_urls, sprite_css, immutable, files = {}, "", [], []
    for v, data in built.values():
        g = v["gender"]
        raw = js(data).encode("utf-8")
        name = f"data/{g}.{short_hash(raw)}.json"
        (out / name).write_bytes(raw)
        data_urls[g] = name; immutable.append(name)
        sf = find_sprite(g)
        if sf:
            b = sf.read_bytes()
            sname = f"sprite_{g}.{short_hash(b)}{sf.suffix}"
            (out / sname).write_bytes(b)
            sprite_css += sprite_rule(g, sname); immutable.append(sname)
    icons = []
    if ICONS.exists():
        (out / "icons").mkdir()
        for f in sorted(ICONS.glob("*.png")):
            shutil.copy2(f, out / "icons" / f.name); icons.append(f"icons/{f.name}")
    head = "\n".join([
        '<meta name="theme-color" content="#0f6e6a">',
        f'<meta name="description" content="{APP_DESC}">',
        '<link rel="manifest" href="manifest.webmanifest">',
        '<link rel="icon" type="image/png" href="icons/favicon-64.png">',
        '<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">',
        '<meta name="apple-mobile-web-app-capable" content="yes">',
        '<meta name="mobile-web-app-capable" content="yes">',
        f'<meta name="apple-mobile-web-app-title" content="{APP_NAME}">',
        '<meta name="apple-mobile-web-app-status-bar-style" content="default">',
    ])
    # آمار بی‌نام (GoatCounter): اسکریپت شمارش داخل برنامه کپی می‌شود (app/assets/count.js، مجوز ISC)
    stats_js = None
    if stats.get("goatcounter") and (ASSETS / "count.js").exists():
        shutil.copy2(ASSETS / "count.js", out / "count.js")
        stats_js = {"url": stats["goatcounter"], "script": "count.js"}
    cfg_js = {"mode": "pwa", "genders": genders, "ids": ids, "sprite": sprite_grid(), "stats": stats_js,
              "icon": "icons/icon-192.png" if "icons/icon-192.png" in icons else None, "data": data_urls}
    (out / "index.html").write_text(fill(template, cfg_js, None, sprite_css, head, APP_NAME), encoding="utf-8")

    manifest = {
        "id": "./", "name": APP_NAME, "short_name": APP_NAME, "description": APP_DESC,
        "lang": "fa", "dir": "rtl", "start_url": "./", "scope": "./", "display": "standalone",
        "orientation": "portrait", "background_color": "#f5f6f8", "theme_color": "#0f6e6a",
        "categories": ["education", "books"],
        "icons": [{"src": f"icons/{n}", "sizes": s, "type": "image/png", "purpose": pur} for n, s, pur in (
            ("icon-192.png", "192x192", "any"), ("icon-512.png", "512x512", "any"),
            ("maskable-192.png", "192x192", "maskable"), ("maskable-512.png", "512x512", "maskable"))
            if f"icons/{n}" in icons],
    }
    (out / "manifest.webmanifest").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    core = ["./", "index.html", "manifest.webmanifest"] + icons + (["count.js"] if stats_js else [])
    version = short_hash("".join(sorted(core + immutable)).encode() + (out / "index.html").read_bytes())
    sw = (ROOT / "app" / "sw_template.js").read_text(encoding="utf-8")
    sw = sw.replace("__VERSION__", version).replace("__CORE__", js(core)).replace("__IMMUTABLE__", js(immutable))
    (out / "sw.js").write_text(sw, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")   # GitHub Pages: پوشه‌ها و فایل‌ها همان‌طور سرو شوند
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"PWA: {', '.join(genders)} -> {out.relative_to(ROOT)} ({size // 1024} KB، نسخه {version})")


def load(name):
    return json.loads((DB / name).read_text(encoding="utf-8"))["items"]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cfg_path = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "app/curriculum.json")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    bank = json.loads((ROOT / "app" / "questions.json").read_text(encoding="utf-8"))["questions"]
    resaleh, estefta = load("resaleh.json"), load("estefta.json")
    by_num = {}
    for it in resaleh:
        if not it["duplicate_of"]:
            for n in it["masaleh_numbers"]:
                by_num.setdefault(n, it)
    by_eid = {it["site_id"]: it for it in estefta}
    template = (ROOT / "app" / "template.html").read_text(encoding="utf-8")

    # ---- ویدئوهای موشن‌گرافیک سایت (video.makarem.ir) و نگاشت آن‌ها به بخش‌های رساله
    vids = json.loads((ROOT / "data" / "videos.json").read_text(encoding="utf-8"))["videos"]
    vid_by_id = {v["id"]: v for v in vids}
    vrules = sorted(json.loads((ROOT / "data" / "video_map.json").read_text(encoding="utf-8"))["rules"], key=lambda r: -len(r[0]))

    def videos_for(path):
        k = " › ".join(path)
        for prefix, ids in vrules:
            if k == prefix or k.startswith(prefix + " › "):
                return [i for i in ids if i in vid_by_id]
        return []
    levels_e = set(cfg.get("estefta_levels", ["essential", "important"]))
    glossary = json.loads((ROOT / "app" / "glossary.json").read_text(encoding="utf-8"))

    ids = {v["gender"]: vid for vid, v in cfg["versions"].items()}   # male → boys (کلید ذخیره در مرورگر: ahkam-boys)
    built = {}
    for vid, v in cfg["versions"].items():
        allowed = {"all", v["gender"]}
        warnings = []

        # ---- درس‌ها
        lessons, lesson_uids = [], []
        for L in v["lessons"]:
            uids = []
            for n in L.get("resaleh", []):
                it = by_num.get(n)
                if not it:
                    warnings.append(f"{L['id']}: مسئله {n} پیدا نشد"); continue
                if it["audience"]["gender"] not in allowed:
                    warnings.append(f"{L['id']}: مسئله {n} برای {it['audience']['code']} است")
                uids.append(it["uid"])
            for eid in L.get("estefta", []):
                it = by_eid.get(eid)
                if not it:
                    warnings.append(f"{L['id']}: استفتای {eid} پیدا نشد"); continue
                if it["audience"]["gender"] not in allowed:
                    warnings.append(f"{L['id']}: استفتای {eid} برای {it['audience']['code']} است")
                uids.append(it["uid"])
            lessons.append({"id": L["id"], "title": L["title"], "part": L.get("part", ""), "items": uids})
            lesson_uids += uids

        # ---- موارد نسخه (برای فهرست و جستجو)
        pick = [it for it in resaleh if not it["duplicate_of"] and it["audience"]["age"] == "teen" and it["audience"]["gender"] in allowed]
        pick += [it for it in estefta if it["kind"] == "estefta" and it["audience"]["age"] == "teen"
                 and it["audience"]["gender"] in allowed and it["level"] in levels_e]
        # ---- واژه‌نامه: تعریف ساده + پیوند به مسائلی از رساله که خود واژه را تعریف کرده‌اند
        gloss = []
        for g in glossary["terms"]:
            if g.get("g", "all") not in allowed:
                continue
            refs = []
            for n in g.get("r", []):
                it = by_num.get(n)
                if it and it["audience"]["gender"] in allowed:
                    refs.append(it["uid"])
                else:
                    warnings.append(f"واژه {g['t']}: مسئله {n} پیدا نشد یا مناسب این نسخه نیست")
            row = {"t": g["t"], "d": g["d"], "c": glossary["categories"].index(g["c"])}
            if g.get("v"): row["v"] = g["v"]
            if refs: row["r"] = refs
            if g.get("m") is False: row["m"] = 0
            gloss.append(row)
        gloss_uids = [u for g in gloss for u in g.get("r", [])]

        have = {it["uid"] for it in pick}
        all_by_uid = {it["uid"]: it for it in resaleh + estefta}
        for u in lesson_uids + gloss_uids:
            if u not in have:
                pick.append(all_by_uid[u]); have.add(u)

        paths, path_idx, items = [], {}, []
        # همه ویدئوها (برای زبانه «ویدئوها»)، به ترتیب درس: وضو، غسل، تیمم، نماز
        vtable, vidx = [], {}
        for vv in sorted(vids, key=lambda x: (video_group_order(x["title"]), x["id"])):
            g, t = video_names(vv["title"])
            vidx[vv["id"]] = len(vtable)
            vtable.append({"id": vv["id"], "g": g, "t": t, "img": vv["image"]})
        for it in pick:
            p = it["section"]["path"][:-1] if it["source"] == "resaleh" else it["section"]["path"]
            key = "\u0001".join(p)
            if key not in path_idx:
                path_idx[key] = len(paths)
                paths.append(p)
            row = {"u": it["uid"], "t": it["title"], "p": path_idx[key], "l": LEVEL_CODE[it["level"]]}
            if it["source"] == "resaleh":
                row["n"] = it["masaleh_numbers"]
                row["x"] = it["text"]
                vs = videos_for(p)
                if vs:
                    row["v"] = [vidx[i] for i in vs]
            else:
                row["q"] = it["question"]
                row["a"] = it["answer"]
            items.append(row)

        # ---- سؤال‌ها
        questions = []
        lesson_ids = {L["id"] for L in lessons}
        for q in bank:
            if q["lesson"] not in lesson_ids or vid not in q.get("versions", [vid]):
                continue
            src = []
            for s in q["source"]:
                kind, ref = s.split(":")
                it = by_num.get(int(ref)) if kind == "R" else by_eid.get(int(ref))
                if it:
                    src.append(it["uid"])
                else:
                    warnings.append(f"سؤال {q['id']}: منبع {s} پیدا نشد")
            questions.append({"id": q["id"], "lesson": q["lesson"], "q": q["q"], "o": q["options"], "a": q["answer"], "s": src})
        for L in lessons:
            n = sum(1 for q in questions if q["lesson"] == L["id"])
            if n < 5:
                warnings.append(f"درس {L['id']}: فقط {n} سؤال")

        # ---- تصویر چندخانه‌ای (اسپرایت) شخصیت: app/assets/sprite_{gender}.(webp|png|jpg|svg)
        sprite_file = find_sprite(v["gender"])
        if sprite_file and sprite_file.stat().st_size > 600 * 1024:
            warnings.append(f"تصویر {sprite_file.name} {sprite_file.stat().st_size // 1024} KB است؛ بهتر است زیر ۶۰۰ KB باشد (webp یا jpg)")
        for L, LC in zip(lessons, v["lessons"]):
            if LC.get("img"):
                L["img"] = LC["img"]

        data = {
            "id": vid, "title": v["title"], "subtitle": v["subtitle"], "pass": cfg.get("pass_percent", 70),
            "quizSize": cfg.get("quiz_size", 6), "lessons": lessons, "paths": paths, "items": items,
            "questions": questions, "synonyms": SYNONYMS,
            "glossary": gloss, "glossCats": glossary["categories"], "videos": vtable, "videoGroups": VIDEO_GROUPS,
        }
        built[vid] = (v, data)

        # ---- خروجی ۱: فایل آفلاین تکی همین نسخه
        g = v["gender"]
        sprite_css = ""
        if sprite_file:
            sprite_css = sprite_rule(g, f"data:{MIME[sprite_file.suffix]};base64,{base64.b64encode(sprite_file.read_bytes()).decode()}")
        head = f'<meta name="theme-color" content="{THEME_COLOR[g]}">'
        fav = ICONS / "favicon-64.png"
        if fav.exists():
            head += f'\n<link rel="icon" type="image/png" href="data:image/png;base64,{base64.b64encode(fav.read_bytes()).decode()}">'
        cfg_js = {"mode": "offline", "genders": [g], "ids": ids, "sprite": sprite_grid(), "icon": None, "data": None}
        html = fill(template, cfg_js, {g: data}, sprite_css, head, f"{v['title']} — {v['subtitle']}")
        out = ROOT / v["output"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
        n_r = sum(1 for i in items if "x" in i)
        print(f"{vid}: {len(lessons)} درس، {len(questions)} سؤال، {n_r} مسئله و {len(items) - n_r} استفتا -> "
              f"{out.relative_to(ROOT)} ({out.stat().st_size // 1024} KB)")
        for w in warnings:
            print("  هشدار:", w)

    # ---- خروجی ۲: PWA یکپارچه (هر دو نسخه در یک برنامه)
    build_pwa(template, built, ids, cfg.get("pwa_output", "app/dist/pwa"), cfg.get("stats") or {})


if __name__ == "__main__":
    main()
