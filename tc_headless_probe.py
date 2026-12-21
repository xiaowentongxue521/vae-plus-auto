#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe Tencent TCaptcha flow in headless Chrome via CDP.

Loads TCaptcha.js (appid 2098216795, same as Vae+), calls show(),
logs every network request, dumps DOM and a screenshot.
"""
import base64
import json
import time
import urllib.request
from pathlib import Path

import websocket

HERE = Path(__file__).resolve().parent
OUT = HERE / "logs" / "tcprobe"
OUT.mkdir(parents=True, exist_ok=True)
PORT = 9333


def http_json(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=10) as r:
        return json.loads(r.read())


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=60)
        self.id = 0
        self.events = []

    def call(self, method, params=None, timeout=60):
        self.id += 1
        mid = self.id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)
        raise TimeoutError(method)

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.ws.settimeout(max(0.1, end - time.time()))
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                break
            self.events.append(msg)
            self.ws.settimeout(60)


HTML = """
<!DOCTYPE html><html><head><meta charset="utf-8"><title>tc</title></head><body>
<script src="https://turing.captcha.qcloud.com/TCaptcha.js"></script>
<script>
var captcha = new TencentCaptcha('2098216795', function(res){
  window.__tc_res = JSON.stringify(res || null);
  console.log('TCCALLBACK', JSON.stringify(res));
});
window.__tc = captcha;
setTimeout(function(){ captcha.show(); }, 500);
</script></body></html>
"""


def main():
    html_path = OUT / "tc.html"
    html_path.write_text(HTML, encoding="utf-8")
    targets = http_json("/json")
    page = next(t for t in targets if t["type"] == "page")
    cdp = CDP(page["webSocketDebuggerUrl"])
    cdp.call("Page.enable")
    cdp.call("Network.enable")
    cdp.call("Runtime.enable")
    cdp.call("Log.enable")
    cdp.call("Page.navigate", {"url": html_path.as_uri()})
    cdp.pump(6)
    # look at DOM
    r = cdp.call("Runtime.evaluate", {"expression": "JSON.stringify({title:document.title, iframes:[...document.querySelectorAll('iframe')].map(f=>f.src), html:document.body.innerText.slice(0,500)})", "returnByValue": True})
    print("DOM:", r.get("result", {}).get("value", "")[:2000])
    shot = cdp.call("Page.captureScreenshot", {"format": "png"})
    (OUT / "shot1.png").write_bytes(base64.b64decode(shot["data"]))

    # summarize network
    reqs = {}
    for e in cdp.events:
        if e["method"] == "Network.requestWillBeSent":
            p = e["params"]
            reqs[p["requestId"]] = {"url": p["request"]["url"], "method": p["request"]["method"],
                                     "postData": (p["request"].get("postData") or "")[:500],
                                     "headers": p["request"].get("headers", {})}
        elif e["method"] == "Network.responseReceived":
            p = e["params"]; rid = p["requestId"]
            if rid in reqs:
                reqs[rid]["status"] = p["response"]["status"]
                reqs[rid]["mime"] = p["response"].get("mimeType")
    print(f"\n=== {len(reqs)} requests ===")
    for rid, v in reqs.items():
        print(v.get("status"), v["method"], v["url"][:300])
    json.dump(list(reqs.values()), (OUT / "requests1.json").open("w"), ensure_ascii=False, indent=1)

    # dump response bodies for a few interesting urls
    for e in cdp.events:
        if e["method"] == "Network.responseReceived":
            p = e["params"]; url = p["response"]["url"]
            if any(k in url for k in ("cap_union", "captcha", "TCaptcha")):
                try:
                    b = cdp.call("Network.getResponseBody", {"requestId": p["requestId"]}, timeout=10)
                    body = b.get("body", "")
                    fn = OUT / ("body_" + str(p["requestId"]).replace(".", "_")[:20] + ".txt")
                    fn.write_text(url + "\n\n" + body[:200000], encoding="utf-8")
                    print("saved body", len(body), url[:120])
                except Exception as ex:
                    print("body err", ex)
    # console
    for e in cdp.events:
        if e["method"] == "Runtime.consoleAPICalled":
            args = [a.get("value") for a in e["params"].get("args", [])]
            print("CONSOLE", args)
    cdp.ws.close()


if __name__ == "__main__":
    main()
