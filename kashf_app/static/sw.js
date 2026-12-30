/* عامل الخدمة: تخزين الأيقونات والسكربتات الثابتة، وصفحة بديلة عند انقطاع الإنترنت. الصفحات نفسها تُجلب من الشبكة دائماً (محتواها مرتبط بالحساب). */
const V = "kashf-v1", STATIC = ["/static/icons/icon-192.png", "/static/icons/icon-512.png"];
const OFFLINE = '<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>لا يوجد اتصال</title><body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#08090b;color:#eceef1;font-family:Tahoma,sans-serif;text-align:center;padding:16px"><div><div style="font-size:42px;color:#f1cd85">ك</div><p>لا يوجد اتصال بالإنترنت.<br>تحقق من الشبكة ثم أعد المحاولة.</p><button onclick="location.reload()" style="padding:10px 22px;border-radius:10px;border:1px solid #d4a54e;background:#1c1810;color:#f1cd85;font:inherit">إعادة المحاولة</button></div></body></html>';
self.addEventListener("install", e => { e.waitUntil(caches.open(V).then(c => c.addAll(STATIC)).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== V).map(x => caches.delete(x)))).then(() => self.clients.claim())); });
self.addEventListener("fetch", e => {
  const r = e.request; if (r.method !== "GET") return;
  const u = new URL(r.url); if (u.origin !== location.origin) return;
  if (r.mode === "navigate") { e.respondWith(fetch(r).catch(() => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } }))); return; }
  if (u.pathname.startsWith("/static/icons/")) e.respondWith(caches.match(r).then(m => m || fetch(r)));
});
