(function () {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
    });
  }
  var standalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone;
  if (standalone) return;

  var deferred = null;
  var btn = document.createElement('button');
  btn.id = 'pwaInstallBtn';
  btn.className = 'no-print';
  btn.type = 'button';
  btn.innerHTML = '<span style="font-size:15px">⬇</span> تثبيت التطبيق';
  btn.style.cssText = 'display:none;position:fixed;bottom:16px;left:16px;z-index:9999;background:linear-gradient(90deg,#f59e0b,#ca8a04);color:#020617;font-family:Cairo,sans-serif;font-weight:900;font-size:12px;padding:10px 16px;border:0;border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.45);cursor:pointer;align-items:center;gap:6px';
  document.addEventListener('DOMContentLoaded', function () { document.body.appendChild(btn); });

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    deferred = e;
    btn.style.display = 'flex';
  });
  btn.addEventListener('click', function () {
    if (deferred) {
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; btn.style.display = 'none'; });
    } else {
      alert('لتثبيت التطبيق على آيفون: اضغط زر المشاركة ثم "إضافة إلى الشاشة الرئيسية".');
    }
  });
  window.addEventListener('appinstalled', function () { btn.style.display = 'none'; });

  // آيفون/سفاري لا يدعم beforeinstallprompt: نعرض الزر مع شرح الخطوات
  var ua = navigator.userAgent;
  var isIOS = /iphone|ipad|ipod/i.test(ua) && !window.MSStream;
  if (isIOS) {
    document.addEventListener('DOMContentLoaded', function () { btn.style.display = 'flex'; });
  }
})();
