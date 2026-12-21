#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从已登录的手机 App 里刷新 state.json 的会话（需要 adb + root）。

流程：
  1. 在手机上的 Vae+ App 里正常登录（密码 + 腾讯验证码一次）
  2. 电脑上运行：python3 refresh_from_phone.py
  3. 脚本用 adb + su 读取 App 的 shared_prefs，把 JSESSID / userId / uvkey 写回 state.json

（腾讯 TCaptcha 没法纯 HTTP 过，所以“重新登录”这一步只能靠手机 App；
  这个脚本负责把手机里新产生的会话同步出来，之后的每日任务全自动。）
"""
import argparse
import base64
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
APP = "/data/data/com.taihe.fans/shared_prefs"
FANS = APP + "/share_showstarts_fans.xml"
COOKIE = APP + "/CookiePersistence.xml"


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"命令失败: {' '.join(cmd)}\n{p.stderr[:500]}")
    return p.stdout


def pick_serial(serial=None):
    if serial:
        return serial
    out = run(["adb", "devices"])
    devs = [ln.split()[0] for ln in out.splitlines()[1:] if ln.strip().endswith("device")]
    if not devs:
        raise SystemExit("没有 adb 设备，先用 USB 连上手机并开启 USB 调试")
    return devs[0]


def cat(serial, path):
    # adb shell 'su -c "cat ..."'  （设备是 KernelSU root，adb shell 本身也常是 root）
    script = f"su -c \"cat '{path}'\""
    try:
        return run(["adb", "-s", serial, "shell", script])
    except SystemExit:
        return run(["adb", "-s", serial, "shell", f"cat '{path}'"])


def xml_string(xml, key):
    m = re.search(r'name="%s"[^>]*>(.*?)</string>' % re.escape(key), xml, re.S)
    if not m:
        return None
    v = m.group(1)
    return (v.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">")
             .replace("&amp;", "&").replace("&#10;", "\n"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    serial = pick_serial(a.serial)

    fans = cat(serial, FANS)
    cookie_xml = cat(serial, COOKIE)
    uid = xml_string(fans, "userId")
    phone = xml_string(fans, "login_phone")
    uvkey = xml_string(fans, "imei")

    # CookiePersistence 里存的是 Java 序列化对象的 HEX 串（aced0005 = Java serialization）
    m = re.search(r">([0-9a-fA-F]{40,})</string>", cookie_xml)
    if not m:
        raise SystemExit("没在 CookiePersistence.xml 里找到 cookie（手机还没登录？）")
    raw = bytes.fromhex(m.group(1))
    mm = re.findall(rb"[0-9a-f]{30,}", raw)
    if not mm:
        raise SystemExit("cookie 里没有 JSESSID 值")
    jsessid = mm[0].decode()

    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    old = st.get("cookie_JSESSID")
    st.update({
        "userId": uid or st.get("userId"),
        "phone": phone or st.get("phone"),
        "uvkey": uvkey or st.get("uvkey"),
        "cookie_JSESSID": jsessid,
    })
    print(f"userId={st['userId']}  phone={st.get('phone')}  JSESSID={jsessid[:8]}...")
    print("cookie 变化" if old != jsessid else "cookie 没变")
    if not a.dry_run:
        STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        STATE.chmod(0o600)
        print("state.json 已更新")
    if not st.get("uvkey"):
        raise SystemExit("缺少 uvkey（imei 字段），请确认 App 已正常打开过")


if __name__ == "__main__":
    main()
