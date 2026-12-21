#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯代码登录 Vae+ —— 用 ruyijs（Firefox SpiderMonkey + Necko），不用 Chrome/无头浏览器。

ruyijs 是一个 Python 包：真实的 Firefox JS 引擎 + 网络栈，但没有渲染窗口/界面。
流程与 tc_login.py 一样，只是把 headless Chrome + CDP 换成了 ruyijs 的 Context：

  1. Context.load_page() 加载本地 HTML（<script src=TCaptcha.js>）
  2. ctx.eval() 里 new TencentCaptcha(appid, cb).show()
  3. 验证码 iframe 的 DOM 从 host eval 可直接读（ruyijs 特权）：
       document.querySelector('iframe').contentDocument
     → #slideBg / #slideBlock 的 src（hycdn 原图 URL）
  4. 在页面上下文里 fetch(src).arrayBuffer() → btoa → Python（跟 Chrome 版取图一样）
  5. ddddocr slide_match(block, bg, simple_target=False) → target_x → dx
  6. ctx.dispatch_input('mousedown'/'mousemove'/'mouseup', target=thumb元素, clientX/Y…)
      —— ruyijs 的“可信输入”事件，直接发给验证码 iframe 里的把手
  7. 回调 window.__tc_res → {ret:0, ticket, randstr}
  8. 用 ticket/randstr 调 /USER/loginVsPass.json → JSESSID → state.json → getRecord 验证

环境上的坑（脚本已处理）：
  * ruyijs 的 Necko 网络用子进程 `python -I -B -m ruyijs_necko.oneshot` 启动，
    `-I` 会让它忽略 PYTHONPATH → 找不到 ruyijs_necko。
    解决：写一个 wrapper 脚本（RUYIJS_NECKO_PYTHON）去掉 -I/-B 再 exec，
    并在 PYTHONPATH 里放 vendor。
  * 所以必须先设置 os.environ 的 PYTHONPATH / RUYIJS_NECKO_PYTHON 再创建 Context。

用法:
    python3 ruyi_login.py
    python3 ruyi_login.py --keep-going   # 出错也把 state.json 当前 cookie 打印一下
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import shlex
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"
STATE = HERE / "state.json"
LOGDIR = HERE / "logs"
APPID = "2098216795"
TC_URL = "https://turing.captcha.qcloud.com/"
WRAPPER = VENDOR / "ruyijs_necko_python.sh"

sys.path.insert(0, str(VENDOR))


def setup_necko():
    """让 ruyijs 的 Necko 子进程能 import ruyijs_necko。

    - Linux: wheel 自带 _runtime/vendor/necko-derived/python/bin/python3（其中才有 ruyijs_necko），
      直接把 RUYIJS_NECKO_PYTHON 指到它（Ubuntu 26.04 实测必须，否则 No module named ruyijs_necko）
    - macOS: 用下面的 wrapper 去掉 -I/-B + PYTHONPATH 指到 vendor（pip --target 装的）
    """
    os.environ["PYTHONPATH"] = str(VENDOR) + (
        os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")

    if sys.platform.startswith("linux"):
        try:
            import importlib.util
            spec = importlib.util.find_spec("ruyijs")
            if spec and spec.origin:
                base = Path(spec.origin).parent
                d = base / "_runtime" / "vendor" / "necko-derived" / "python" / "bin"
                cands = [c for c in sorted(d.glob("python3*"))
                         if c.is_file() and not c.name.endswith("._pth")]
                if cands:
                    os.environ["RUYIJS_NECKO_PYTHON"] = str(cands[0])
                    return
        except Exception:
            pass

    body = (
        "#!/bin/bash\n"
        "# ruyijs 启动 Necko: python -I -B -m ruyijs_necko.oneshot ...\n"
        "# -I 忽略 PYTHONPATH -> 去掉 -I/-B，把 vendor 放进 PYTHONPATH 再 exec\n"
        "args=()\n"
        'for a in "$@"; do\n'
        '  case "$a" in -I|-B) ;; *) args+=("$a");; esac\n'
        "done\n"
        f'export PYTHONPATH="{VENDOR}${{PYTHONPATH:+:$PYTHONPATH}}"\n'
        f'exec {shlex.quote(sys.executable)} "${{args[@]}}"\n'
    )
    WRAPPER.write_text(body, encoding="utf-8")
    WRAPPER.chmod(0o755)
    os.environ["RUYIJS_NECKO_PYTHON"] = str(WRAPPER)


PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>vae-tc</title></head><body>
<script src="https://turing.captcha.qcloud.com/TCaptcha.js"></script>
</body></html>"""

IFRAME_DOC = "document.querySelector('iframe').contentDocument"
THUMB = IFRAME_DOC + ".getElementById('tcaptcha_drag_thumb')"


def _adv(ctx, n=1, ms=300):
    for _ in range(n):
        try:
            ctx.advance(ms)
        except Exception:
            pass


def _images_ready(ctx):
    try:
        return ctx.eval(
            "(function(){var f=document.querySelector('iframe'); if(!f) return false;"
            "var d=f.contentDocument; if(!d) return false;"
            "var b=d.getElementById('slideBg'), k=d.getElementById('slideBlock');"
            "return !!(b && k && b.complete && b.naturalWidth>0 && k.complete);})()")
    except Exception:
        return False


def _fetch_images(ctx):
    ctx.eval("""window.__imgdata={};(function(){var d=document.querySelector('iframe').contentDocument;
['slideBg','slideBlock'].forEach(function(id){
  var e=d.getElementById(id); if(!e) return;
  e.ownerDocument.defaultView.fetch(e.src).then(function(r){return r.arrayBuffer()}).then(function(ab){
    var u=new Uint8Array(ab), s='';
    for(var i=0;i<u.length;i++) s+=String.fromCharCode(u[i]);
    window.__imgdata[id]=btoa(s);
  }).catch(function(e){window.__imgdata[id]='ERR '+e});
});})()""")
    for _ in range(30):
        ctx.advance(200)
        a = ctx.eval("window.__imgdata['slideBg']||''")
        b = ctx.eval("window.__imgdata['slideBlock']||''")
        if a and b:
            if a.startswith("ERR") or b.startswith("ERR"):
                raise RuntimeError("fetch image: " + a[:100] + b[:100])
            return base64.b64decode(a), base64.b64decode(b)
    raise RuntimeError("拿不到 slideBg/slideBlock 图片")


def _geom(ctx):
    s = ctx.eval(
        "JSON.stringify((function(){var d=document.querySelector('iframe').contentDocument;"
        "var b=d.getElementById('slideBg').getBoundingClientRect();"
        "var k=d.getElementById('slideBlock').getBoundingClientRect();"
        "var t=d.getElementById('tcaptcha_drag_thumb').getBoundingClientRect();"
        "var nw=d.getElementById('slideBg').naturalWidth;"
        "return {bx:b.x,by:b.y,bw:b.width,bh:b.height,nw:nw,"
        "kx:k.x,ky:k.y,kw:k.width,kh:k.height,"
        "tx:t.x,ty:t.y,tw:t.width,th:t.height};})())")
    return json.loads(s)


def solve_ticket(attempts=3):
    """返回 (ticket, randstr)。每一轮用一个新的 Context 重来。"""
    setup_necko()
    from ruyijs import Context
    import ddddocr
    from PIL import Image

    ocr = ddddocr.DdddOcr(det=False, ocr=False)
    LOGDIR.mkdir(exist_ok=True)

    for attempt in range(attempts):
        print(f"[ruyi] 第 {attempt + 1} 轮：新建 Context ...")
        with Context(timeout=60) as ctx:
            ctx.configure_clock("system")
            ctx.load_page(TC_URL, PAGE)
            ctx.eval("window.__tc_res=null; window.__tc="
                     "new TencentCaptcha('2098216795', function(res){window.__tc_res=res||null;});"
                     "window.__tc.show();")
            for _ in range(30):
                _adv(ctx, 1, 300)
                if _images_ready(ctx):
                    break
            else:
                print("[ruyi] 验证码图片没加载出来")
                continue

            bg, bl = _fetch_images(ctx)
            (LOGDIR / "ruyi_last_bg.jpg").write_bytes(bg)
            (LOGDIR / "ruyi_last_block.png").write_bytes(bl)
            bgi = Image.open(io.BytesIO(bg)).convert("RGB")
            bli = Image.open(io.BytesIO(bl)).convert("RGBA")
            print(f"[ruyi] 图像: bg={bgi.size} block={bli.size}")

            r = ocr.slide_match(bli, bgi, simple_target=False)
            tx = int(r["target_x"])
            print(f"[ruyi] ddddocr target_x={tx} conf={r.get('confidence', 0):.3f}")

            # 等 slideBlock 入场动画稳定
            g = None
            last = None
            for _ in range(30):
                g = _geom(ctx)
                c = round(g["kx"] + g["kw"] / 2, 1)
                if last is not None and abs(c - last) < 0.3:
                    break
                last = c
                ctx.advance(150)
                time.sleep(0.05)

            scale = g["bw"] / g["nw"]
            target_css = g["bx"] + tx * scale
            block_center = g["kx"] + g["kw"] / 2
            dx = target_css - block_center
            print(f"[ruyi] bx={g['bx']:.1f} bw={g['bw']:.1f} nw={g['nw']} kx={g['kx']:.1f} "
                  f"kw={g['kw']:.1f} → dx={dx:.1f}")
            if not (8 < dx < g["bw"]):
                print("[ruyi] 几何异常，重来")
                continue
            hx = g["tx"] + g["tw"] / 2
            hy = g["ty"] + g["th"] / 2

            # 可信鼠标事件：mousedown → 20 步 mousemove → mouseup
            ctx.dispatch_input("mousedown", target=THUMB, clientX=hx, clientY=hy,
                               button=0, buttons=1, bubbles=True, cancelable=True)
            for k in range(1, 21):
                ctx.dispatch_input("mousemove", target=THUMB,
                                   clientX=hx + dx * k / 20, clientY=hy, buttons=1,
                                   bubbles=True, cancelable=True)
                ctx.advance(16)
            ctx.dispatch_input("mouseup", target=THUMB, clientX=hx + dx, clientY=hy,
                               button=0, buttons=0, bubbles=True, cancelable=True)

            # 等回调
            got = None
            for _ in range(25):
                ctx.advance(300)
                try:
                    v = ctx.eval("window.__tc_res ? JSON.stringify(window.__tc_res) : ''")
                except Exception:
                    v = ""
                if v:
                    got = json.loads(v)
                    break
            print(f"[ruyi] callback: {json.dumps(got, ensure_ascii=False)[:300] if got else None}")
            if got and got.get("ret") == 0 and got.get("ticket"):
                return got["ticket"], got["randstr"]
            print("[ruyi] 没过，重来")
    raise RuntimeError("ruyijs 多轮没通过 TCaptcha")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-going", action="store_true")
    a = ap.parse_args()

    st = json.loads(STATE.read_text(encoding="utf-8"))
    phone, password = st["phone"], st["password"]

    ticket, randstr = solve_ticket()
    print("[ruyi] ✅ ticket =", ticket[:30] + "...", " randstr =", randstr)

    # 复用 tc_login 里的登录 API 代码
    import importlib.util
    spec = importlib.util.spec_from_file_location("tc_login", HERE / "tc_login.py")
    tc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tc)

    data, jsess, setc = tc.api_login(ticket, randstr, phone, password, st)
    print("[api] state =", data.get("state"), "errNo =", data.get("errNo"), "errMsg =", data.get("errMsg"))
    if not data.get("state"):
        print(json.dumps(data, ensure_ascii=False)[:800])
        raise SystemExit(1)

    res = data.get("result") or {}
    user = res.get("userInfo") or {}
    print("[api] 登录成功 userId=", user.get("userId") or user.get("id"), " 昵称=", user.get("name"))
    new_cookie = jsess or res.get("saveKey")
    if not new_cookie:
        raise SystemExit("没有 JSESSID/saveKey")
    st["cookie_JSESSID"] = new_cookie
    if user.get("userId") or user.get("id"):
        st["userId"] = str(user.get("userId") or user.get("id"))
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    STATE.chmod(0o600)
    print("[api] state.json 已更新 cookie:", new_cookie[:8] + "…")

    try:
        spec2 = importlib.util.spec_from_file_location("vae_auto", HERE / "vae_auto.py")
        va = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(va)
        c = va.VaeClient(va.load_state())
        sr = (c.record().get("signRecord") or {})
        print("[verify] getRecord OK  今日已签=", sr.get("signToday"), " 连续=", sr.get("continuity"))
    except Exception as e:
        print("[verify] 验证失败:", e)
        raise


if __name__ == "__main__":
    main()
