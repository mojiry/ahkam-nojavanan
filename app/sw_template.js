/* سرویس‌ورکر «احکام نوجوانان» — ساخته‌شده با scraper/build_app.py از app/sw_template.js
   - همه فایل‌های برنامه هنگام نصب ذخیره می‌شوند تا بدون اینترنت کار کند.
   - فایل‌های بزرگ (داده و تصویر) هَش محتوا در نامشان دارند؛ اگر در نسخه قبلی بوده‌اند
     از همان‌جا برداشته می‌شوند و دوباره بارگیری نمی‌شوند.
   - ویدئوها و تصویرهای سایت‌های دیگر ذخیره نمی‌شوند. */
const VERSION = "__VERSION__";
const CACHE = "ahkam-" + VERSION;
const CORE = __CORE__;
const IMMUTABLE = __IMMUTABLE__;

self.addEventListener("install", e => {
  e.waitUntil((async () => {
    const c = await caches.open(CACHE);
    await c.addAll(CORE.map(u => new Request(u, { cache: "reload" })));
    for (const u of IMMUTABLE) {
      const old = await caches.match(u);
      if (old) await c.put(u, old);
      else await c.add(new Request(u, { cache: "reload" }));
    }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", e => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith("ahkam-") && k !== CACHE) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET" || new URL(req.url).origin !== location.origin) return;
  e.respondWith((async () => {
    const c = await caches.open(CACHE);
    if (req.mode === "navigate") return (await c.match("index.html")) || fetch(req);
    return (await c.match(req, { ignoreSearch: true })) || fetch(req);
  })());
});
