// Service worker بسيط: لا يخزّن صفحات أو بيانات المستخدم (حفاظاً على الخصوصية والاشتراكات)
// دوره تفعيل خاصية التثبيت وعرض صفحة بسيطة عند انقطاع الإنترنت.
const OFFLINE_HTML = `<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>لا يوجد اتصال</title></head><body style="font-family:sans-serif;background:#020617;color:#e2e8f0;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;text-align:center"><div><h2 style="color:#fbbf24">لا يوجد اتصال بالإنترنت</h2><p>تحقق من الاتصال ثم أعد المحاولة.</p><button onclick="location.reload()" style="background:#eab308;border:0;padding:10px 24px;border-radius:12px;font-weight:bold;cursor:pointer">إعادة المحاولة</button></div></body></html>`;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  if (event.request.mode === 'navigate') {
    event.respondWith(fetch(event.request).catch(() =>
      new Response(OFFLINE_HTML, { headers: { 'Content-Type': 'text/html; charset=utf-8' } })));
  }
});
