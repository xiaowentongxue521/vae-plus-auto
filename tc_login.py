#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯代码登录 Vae+：headless Chrome 过 TCaptcha（拿图片→ddddocr 算→CDP 触摸滑动）→ 调登录接口。

不再需要 adb / 手机 / 截图。
流程：
  1. Chrome headless 打开本地页，加载腾讯 TCaptcha.js（与 App 相同 appid 2098216795），TencentCaptcha.show()
  2. 连接验证码 iframe 的 CDP target：
       #slideBg    ← 背景图（680x390）
       #slideBlock ← 拼图块（136x136，透明 PNG）
     用页面内 fetch 拿这两张图的 bytes（也可以用 CDP Network 响应体）
  3. ddddocr.DdddOcr().slide_match(piece, bg, simple_target=True) → 缺口中心 target_x
     换算到页面 CSS 坐标:  target_css = bg.rect.x + target_x * bg.rect.width / naturalWidth
     dx = target_css - (block.rect.x + block.rect.width/2)
  4. CDP Input.dispatchTouchEvent：在 #tcaptcha_drag_thumb 上按下 → 分 20 步移动 dx → 抬起
  5. 父页面 window.__tc_res 里拿到 {ret:0, ticket, randstr}
  6. 用 ticket/randstr 调 POST https://api1.starfans.com/USER/loginVsPass.json（签名同 App）
     → 从 Set-Cookie 取 JSESSID，写回 state.json，再验证 getRecord

用法:
    python3 tc_login.py                 # 全自动登录（手机都不用连）
    python3 tc_login.py --headful       # 打开窗口调试
    python3 tc_login.py --keep-chrome   # 结束后不关 Chrome
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import random
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
LOGDIR = HERE / "logs"
PORT = 9333
APPID = "2098216795"
TCAPTCHA_JS = "https://turing.captcha.qcloud.com/TCaptcha.js"
BASE = "https://api1.starfans.com"

sys.path.insert(0, str(HERE / "vendor"))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import ddddocr  # noqa: E402
import websocket  # noqa: E402


# ---------------------------------------------------------------------------
# minimal CDP over websocket
# ---------------------------------------------------------------------------
class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=60)
        self.id = 0

    def call(self, method, params=None, timeout=60):
        self.id += 1
        mid = self.id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            j = json.loads(self.ws.recv())
            if j.get("id") == mid:
                if "error" in j:
                    raise RuntimeError(f"{method}: {j['error']}")
                return j.get("result", {})
        raise TimeoutError(method)

    def eval(self, expr, await_promise=False):
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                            "awaitPromise": await_promise})
        if "exceptionDetails" in r:
            raise RuntimeError("JS: " + json.dumps(r["exceptionDetails"])[:500])
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def read_json(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------------------
def start_chrome(headful=False):
    chrome = os.environ.get("CHROME_BIN")
    if not chrome:
        for cand in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                     "/Applications/Chromium.app/Contents/MacOS/Chromium",
                     shutil.which("google-chrome") or "", shutil.which("chromium") or ""):
            if cand and Path(cand).exists():
                chrome = cand
                break
    if not chrome:
        raise SystemExit("找不到 Chrome，用 CHROME_BIN 指定")

    profile = Path(tempfile.mkdtemp(prefix="vae-tc-chrome-"))
    args = [chrome,
            "--remote-debugging-port=%d" % PORT,
            "--user-data-dir=" + str(profile),
            "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-features=OptimizationHints,MediaRouter,Translate",
            "--lang=zh-CN"]
    if headful:
        args += ["--window-size=480,900"]
    else:
        args += ["--headless=new", "--disable-gpu", "--disable-software-rasterizer"]
    if sys.platform.startswith("linux"):
        args += ["--no-sandbox"]
    elif sys.platform == "darwin":
        # DSH 沙盒环境里的 Chrome 需要 -no-sandbox；正常终端里加也无妨
        args += ["--no-sandbox"]

    LOGDIR.mkdir(exist_ok=True)
    log = open(LOGDIR / "chrome_tc.log", "ab")
    proc = subprocess.Popen(args, stdout=log, stderr=log)
    end = time.time() + 20
    while time.time() < end:
        try:
            v = read_json(PORT, "/json/version")
            return proc, profile, v
        except Exception:
            if proc.poll() is not None:
                raise SystemExit("Chrome 已退出，看 logs/chrome_tc.log")
            time.sleep(0.4)
    raise SystemExit("Chrome CDP 没起来（端口 %d）" % PORT)


HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>vae-tc</title></head>
<body>
<script src="https://turing.captcha.qcloud.com/TCaptcha.js"></script>
<script>
window.__tc_res = null;
function go(){
  window.__tc = new TencentCaptcha('2098216795', function(res){
    window.__tc_res = res || null;
  });
  window.__tc.show();
}
window.addEventListener('load', function(){ setTimeout(go, 300); });
</script>
</body></html>"""


def wait_captcha_iframe(timeout=25):
    """等 TCaptcha 的 iframe target 出现（它会被 Chrome 当 OOPIF 单独列在 /json）。"""
    end = time.time() + timeout
    while time.time() < end:
        for t in read_json(PORT, "/json"):
            if t.get("type") == "iframe" and "cap_union_new_show" in t.get("url", ""):
                return t
        time.sleep(0.4)
    return None


def fetch_images(frame_cdp):
    """在 iframe 的上下文里把背景图/拼图块 fetch 成 bytes。"""
    out = {}
    for key, sel in (("bg", "#slideBg"), ("block", "#slideBlock")):
        expr = ("(async()=>{const i=document.querySelector('%s');"
                "const r=await fetch(i.src);const b=new Uint8Array(await r.arrayBuffer());"
                "let s='';for(let k=0;k<b.length;k+=8192)s+=String.fromCharCode.apply(null,b.subarray(k,k+8192));"
                "return btoa(s);})()" % sel)
        b64 = frame_cdp.eval(expr, await_promise=True)
        out[key] = base64.b64decode(b64)
    return out


def geom_info(frame_cdp):
    return json.loads(frame_cdp.eval(
        'JSON.stringify((function(){'
        'var bg=document.getElementById("slideBg"), bl=document.getElementById("slideBlock"), th=document.getElementById("tcaptcha_drag_thumb");'
        'var rb=bg.getBoundingClientRect(), rl=bl.getBoundingClientRect(), rt=th.getBoundingClientRect();'
        'return {bg:{x:rb.x,y:rb.y,w:rb.width,h:rb.height,nw:bg.naturalWidth,nh:bg.naturalHeight},'
        'block:{x:rl.x,y:rl.y,w:rl.width,h:rl.height},thumb:{x:rt.x,y:rt.y,w:rt.width,h:rt.height}};'
        '})())'))


def solve_ticket(headful=False, keep_chrome=False, attempts=3):
    """返回 (ticket, randstr)。"""
    proc, profile, _ = start_chrome(headful)
    try:
        targets = read_json(PORT, "/json")
        page = next(t for t in targets if t.get("type") == "page")
        main = CDP(page["webSocketDebuggerUrl"])
        html_path = LOGDIR / "tc_login_page.html"
        html_path.write_text(HTML, encoding="utf-8")
        main.call("Page.enable")
        main.call("Runtime.enable")
        main.call("Page.navigate", {"url": html_path.as_uri()})

        ocr = ddddocr.DdddOcr(det=False, ocr=False)

        for attempt in range(attempts):
            print(f"[tc] 等验证码 iframe (第 {attempt + 1} 轮)...")
            frame = None
            end = time.time() + 25
            while time.time() < end and frame is None:
                ft = wait_captcha_iframe(2)
                if not ft:
                    continue
                try:
                    frame = CDP(ft["webSocketDebuggerUrl"])
                except Exception:
                    time.sleep(0.3)   # target 刚好被销毁（重载中），换个新的
            if frame is None:
                raise RuntimeError("TCaptcha iframe 没出现")

            # 等图片加载完
            for _ in range(60):
                ok = frame.eval('(document.getElementById("slideBg") && '
                                'document.getElementById("slideBg").complete && '
                                'document.getElementById("slideBg").naturalWidth > 0 && '
                                'document.getElementById("slideBlock") && '
                                'document.getElementById("slideBlock").complete) ? 1 : 0')
                if ok:
                    break
                time.sleep(0.3)
            else:
                raise RuntimeError("拼图图片一直没加载完")

            imgs = fetch_images(frame)
            (LOGDIR / "last_bg.jpg").write_bytes(imgs["bg"])
            (LOGDIR / "last_block.png").write_bytes(imgs["block"])
            bg = Image.open(LOGDIR / "last_bg.jpg").convert("RGB")
            block = Image.open(LOGDIR / "last_block.png").convert("RGBA")
            print(f"[tc] 背景 {bg.size}  拼图块 {block.size}")

            # 两种模式都算出来（simple_target=False 用 Canny 边缘匹配，对这种暗色缺口更准）
            r_edge = ocr.slide_match(block, bg, simple_target=False)
            r_simple = ocr.slide_match(block, bg, simple_target=True)
            print(f"[tc] ddddocr edge: x={r_edge.get('target_x')} conf={r_edge.get('confidence', 0):.3f} | simple: x={r_simple.get('target_x')} conf={r_simple.get('confidence', 0):.3f}")
            res = r_edge
            tx = int(res["target_x"])
            conf = float(res.get("confidence", 0))

            # 等布局稳定：slideBlock 有入场过渡动画（x 约 11 → 35.6），要等两次读数一致
            g = None
            last = None
            for _ in range(24):
                g = geom_info(frame)
                bc = round(g["block"]["x"] + g["block"]["w"] / 2, 1)
                if last is not None and abs(bc - last) < 0.3 and g["block"]["w"] > 10:
                    break
                last = bc
                time.sleep(0.15)
            print(f"[tc] 稳定后 block: x={g['block']['x']:.1f} w={g['block']['w']:.1f}  bg: x={g['bg']['x']:.1f} w={g['bg']['w']:.1f}")
            scale = g["bg"]["w"] / g["bg"]["nw"]           # 显示宽 / 原图宽
            target_css = g["bg"]["x"] + tx * scale
            block_center = g["block"]["x"] + g["block"]["w"] / 2
            dx = target_css - block_center
            print(f"[tc] 缩放={scale:.4f}  目标中心(css)={target_css:.1f}  块中心={block_center:.1f}  dx={dx:.1f}")
            if not (8 < dx < g["bg"]["w"]):
                print("[tc] 几何异常，重开一轮")
                frame.close()
                main.call("Page.navigate", {"url": html_path.as_uri()})
                time.sleep(0.5)
                continue

            # 拖滑块（touch 事件；页面 body 监听 touchstart，document 监听 touchmove/end）
            th = g["thumb"]
            hx = th["x"] + th["w"] / 2
            hy = th["y"] + th["h"] / 2
            frame.call("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [
                {"x": hx, "y": hy, "id": 1, "radiusX": 1, "radiusY": 1, "force": 1}]})
            steps = 20
            for k in range(1, steps + 1):
                nx = hx + dx * k / steps
                frame.call("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [
                    {"x": nx, "y": hy, "id": 1, "radiusX": 1, "radiusY": 1, "force": 1}]})
                time.sleep(0.012)
            try:
                frame.call("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            except Exception:
                pass  # iframe 可能已经销毁（=成功）

            # 轮询父页面 callback
            got = None
            for _ in range(30):
                time.sleep(0.5)
                try:
                    v = main.eval("window.__tc_res ? JSON.stringify(window.__tc_res) : ''")
                except Exception:
                    v = ""
                if v:
                    got = json.loads(v)
                    break
            print(f"[tc] callback: {json.dumps(got, ensure_ascii=False)[:300] if got else None}")
            if got and got.get("ret") == 0 and got.get("ticket"):
                return got["ticket"], got["randstr"]
            # 失败：重新导航再来一轮
            print("[tc] 没过，重开一轮...")
            frame.close()
            time.sleep(0.5)
            main.call("Page.navigate", {"url": html_path.as_uri()})

        raise RuntimeError("TCaptcha 多轮没通过")
    finally:
        if not keep_chrome:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            shutil.rmtree(profile, ignore_errors=True)


# ---------------------------------------------------------------------------
def _md5_signed(params):
    p = {k: str(v) for k, v in params.items()}
    p["_authOnce"] = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(40))
    material = "&".join(f"{k}={p[k]}" for k in sorted(p)) + "#xusong#"
    p["_authKey"] = hashlib.md5(material.encode()).hexdigest()
    return p


def api_login(ticket, randstr, phone, password, state):
    """用 TCaptcha ticket 调 Vae+ 登录接口，返回 (resp_json, set_cookie_jsessid)。"""
    params = {
        "countryCode": "86",
        "telephone": phone,
        "pw": password,
        "Ticket": ticket,
        "Randstr": randstr,
        # 仿 App 的公共参数（未登录：self_userid 为空）
        "sys_v": state.get("sys_v", "35"),
        "app_v": state.get("app_v", "2.6.8"),
        "terminal": "android",
        "self_userid": "",
        "uvkey": state["uvkey"],
        "app_o": state.get("app_o", "0"),
        "sysModel": state.get("sysModel", "23013RK75C"),
    }
    body = urllib.parse.urlencode(_md5_signed(params)).encode()
    req = urllib.request.Request(BASE + "/USER/loginVsPass.json", data=body, method="POST",
                                 headers={"User-Agent": "okhttp/3.12.0",
                                          "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
        sc = r.headers.get_all("Set-Cookie") or []
    jsess = None
    for c in sc:
        for part in c.split(";"):
            if part.strip().startswith("JSESSID="):
                jsess = part.split("=", 1)[1].strip()
    return data, jsess, sc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--headful", action="store_true")
    ap.add_argument("--keep-chrome", action="store_true")
    a = ap.parse_args()

    st = json.loads(STATE.read_text(encoding="utf-8"))
    phone, password = st["phone"], st["password"]

    ticket, randstr = solve_ticket(a.headful, a.keep_chrome)
    print("[tc] ✅ ticket =", ticket[:30] + "...", " randstr =", randstr)

    data, jsess, setc = api_login(ticket, randstr, phone, password, st)
    print("[api] state =", data.get("state"), "errNo =", data.get("errNo"), "errMsg =", data.get("errMsg"))
    if not data.get("state"):
        print(json.dumps(data, ensure_ascii=False)[:800])
        raise SystemExit(1)

    res = data.get("result") or {}
    user = res.get("userInfo") or {}
    print("[api] 登录成功 userId=", user.get("userId") or user.get("id"),
          " 昵称=", user.get("name"), " saveKey=", str(res.get("saveKey"))[:8] + "…")
    print("[api] Set-Cookie:", [c.split(';')[0][:50] for c in setc][:3])

    new_cookie = jsess or res.get("saveKey")
    if not new_cookie:
        raise SystemExit("登录响应里没有 JSESSID/saveKey，无法保存会话")
    st["cookie_JSESSID"] = new_cookie
    if user.get("userId") or user.get("id"):
        st["userId"] = str(user.get("userId") or user.get("id"))
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    STATE.chmod(0o600)
    print("[api] state.json 已更新 cookie:", new_cookie[:8] + "…")

    # 验证
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("vae_auto", HERE / "vae_auto.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        c = mod.VaeClient(mod.load_state())
        rec = c.record()
        sr = rec.get("signRecord") or {}
        print("[verify] getRecord OK  今日已签=", sr.get("signToday"), " 连续=", sr.get("continuity"))
    except Exception as e:
        print("[verify] 验证调用失败:", e)
        raise


if __name__ == "__main__":
    main()
