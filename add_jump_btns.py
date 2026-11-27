"""聊天页加一键到顶 / 到底。"""
import pathlib

p = pathlib.Path(r"C:\py\Tidal_Echo-main\web\index.html")
s = p.read_text(encoding="utf-8")

if "__jumpBtns" in s:
    print("已经加过了")
else:
    BIND = r'''
/* 一键到顶 / 到底 */
(function(){
  if (typeof scrollEl === "undefined" || !scrollEl) return;
  var wrap = document.createElement("div");
  wrap.id = "__jumpBtns";
  wrap.style.cssText = [
    "position:fixed","right:14px","bottom:calc(96px + env(safe-area-inset-bottom,0px))",
    "display:flex","flex-direction:column","gap:10px","z-index:30",
    "opacity:0","pointer-events:none","transition:opacity .22s ease"
  ].join(";");

  function mkBtn(label, title){
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    b.title = title;
    b.style.cssText = [
      "width:36px","height:36px","border-radius:50%",
      "border:1px solid rgba(127,127,127,.28)",
      "background:rgba(127,127,127,.14)","color:inherit",
      "font-size:14px","line-height:1","cursor:pointer",
      "backdrop-filter:blur(6px)","-webkit-backdrop-filter:blur(6px)",
      "display:inline-flex","align-items:center","justify-content:center",
      "transition:opacity .2s ease"
    ].join(";");
    return b;
  }

  var top = mkBtn("↑", "回到最上面");
  var bottom = mkBtn("↓", "跳到最下面");
  wrap.appendChild(top);
  wrap.appendChild(bottom);
  document.body.appendChild(wrap);

  function maxScroll(){ return Math.max(0, scrollEl.scrollHeight - scrollEl.clientHeight); }

  var hideTimer = null;
  function poke(){
    wrap.style.opacity = "1";
    wrap.style.pointerEvents = "auto";
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(function(){
      wrap.style.opacity = "0";
      wrap.style.pointerEvents = "none";
    }, 1400);
  }

  function sync(){
    var y = scrollEl.scrollTop, m = maxScroll();
    top.style.display = y > 240 ? "inline-flex" : "none";
    bottom.style.display = (m - y) > 240 ? "inline-flex" : "none";
  }

  scrollEl.addEventListener("scroll", function(){ sync(); poke(); }, { passive:true });
  sync();

  top.onclick = function(){ scrollEl.scrollTo({ top:0, behavior:"smooth" }); };
  bottom.onclick = function(){ scrollEl.scrollTo({ top: maxScroll(), behavior:"smooth" }); };
})();
'''
    j = s.rfind("</script>")
    if j == -1:
        print("没找到 </script>")
    else:
        s = s[:j] + BIND + "\n" + s[j:]
        p.write_text(s, encoding="utf-8")
        print("加好了：滚动时右下角出现 ↑ ↓")
