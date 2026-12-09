"""
ساخت پایگاه داده پالایش‌شده از داده‌های خام دانلودشده.

ورودی‌ها (پوشه data):
    ahkam_raw.json, estefta_raw.json, tree.json, fiqh_tree.json, classification_rules.json
خروجی‌ها (پوشه db):
    resaleh.json      مسائل رساله
    estefta.json      استفتائات
    taxonomy.json     کدهای مخاطب و سطح + درخت موضوعات هر دو منبع
    ahkam.sqlite      همه موارد بالا در SQLite با جستجوی تمام‌متن (FTS5)
    build_report.txt  آمار و موارد نیازمند بازبینی

متن احکام دست نمی‌خورد؛ فقط فیلد html خام حذف می‌شود (در data/*_raw.json می‌ماند).
اجرا:  python scraper/build_db.py
"""

import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA, DB = ROOT / "data", ROOT / "db"

LEVEL_RANK = {"reference": 1, "useful": 2, "important": 3, "essential": 4}
AGE_RANK = {"adult": 1, "teen": 2}
MASALEH_RE = re.compile(r"مس[أئا]ل[هة]\s*([0-9۰-۹]+)")
FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def index_tree(tree):
    """id -> {name, parent, path_names, path_ids}"""
    idx = {}

    def walk(n, names, ids):
        names2, ids2 = names + [n["text"].strip()], ids + [n["id"]]
        idx[n["id"]] = {"name": names2[-1], "path": names2, "path_ids": ids2}
        for c in n["children"]:
            walk(c, names2, ids2)

    for n in tree:
        walk(n, [], [])
    return idx


def rule_for(node_id, tree_idx, rules, default):
    """نزدیک‌ترین قاعده از خود گره به سمت ریشه."""
    info = tree_idx.get(node_id)
    if not info:
        return default, None
    for nid in reversed(info["path_ids"]):
        r = rules.get(str(nid))
        if r:
            return r, nid
    return default, None


def apply_keywords(rule, text, kw):
    if rule["gender"] != "all":
        return rule["gender"], False
    hit_f = any(k in text for k in kw["female"])
    hit_m = any(k in text for k in kw["male"])
    if hit_f and not hit_m:
        return "female", True
    if hit_m and not hit_f:
        return "male", True
    return "all", False


def audience(age, gender):
    return {"age": age, "gender": gender, "code": f"{age}_{gender}"}


def best_rule(candidates):
    """از چند قاعده (برای استفتای چندموضوعی)، مرتبط‌ترین برای نوجوان انتخاب می‌شود."""
    return max(candidates, key=lambda c: (AGE_RANK[c[0]["age"]], LEVEL_RANK[c[0]["level"]]))


def build_resaleh(raw, tidx, R):
    out = []
    for it in raw["items"]:
        rule, rule_node = rule_for(it["id"], tidx, R["resaleh"], R["default"])
        gender, by_kw = apply_keywords(rule, it["title"], R["keyword_gender"])
        info = tidx[it["id"]]
        out.append({
            "uid": f"R-{it['id']}",
            "source": "resaleh",
            "site_id": it["id"],
            "masaleh_numbers": it["masaleh_numbers"],
            "number_source": it["number_source"],
            "title": it["title"],
            "text": it["text"],
            "section": {"chapter": info["path"][0], "path": info["path"], "path_ids": info["path_ids"]},
            "url": it["url"],
            "duplicate_of": f"R-{it['duplicate_of']}" if it.get("duplicate_of") else None,
            "audience": audience(rule["age"], gender),
            "level": rule["level"],
            "classification": {"rule_node": rule_node, "gender_by_keyword": by_kw, "reviewed": False},
        })
    return out


def build_estefta(raw, fidx, R, resaleh_by_num):
    overrides = R.get("estefta_item_overrides", {})
    out = []
    for it in raw["items"]:
        cats = []
        for c in it["categories"]:
            info = fidx.get(c["id"])
            cats.append({
                "id": c["id"],
                "name": c["name"],
                "path": info["path"] if info else c["path"],
                "path_ids": info["path_ids"] if info else [c["id"]],
            })
        node_ids = [c["id"] for c in cats] or it.get("listed_in", [])
        if str(it["id"]) in overrides:
            rule, rule_node = overrides[str(it["id"])], f"item:{it['id']}"
        else:
            cands = [rule_for(n, fidx, R["estefta"], R["default"]) for n in node_ids] or [(R["default"], None)]
            rule, rule_node = best_rule(cands)
        gender, by_kw = apply_keywords(rule, it["title"] + " " + it["question"], R["keyword_gender"])

        same = []
        if it["kind"] == "resaleh_masaleh":
            nums = [int(n.translate(FA_DIGITS)) for n in MASALEH_RE.findall(it["question"])]
            same = sorted({u for n in nums for u in resaleh_by_num.get(n, [])})

        primary = cats[0]["path"] if cats else []
        out.append({
            "uid": f"E-{it['id']}",
            "source": "estefta",
            "site_id": it["id"],
            "kind": it["kind"],
            "title": it["title"],
            "question": it["question"],
            "answer": it["answer"],
            "section": {"chapter": primary[0] if primary else None, "path": primary,
                        "path_ids": cats[0]["path_ids"] if cats else []},
            "categories": cats,
            "url": it["url"],
            "same_as_resaleh": same,
            "audience": audience(rule["age"], gender),
            "level": rule["level"],
            "classification": {"rule_node": rule_node, "gender_by_keyword": by_kw, "reviewed": False},
        })
    return out


def tree_export(tree):
    def strip(n):
        return {"id": n["id"], "name": n["text"].strip(), "children": [strip(c) for c in n["children"]]}
    return [strip(n) for n in tree]


def write_sqlite(resaleh, estefta, taxonomy, path):
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE items (
        uid TEXT PRIMARY KEY, source TEXT, site_id INTEGER, kind TEXT,
        masaleh_numbers TEXT, title TEXT, question TEXT, body TEXT,
        chapter TEXT, section_path TEXT, url TEXT, duplicate_of TEXT, same_as_resaleh TEXT,
        age TEXT, gender TEXT, audience TEXT, level TEXT, rule_node TEXT, reviewed INTEGER
    );
    CREATE TABLE item_categories (uid TEXT, category_id INTEGER, category_name TEXT, category_path TEXT);
    CREATE TABLE masaleh_numbers (uid TEXT, number INTEGER);
    CREATE INDEX ix_items_aud ON items(audience, level);
    CREATE INDEX ix_items_chapter ON items(chapter);
    CREATE INDEX ix_num ON masaleh_numbers(number);
    CREATE INDEX ix_cat ON item_categories(category_id);
    CREATE VIRTUAL TABLE items_fts USING fts5(uid UNINDEXED, title, question, body);
    """)
    rows, cats, nums, fts = [], [], [], []
    for it in resaleh + estefta:
        body = it.get("text") or it.get("answer") or ""
        rows.append((
            it["uid"], it["source"], it["site_id"], it.get("kind", "masaleh"),
            json.dumps(it.get("masaleh_numbers", []), ensure_ascii=False), it["title"], it.get("question"), body,
            it["section"]["chapter"], " > ".join(it["section"]["path"]), it["url"], it.get("duplicate_of"),
            json.dumps(it.get("same_as_resaleh", []), ensure_ascii=False),
            it["audience"]["age"], it["audience"]["gender"], it["audience"]["code"], it["level"],
            str(it["classification"]["rule_node"]), int(it["classification"]["reviewed"]),
        ))
        for c in it.get("categories", []):
            cats.append((it["uid"], c["id"], c["name"], " > ".join(c["path"])))
        for n in it.get("masaleh_numbers", []):
            nums.append((it["uid"], n))
        fts.append((it["uid"], it["title"], it.get("question") or "", body))
    con.executemany("INSERT INTO items VALUES (" + ",".join("?" * 19) + ")", rows)
    con.executemany("INSERT INTO item_categories VALUES (?,?,?,?)", cats)
    con.executemany("INSERT INTO masaleh_numbers VALUES (?,?)", nums)
    con.executemany("INSERT INTO items_fts VALUES (?,?,?,?)", fts)
    con.executemany("INSERT INTO meta VALUES (?,?)", [
        ("taxonomy", json.dumps(taxonomy["codes"], ensure_ascii=False)),
        ("source_note", taxonomy["source_note"]),
        ("generated_at", taxonomy["generated_at"]),
    ])
    con.commit()
    con.close()


def main():
    R = load("classification_rules.json")
    ahkam, estefta_raw = load("ahkam_raw.json"), load("estefta_raw.json")
    tree, fiqh = load("tree.json"), load("fiqh_tree.json")
    tidx, fidx = index_tree(tree), index_tree(fiqh)
    DB.mkdir(exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    resaleh = build_resaleh(ahkam, tidx, R)
    by_num = {}
    for it in resaleh:
        if not it["duplicate_of"]:
            for n in it["masaleh_numbers"]:
                by_num.setdefault(n, []).append(it["uid"])
    estefta = build_estefta(estefta_raw, fidx, R, by_num)

    note = "متن عین سایت makarem.ir؛ استفاده از مطالب با ذکر منبع بلامانع است. برچسب مخاطب و سطح پیشنهادی است و بازبینی نشده."
    taxonomy = {
        "generated_at": now,
        "source_note": note,
        "codes": {k: v for k, v in R["_codes"].items()},
        "audience_codes": {
            "teen_male": "نوجوان پسر", "teen_female": "نوجوان دختر", "teen_all": "نوجوان (مشترک)",
            "adult_male": "بزرگسال مرد", "adult_female": "بزرگسال زن", "adult_all": "بزرگسال (مشترک)",
        },
        "usage_note": "نسخه پسرانه: age=teen و gender در (male, all). نسخه دخترانه: age=teen و gender در (female, all).",
        "resaleh_tree": tree_export(tree),
        "estefta_tree": tree_export(fiqh),
    }

    def dump(name, obj):
        (DB / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")

    dump("resaleh.json", {"generated_at": now, "source_note": note, "count": len(resaleh), "items": resaleh})
    dump("estefta.json", {"generated_at": now, "source_note": note, "count": len(estefta), "items": estefta})
    dump("taxonomy.json", taxonomy)
    write_sqlite(resaleh, estefta, taxonomy, DB / "ahkam.sqlite")

    # گزارش
    lines = [f"زمان: {now}", ""]
    for name, items in (("رساله", resaleh), ("استفتائات", estefta)):
        live = [i for i in items if not i.get("duplicate_of")]
        lines.append(f"== {name}: {len(items)} مورد ({len(live)} غیرتکراری) ==")
        c = Counter((i["audience"]["code"], i["level"]) for i in live)
        for aud in taxonomy["audience_codes"]:
            row = [f"{lvl}={c[(aud, lvl)]}" for lvl in ("essential", "important", "useful", "reference") if c[(aud, lvl)]]
            if row:
                lines.append(f"  {aud:13} " + "  ".join(row))
        kw = sum(1 for i in live if i["classification"]["gender_by_keyword"])
        lines.append(f"  جنسیت از روی کلمات کلیدی: {kw}")
        lines.append("")
    boys = [i for i in resaleh + estefta if not i.get("duplicate_of") and i["audience"]["age"] == "teen" and i["audience"]["gender"] in ("male", "all")]
    girls = [i for i in resaleh + estefta if not i.get("duplicate_of") and i["audience"]["age"] == "teen" and i["audience"]["gender"] in ("female", "all")]
    for label, grp in (("نسخه پسرانه", boys), ("نسخه دخترانه", girls)):
        c = Counter(i["level"] for i in grp)
        lines.append(f"{label}: {len(grp)} مورد — ضروری {c['essential']}، مهم {c['important']}، لازم {c['useful']}")
    linked = sum(1 for i in estefta if i["same_as_resaleh"])
    lines.append(f"\nاستفتائاتی که همان مسئله رساله‌اند و پیوند خوردند: {linked} از {sum(1 for i in estefta if i['kind']=='resaleh_masaleh')}")
    (DB / "build_report.txt").write_text("\n".join(lines), encoding="utf-8")
    print("done")


if __name__ == "__main__":
    main()
