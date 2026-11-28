/* 粘贴/选图先进待发区，打完字再一起发。
   靠捕获阶段抢先接管 paste、clipInput.change、发送键和回车，原来的“粘上就发”会被拦掉。 */
(function () {
  var MAX = 10 * 1024 * 1024;
  var pend = [];

  function isImg(f) {
    return /^image\//.test(f.type || "") || /\.(jpe?g|png|gif|webp|heic|heif|bmp)$/i.test(f.name || "");
  }

  function bar() {
    var el = document.getElementById("__pend");
    if (!el) {
      el = document.createElement("div");
      el.id = "__pend";
      el.style.cssText = "position:fixed;left:0;right:0;margin:0 auto;" +
        "width:min(100vw, 941px);z-index:99;display:none;gap:8px;flex-wrap:nowrap;" +
        "padding:0 var(--side-pad, 16px) 8px;overflow-x:auto;overflow-y:hidden;" +
        "justify-content:flex-start;align-items:flex-end;" +
        "bottom:calc(clamp(42px, 5.5vw, 56px) + clamp(10px, 1.6vw, 18px) + env(safe-area-inset-bottom) + 6px)";
      document.body.appendChild(el);
    }
    return el;
  }

  function paint() {
    var el = bar();
    el.innerHTML = "";
    pend.forEach(function (p, i) {
      var c = document.createElement("div");
      c.style.cssText = "position:relative;flex:0 0 auto;width:56px;height:56px;border-radius:12px;" +
        "overflow:hidden;background:rgba(127,127,127,.18)";
      if (p.kind === "image") {
        var im = document.createElement("img");
        im.src = p.localUrl;
        im.style.cssText = "width:100%;height:100%;object-fit:cover;display:block";
        c.appendChild(im);
      } else {
        var t = document.createElement("div");
        t.textContent = String(p.name || "文件").slice(0, 14);
        t.style.cssText = "font-size:10px;line-height:1.3;padding:6px;word-break:break-all";
        c.appendChild(t);
      }
      var x = document.createElement("button");
      x.type = "button";
      x.textContent = "×";
      x.style.cssText = "position:absolute;top:0;right:0;width:18px;height:18px;border:0;" +
        "border-radius:0 0 0 8px;background:rgba(0,0,0,.55);color:#fff;font-size:12px;" +
        "line-height:1;cursor:pointer;padding:0";
      x.addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        pend.splice(i, 1);
        paint();
      });
      c.appendChild(x);
      el.appendChild(c);
    });
    el.style.display = pend.length ? "flex" : "none";
  }

  function add(files) {
    Array.prototype.forEach.call(files || [], function (f) {
      if (f.size > MAX) { showToast("文件超过 10MB，发不了"); return; }
      var im = isImg(f);
      pend.push({
        file: f,
        kind: im ? "image" : "file",
        name: f.name || (im ? "image" : "file"),
        localUrl: im ? URL.createObjectURL(f) : ""
      });
    });
    paint();
  }

  /* 1. 粘贴：捕获阶段接住，再拦住原来那段“粘完就发”的监听 */
  document.addEventListener("paste", function (e) {
    var items = (e.clipboardData && e.clipboardData.items) || [];
    var pics = [];
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (it.kind === "file" && it.type && it.type.indexOf("image/") === 0) {
        var f = it.getAsFile();
        if (f) pics.push(f);
      }
    }
    if (!pics.length) return;
    e.preventDefault();
    e.stopPropagation();
    add(pics);
  }, true);

  /* 2. 回形针选文件：同样先挂着，不直接发 */
  document.addEventListener("change", function (e) {
    var el = e.target;
    if (!el || el.id !== "clipInput") return;
    var fs = Array.prototype.slice.call(el.files || []);
    el.value = "";
    if (!fs.length) return;
    e.stopPropagation();
    add(fs);
  }, true);

  /* 3. 带着附件一起发 */
  async function sendAll(text) {
    var atts = [];
    for (var i = 0; i < pend.length; i++) {
      var p = pend[i];
      var blob = p.file, name = p.name, mime = p.file.type || "", w = 0, h = 0;
      if (p.kind === "image") {
        try {
          var c = await imageToJpeg(p.file);
          if (c) { blob = c.blob; name = c.name; mime = "image/jpeg"; w = c.width || 0; h = c.height || 0; }
        } catch (_) {}
      }
      var up = await apiUpload(blob, name, mime);
      if (p.localUrl && up && up.url) localPreview.set(up.url, p.localUrl);
      atts.push({ url: up.url, name: up.name, size: up.size, mime: up.mime, kind: up.kind, width: w, height: h });
    }
    pend = [];
    paint();

    var ts = Date.now();
    var tempKey = "pending-" + (++optimisticSeq);
    var sid = effectiveApiSession();
    var meta = { attachments: atts };
    if (sid) meta.api_session = sid;
    var opt = {
      id: tempKey, ts: new Date(ts).toISOString(), from: "human",
      kind: "user", text: text, meta: meta, status: "sending"
    };
    seen.add(tempKey);
    setMessage(opt, { render: false, cache: false });
    rememberPendingOutgoing(tempKey, text, ts);
    freshKeys.add(tempKey);
    playSendSound();
    scheduleRender({ stickToBottom: true });

    try {
      var r = await apiSend(text, atts);
      confirmOptimistic(tempKey, msgKey(r.id), {
        id: r.id, ts: opt.ts, from: "human", kind: "user", text: text, meta: meta, status: "sent"
      });
    } catch (err) {
      if (String(err.message) === "401") return;
      setMessage({ ...opt, status: "failed" });
    }
  }

  function take(text) {
    inputEl.value = "";
    inputEl.style.height = "auto";
    sendBtn.classList.remove("hidden");
    micBtn.classList.add("hidden");
    sendAll(text);
  }

  /* 4. 发送键 / 回车：有挂着的附件时才接管 */
  document.addEventListener("click", function (e) {
    var b = e.target && e.target.closest ? e.target.closest("#sendBtn") : null;
    if (!b || !pend.length) return;
    e.preventDefault();
    e.stopPropagation();
    take(inputEl.value.trim());
  }, true);

  document.addEventListener("keydown", function (e) {
    if (!pend.length || e.target !== inputEl) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      e.stopPropagation();
      take(inputEl.value.trim());
    }
  }, true);
})();
