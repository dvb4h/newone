/* استوديو النماذج: إضافة نموذج جديد وتعديل النموذج الحالي بالذكاء الاصطناعي (للأدمن فقط) */
(function () {
  const C = window.KASHF; if (!C || !C.admin) return;
  const $ = (s, r = document) => r.querySelector(s);
  const css = document.createElement("style");
  css.textContent = `
  #aiFab{position:fixed;left:18px;bottom:18px;z-index:850;height:44px;padding:0 16px;border-radius:999px;border:1px solid var(--gold);background:linear-gradient(180deg,#e2b764,#c8963c);color:#1b1407;font:700 13.5px inherit;font-family:inherit;display:flex;align-items:center;gap:8px;cursor:pointer;box-shadow:0 10px 30px -8px rgba(212,165,78,.55)}
  #aiFab:hover{filter:brightness(1.07)}
  .aiP,.aiM{position:fixed;z-index:950;background:#0e1014;color:var(--text,#eee);border:1px solid var(--line2,#333);border-radius:18px;box-shadow:0 30px 80px -20px rgba(0,0,0,.85);font-family:inherit;display:none}
  .aiP.on,.aiM.on{display:block;animation:aiIn .2s ease-out}
  @keyframes aiIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
  .aiP{left:18px;bottom:72px;width:min(430px,calc(100vw - 36px));padding:16px}
  .aiM{top:50%;left:50%;transform:translate(-50%,-50%);width:min(520px,calc(100vw - 32px));padding:20px}
  .aiM.on{animation:none}
  .aiBg{position:fixed;inset:0;z-index:940;background:rgba(0,0,0,.6);display:none}.aiBg.on{display:block}
  .aiP h4,.aiM h4{margin:0 0 4px;font-size:15px;color:var(--gold2,#f1cd85)}
  .aiP p,.aiM p{margin:0 0 10px;font-size:12.5px;color:var(--muted,#999);line-height:1.6}
  .aiP textarea,.aiM textarea,.aiM input[type=text]{width:100%;box-sizing:border-box;border-radius:10px;border:1px solid var(--line2,#333);background:rgba(0,0,0,.35);color:inherit;font:inherit;font-size:13.5px;padding:10px 12px;resize:vertical}
  .aiP textarea{min-height:110px}.aiM textarea{min-height:100px;margin-top:8px}.aiM input[type=text]{height:40px}
  .aiP textarea:focus,.aiM textarea:focus,.aiM input:focus{outline:0;border-color:var(--gold,#d4a54e)}
  .aiRow{display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap}
  .aiRow .sp{flex:1}
  .aiB{height:36px;padding:0 14px;border-radius:10px;border:1px solid var(--line2,#333);background:transparent;color:inherit;font:inherit;font-size:13px;cursor:pointer}
  .aiB:hover{border-color:var(--gold,#d4a54e);color:var(--gold2,#f1cd85)}
  .aiB.go{background:linear-gradient(180deg,#e2b764,#c8963c);border-color:#e7c27a;color:#1b1407;font-weight:700}
  .aiB[disabled]{opacity:.5;pointer-events:none}
  .aiSt{margin-top:10px;font-size:12.5px;line-height:1.6;color:var(--text,#eee)}
  .aiSt.err{color:#ff8b7d}.aiSt.ok{color:#41cf8f}
  .aiSt .spin{display:inline-block;width:12px;height:12px;border:2px solid var(--gold,#d4a54e);border-top-color:transparent;border-radius:50%;animation:aiSp .8s linear infinite;vertical-align:-2px;margin-inline-end:6px}
  @keyframes aiSp{to{transform:rotate(360deg)}}
  .aiTh{max-height:90px;border-radius:8px;border:1px solid var(--line2,#333);display:none}
  .aiNote{font-size:11.5px;color:#f1cd85;background:rgba(212,165,78,.1);border-radius:8px;padding:6px 10px;margin-bottom:10px}
  @media print{#aiFab,.aiP,.aiM,.aiBg{display:none!important}}`;
  document.head.appendChild(css);

  const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF": C.csrf }, body: JSON.stringify(body || {}) })
    .then(async r => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || "تعذّر تنفيذ الطلب (" + r.status + ")"); return j; });
  const getJ = url => fetch(url).then(r => r.json());
  function shrink(file) {
    return new Promise((res, rej) => {
      const img = new Image(), u = URL.createObjectURL(file);
      img.onload = () => { const k = Math.min(1, 1700 / Math.max(img.width, img.height)), c = document.createElement("canvas");
        c.width = Math.round(img.width * k); c.height = Math.round(img.height * k); c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(u); res(c.toDataURL("image/jpeg", .85)); };
      img.onerror = () => rej(new Error("تعذّر قراءة الصورة")); img.src = u;
    });
  }
  async function poll(jid, st, done) {
    const t0 = Date.now();
    for (;;) {
      await new Promise(r => setTimeout(r, 2200));
      let j; try { j = await getJ("/api/ai/jobs/" + jid); } catch (e) { continue; }
      if (j.status === "done") { st.className = "aiSt ok"; st.textContent = "تم: " + j.message; return done(true); }
      if (j.status === "error") { st.className = "aiSt err"; st.textContent = j.message; return done(false); }
      if (Date.now() - t0 > 330000) { st.className = "aiSt err"; st.textContent = "استغرق الطلب وقتاً طويلاً. حدّث الصفحة وتحقق من النتيجة."; return done(false); }
    }
  }
  function picker(box) {
    const fi = document.createElement("input"); fi.type = "file"; fi.accept = "image/*"; fi.hidden = true;
    const th = document.createElement("img"); th.className = "aiTh";
    const o = { data: "", btn: null, fi, th };
    fi.onchange = async () => { const f = fi.files[0]; if (!f) return; try { o.data = await shrink(f); th.src = o.data; th.style.display = "block"; o.btn.textContent = "تغيير الصورة"; } catch (e) { alert(e.message); } };
    return o;
  }
  const bg = document.createElement("div"); bg.className = "aiBg"; document.body.appendChild(bg);
  const noKey = C.aiOn ? "" : `<div class="aiNote">مفتاح الذكاء الاصطناعي غير مضبوط بعد: أضِف المتغير <b>ANTHROPIC_API_KEY</b> في إعدادات الخدمة على Render ثم أعد النشر.</div>`;

  /* ---- لوحة تعديل النموذج الحالي ---- */
  const fab = document.createElement("button"); fab.id = "aiFab"; fab.type = "button"; fab.innerHTML = "✨ <span>تعديل بالذكاء الاصطناعي</span>";
  const P = document.createElement("div"); P.className = "aiP";
  P.innerHTML = `<h4>تعديل هذا النموذج: ${C.name}</h4><p>اكتب ما تريد تغييره (إضافة حقل، تغيير ترتيب أو شكل، حذف خانة…) أو ارفع صورة استمارة لمطابقتها.</p>${noKey}
    <textarea id="aiTx" placeholder="مثال: أضف حقل «رقم السند» تحت رقم البيان، وغيّر عنوان الورقة إلى «كشف مركبة»"></textarea>
    <div class="aiRow"><button type="button" class="aiB" id="aiImg">إرفاق صورة</button><span class="sp"></span><button type="button" class="aiB go" id="aiGo">تنفيذ التعديل</button></div>
    <div class="aiRow"><img class="aiTh" id="aiTh"></div><div class="aiSt" id="aiSt"></div>
    <div class="aiRow" style="border-top:1px solid var(--line2,#333);padding-top:10px"><button type="button" class="aiB" id="aiUn">تراجع عن آخر تعديل</button><button type="button" class="aiB" id="aiRs" hidden>استرجاع النموذج الأصلي</button><button type="button" class="aiB" id="aiDel" hidden style="color:#ff8b7d">حذف النموذج</button></div>`;
  document.body.append(fab, P);
  const pk = picker(P); pk.th = $("#aiTh", P); pk.btn = $("#aiImg", P); P.appendChild(pk.fi);
  pk.fi.onchange = async () => { const f = pk.fi.files[0]; if (!f) return; try { pk.data = await shrink(f); pk.th.src = pk.data; pk.th.style.display = "block"; pk.btn.textContent = "تغيير الصورة"; } catch (e) { alert(e.message); } };
  pk.btn.onclick = () => pk.fi.click();
  const isCustom = /^c\d+$/.test(C.fkey);
  if (isCustom) $("#aiDel", P).hidden = false; else $("#aiRs", P).hidden = false;
  fab.onclick = () => { P.classList.toggle("on"); if (P.classList.contains("on")) $("#aiTx", P).focus(); };
  document.addEventListener("keydown", e => { if (e.key === "Escape") { P.classList.remove("on"); closeM(); } });
  $("#aiGo", P).onclick = async () => {
    const st = $("#aiSt", P), b = $("#aiGo", P), tx = $("#aiTx", P).value.trim();
    if (!tx && !pk.data) { st.className = "aiSt err"; st.textContent = "اكتب التعديل أو أرفق صورة."; return; }
    b.disabled = true; st.className = "aiSt"; st.innerHTML = '<span class="spin"></span>جارٍ التعديل… قد يستغرق 1–3 دقائق.';
    try { const j = await post("/api/forms/" + C.fkey + "/ai", { instruction: tx, image: pk.data });
      poll(j.job, st, ok => { b.disabled = false; if (ok) setTimeout(() => location.reload(), 1200); });
    } catch (e) { b.disabled = false; st.className = "aiSt err"; st.textContent = e.message; }
  };
  $("#aiUn", P).onclick = async () => { const st = $("#aiSt", P); try { await post("/api/forms/" + C.fkey + "/undo"); location.reload(); } catch (e) { st.className = "aiSt err"; st.textContent = e.message; } };
  $("#aiRs", P).onclick = async () => { if (confirm("استرجاع النموذج الأصلي ومسح كل التعديلات عليه؟")) { await post("/api/forms/" + C.fkey + "/reset"); location.reload(); } };
  $("#aiDel", P).onclick = async () => { if (confirm("حذف هذا النموذج نهائياً؟ الأوراق المحفوظة منه ستبقى لكن لن تُفتح.")) { await post("/api/forms/" + C.fkey + "/delete"); location.href = "/"; } };

  /* ---- نموذج جديد ---- */
  const M = document.createElement("div"); M.className = "aiM";
  M.innerHTML = `<h4>نموذج جديد</h4><p>يُنشأ بنفس مزايا نموذج 4 (قائمة الشواصي، إكسل، معاينة، ختم). صِف شكله أو ارفع صورة استمارة وسيُبنى عليها بالذكاء الاصطناعي.</p>${noKey}
    <input type="text" id="mnName" placeholder="اسم النموذج، مثال: استمارة كشف نموذج 5">
    <textarea id="mnTx" placeholder="وصف اختياري: الحقول المطلوبة وترتيبها وشكل الجدول…"></textarea>
    <div class="aiRow"><button type="button" class="aiB" id="mnImg">إرفاق صورة الاستمارة</button><img class="aiTh" id="mnTh"><span class="sp"></span><button type="button" class="aiB" id="mnX">إلغاء</button><button type="button" class="aiB go" id="mnGo">إنشاء</button></div>
    <div class="aiSt" id="mnSt"></div>`;
  document.body.appendChild(M);
  const pm = picker(M); pm.th = $("#mnTh", M); pm.btn = $("#mnImg", M); M.appendChild(pm.fi);
  pm.fi.onchange = async () => { const f = pm.fi.files[0]; if (!f) return; try { pm.data = await shrink(f); pm.th.src = pm.data; pm.th.style.display = "block"; pm.btn.textContent = "تغيير الصورة"; } catch (e) { alert(e.message); } };
  pm.btn.onclick = () => pm.fi.click();
  const openM = () => { M.classList.add("on"); bg.classList.add("on"); $("#mnName", M).focus(); };
  function closeM() { M.classList.remove("on"); bg.classList.remove("on"); }
  bg.onclick = closeM; $("#mnX", M).onclick = closeM;
  document.addEventListener("click", e => { const t = e.target.closest && e.target.closest("#fmNew"); if (t) { e.preventDefault(); openM(); } });
  $("#mnGo", M).onclick = async () => {
    const st = $("#mnSt", M), b = $("#mnGo", M), name = $("#mnName", M).value.trim();
    if (!name) { st.className = "aiSt err"; st.textContent = "اكتب اسم النموذج."; return; }
    b.disabled = true; st.className = "aiSt"; st.innerHTML = '<span class="spin"></span>جارٍ الإنشاء…';
    try { const j = await post("/api/forms/new", { name, instruction: $("#mnTx", M).value.trim(), image: pm.data });
      if (!j.job) { location.href = j.path; return; }
      st.innerHTML = '<span class="spin"></span>الذكاء الاصطناعي يبني النموذج… قد يستغرق 1–3 دقائق.';
      poll(j.job, st, () => { setTimeout(() => (location.href = j.path), 1000); });
    } catch (e) { b.disabled = false; st.className = "aiSt err"; st.textContent = e.message; }
  };
})();
