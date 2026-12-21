#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vae+ 全自动登录：adb 操作 App → 自动过腾讯 TCaptcha 滑块 → 抓新会话写 state.json。

纯代码，没有人手。流程：
  1. adb 启动 Vae+ 的 LoginAcitivity
  2. uiautomator dump 找到 et_phone / et_password / btn_login，填手机号+密码
  3. 点「登录」→ App 打开 TCaptchaActivity（腾讯 slider 拼图）
  4. 截图 → 找到拼图块与缺口 → 算位移 → adb swipe 拖动滑块
  5. App 自己把 Ticket/Randstr 交给登录接口，成功后进 MainTabActivity
  6. 拒绝登录后弹的权限请求（位置/电话状态/存储空间）
  7. 从手机 shared_prefs 读新的 JSESSID，更新 state.json

用法:
    python3 phone_login.py                 # 自动登录（默认读 state.json 的 phone/password）
    python3 phone_login.py --serial XXX
    python3 phone_login.py --dry-run       # 只检查 adb / UI，不点登录

注意：账号密码来自 state.json（--phone/--password 可覆盖）。
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
LOGDIR = HERE / "logs"

import numpy as np
from PIL import Image

PKG = "com.taihe.fans"
LOGIN_ACT = PKG + "/.ui.login.LoginAcitivity"
CAPTCHA_ACT = ".ui.tc.TCaptchaActivity"


# --------------------------------------------------------------------------
def adb(serial, *args, timeout=30, binary=False):
    p = subprocess.run(["adb", "-s", serial, *args], capture_output=True,
                       timeout=timeout)
    if p.returncode != 0 and not binary:
        raise RuntimeError("adb " + " ".join(args) + " -> " + p.stderr.decode(errors="ignore")[:300])
    return p.stdout if binary else p.stdout.decode(errors="ignore")


def sh(serial, cmd, timeout=30):
    return adb(serial, "shell", cmd, timeout=timeout)


def focus(serial):
    out = sh(serial, "dumpsys window | grep mCurrentFocus | head -1")
    m = re.search(r"mCurrentFocus=Window\{[^}]*? ([\w.]+/[\w.$]+)", out)
    return m.group(1) if m else out.strip()


def pick_serial(serial=None):
    if serial:
        return serial
    out = adb(None, "devices") if False else subprocess.run(["adb", "devices"], capture_output=True, text=True).stdout
    devs = [ln.split()[0] for ln in out.splitlines()[1:] if ln.strip().endswith("device")]
    if not devs:
        raise SystemExit("没有 adb 设备：先连 USB 并开 USB 调试")
    return devs[0]


def screenshot(serial, path):
    data = adb(serial, "exec-out", "screencap", "-p", binary=True, timeout=30)
    Path(path).write_bytes(data)
    return Image.open(path).convert("RGB")


def uidump(serial, tries=3):
    for i in range(tries):
        try:
            sh(serial, "uiautomator dump /sdcard/ui.xml", timeout=20)
            out = adb(serial, "exec-out", "cat", "/sdcard/ui.xml", timeout=20)
            if isinstance(out, bytes):
                out = out.decode(errors="ignore")
            if "<hierarchy" in out:
                return out
        except Exception:
            pass
        time.sleep(0.5)
    return ""


def nodes(xml):
    """返回 [(text, res-id, class, (x1,y1,x2,y2))]"""
    res = []
    for m in re.finditer(r"<node [^>]*>", xml or ""):
        t = m.group(0)
        text = re.search(r' text="([^"]*)"', t)
        rid = re.search(r'resource-id="([^"]*)"', t)
        cls = re.search(r'class="([^"]*)"', t)
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', t)
        if b:
            res.append((text.group(1) if text else "",
                        (rid.group(1) if rid else "").split("/")[-1],
                        (cls.group(1) if cls else "").split(".")[-1],
                        tuple(int(x) for x in b.groups())))
    return res


def center(b):
    return ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)


def tap(serial, xy, wait=0.8):
    sh(serial, f"input tap {xy[0]} {xy[1]}")
    time.sleep(wait)


def wait_focus(serial, substr, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        f = focus(serial)
        if substr in f:
            return f
        time.sleep(0.5)
    return focus(serial)


# --------------------------------------------------------------------------
# 登录页
# --------------------------------------------------------------------------
def open_login(serial):
    sh(serial, "input keyevent KEYCODE_WAKEUP")
    sh(serial, f"am force-stop {PKG}")
    time.sleep(1)
    sh(serial, f"am start -n {PKG}/.ui.login.LoginAcitivity")
    f = wait_focus(serial, "LoginAcitivity", 12)
    if "LoginAcitivity" not in f:
        raise RuntimeError(f"没打开登录页，当前焦点: {f}")
    time.sleep(1)


def find_login_fields(serial):
    xml = uidump(serial)
    ns = nodes(xml)
    f = {}
    for text, rid, cls, b in ns:
        if rid == "et_phone":
            f["phone"] = (text, b)
        elif rid == "et_password":
            f["password"] = (text, b)
        elif rid == "btn_login":
            f["btn"] = (text, b)
    if not all(k in f for k in ("phone", "password", "btn")):
        raise RuntimeError("登录页没找到输入框/按钮：" + str(list(f)))
    return f


def fill_fields(serial, phone, password):
    f = find_login_fields(serial)
    cur_phone = f["phone"][0]
    if cur_phone != phone:
        tap(serial, center(f["phone"][1]))
        sh(serial, "input keyevent KEYCODE_MOVE_END")
        for _ in range(len(cur_phone) + 4):
            sh(serial, "input keyevent KEYCODE_DEL")
        sh(serial, "input text " + phone)
        time.sleep(0.5)
    tap(serial, center(f["password"][1]))
    time.sleep(0.5)
    # 密码框里可能是上次留下的（一般是空、只显示占位“密码”）；先全删再输入
    for _ in range(24):
        sh(serial, "input keyevent KEYCODE_DEL")
    sh(serial, "input text " + password)
    time.sleep(0.5)
    f2 = find_login_fields(serial)
    print(f"  手机号: {f2['phone'][0]}   密码框: {f2['password'][0][:20]}")
    return f2


# --------------------------------------------------------------------------
# 腾讯 TCaptcha 滑块求解（纯图像）
# --------------------------------------------------------------------------
def _vertical_edges(gray, y0, y1):
    """竖边分组。返回 [(中心x, 强度, 纵向跨度px)]。

    拼图块/缺口的边只跨 ~120px；而卡片边框/图片边框会跨满整个 band（~250px）。
    用 span 过滤掉边框，剩下的强脉冲就是拼图块左右边 + 缺口左右边。
    """
    band = gray[y0:y1, :].astype(int)
    dx = np.abs(np.diff(band, axis=1)).mean(axis=0)
    th = dx.mean() + 2.0 * dx.std()
    idx = np.where(dx > th)[0]
    groups = []
    for i in idx:
        if groups and i - groups[-1][-1] <= 2:
            groups[-1].append(i)
        else:
            groups.append([i])
    out = []
    for g in groups:
        a, b = g[0], g[-1]
        score = float(dx[a:b + 1].max())
        cols = np.abs(np.diff(gray[y0:y1, max(0, a - 1):b + 2].astype(int), axis=1)).max(axis=1)
        mx = cols.max()
        span = int((cols > mx * 0.5).sum()) if mx > 0 else 0
        out.append(((a + b) / 2, score, span))
    return out


def find_captcha_geometry(serial, shot_path):
    """返回 (handle_center_xy, delta_x) 或 None（还没加载好/不是滑块）。"""
    im = screenshot(serial, shot_path)
    W, H = im.size
    arr = np.asarray(im).astype(int)
    # 蓝色滑块把手：B 高、R 低。必须只看屏幕下半部（截图里如果有蓝天/蓝色屋顶会被误算进来）
    mask = (arr[:, :, 2] > 150) & (arr[:, :, 0] < 130) & (arr[:, :, 2] - arr[:, :, 0] > 60)
    mask[: int(H * 0.58)] = False
    ys, xs = np.where(mask)
    if len(xs) < 500:
        return None
    hx = (int(xs.min()) + int(xs.max())) // 2
    hy = (int(ys.min()) + int(ys.max())) // 2

    gray = np.asarray(im.convert("L"))
    # 拼图区大概在屏幕上半部的中间（不同机型按比例）
    for (y0f, y1f) in ((0.375, 0.48), (0.30, 0.50), (0.25, 0.55), (0.20, 0.60)):
        y0, y1 = int(H * y0f), int(H * y1f)
        edges = _vertical_edges(gray, y0, y1)
        # 去掉跨满整个 band 的卡片/图片边框
        edges = [e for e in edges if (y1 - y0) * 0.15 < e[2] < (y1 - y0) * 0.7]
        if len(edges) < 4:
            continue
        # 取分数最高的 4 条竖边（拼图块左右边 + 缺口左右边）
        top = sorted(edges, key=lambda e: -e[1])[:4]
        top = sorted(top, key=lambda e: e[0])
        piece_left, piece_right, gap_left, gap_right = [e[0] for e in top]
        # 合理性：缺口在拼图块右边、两者宽度近似
        if gap_left <= piece_right:
            continue
        if not (0.5 * (piece_right - piece_left) < (gap_right - gap_left) < 2 * (piece_right - piece_left)):
            continue
        dx = int(round(gap_left - piece_left))
        if dx <= 0:
            continue
        return (hx, hy), dx
    return None


def solve_captcha_once(serial, shot_path):
    g = find_captcha_geometry(serial, shot_path)
    if not g:
        return False, "没识别出滑块几何"
    (hx, hy), dx = g
    print(f"  滑块中心 ({hx},{hy})  位移 dx={dx}")
    sh(serial, f"input swipe {hx} {hy} {hx + dx} {hy} 700")
    return True, "已拖动"


# --------------------------------------------------------------------------
# 登录后权限弹窗
# --------------------------------------------------------------------------
def deny_permission_dialogs(serial, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        f = focus(serial)
        if "GrantPermissionsActivity" in f or "ShadowActivity" in f or "packageinstaller" in f.lower():
            xml = uidump(serial)
            ns = nodes(xml)
            target = None
            for t in ("拒绝", "取消", "不允许"):
                for text, rid, cls, b in ns:
                    if text == t:
                        target = center(b)
                        break
                if target:
                    break
            if target is None:
                # 有些机型按钮文字不同：找 Button 类里排第一的
                btns = [b for text, rid, cls, b in ns if cls == "Button"]
                if btns:
                    target = center(btns[0])
            if target:
                print(f"  权限弹窗 {f.split('/')[-1]} -> 点 {target}")
                tap(serial, target)
                time.sleep(1.2)
                continue
        break
    return focus(serial)


# --------------------------------------------------------------------------
def settle_after_captcha(serial, timeout=45):
    """验证码关闭后 focus 会先变 null；之后是权限弹窗，最后 MainTabActivity。"""
    end = time.time() + timeout
    f = ""
    while time.time() < end:
        f = focus(serial)
        if "MainTabActivity" in f:
            return f
        if ("GrantPermissionsActivity" in f or "ShadowActivity" in f
                or "packageinstaller" in f.lower()):
            xml = uidump(serial)
            ns = nodes(xml)
            target = None
            for t in ("拒绝", "取消", "不允许"):
                for text, rid, cls, b in ns:
                    if text == t:
                        target = center(b)
                        break
                if target:
                    break
            if target is None:
                btns = [b for text, rid, cls, b in ns if cls == "Button"]
                if btns:
                    target = center(btns[0])
            if target:
                print(f"    权限弹窗 {f.split('/')[-1]} -> 点 {target}")
                tap(serial, target)
                time.sleep(1.0)
                continue
        elif "LoginAcitivity" in f and time.time() < end - 5:
            # 验证码过后回到登录页：可能弹了 Toast（密码错/验证失败）
            time.sleep(1.0)
        time.sleep(0.8)
    return focus(serial)


# --------------------------------------------------------------------------
def do_login(serial, phone, password, max_captcha_rounds=4):
    LOGDIR.mkdir(exist_ok=True)
    print("[1] 打开登录页 ...")
    open_login(serial)
    print("[2] 填手机号 + 密码 ...")
    fill_fields(serial, phone, password)
    f = find_login_fields(serial)
    print("[3] 点登录 ...")
    tap(serial, center(f["btn"][1]), wait=0.3)

    # 等待 TCaptchaActivity 出现
    f = wait_focus(serial, "TCaptcha", 12)
    if "TCaptcha" not in f:
        print("    焦点:", f)
        if "LoginAcitivity" in f:
            print("    没有弹验证码（可能登录直接成功或有提示）")
        return "TCaptcha 没出现: " + f

    for rnd in range(max_captcha_rounds):
        print(f"[4] 验证码第 {rnd + 1} 次（等图片加载）...")
        ok = False
        shot = str(LOGDIR / f"captcha_{rnd}.png")
        for _ in range(20):
            g = find_captcha_geometry(serial, shot)
            if g:
                ok = True
                break
            time.sleep(0.7)
        if not ok:
            print("    没识别到拼图，可能加载慢/换了题型")
            screenshot(serial, str(LOGDIR / "captcha_unknown.png"))
            return "captcha 未识别"
        done, msg = solve_captcha_once(serial, shot)
        print("    " + msg)
        # 拖动后等焦点离开验证码页
        f = ""
        for _ in range(20):
            time.sleep(0.7)
            f = focus(serial)
            if "TCaptcha" not in f:
                break
        if "TCaptcha" not in f:
            print("    验证码页关闭 ->", f)
            break
        print("    仍在验证码页，重试 ...")
    else:
        return "验证码多次没通过"

    # 后续：过渡期 focus=null → 权限弹窗 → MainTab
    print("[5] 等登录结果 / 处理权限弹窗 ...")
    f = settle_after_captcha(serial, timeout=45)
    print("    焦点:", f)
    if "MainTabActivity" not in f:
        screenshot(serial, str(LOGDIR / "login_stuck.png"))
        return "登录后没到 MainTab: " + f
    print("    ✅ 已进 MainTabActivity")
    return "success"


def refresh_state(serial, phone=None, password=None):
    """读手机里新的 JSESSID 更新 state.json（调用 refresh_from_phone）"""
    cp = subprocess.run([sys.executable, str(HERE / "refresh_from_phone.py"), "--serial", serial],
                        capture_output=True, text=True)
    print(cp.stdout.strip())
    if cp.returncode != 0:
        print(cp.stderr[-500:])
        return False
    if phone:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        st["phone"] = phone
        if password:
            st["password"] = password
        STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        STATE.chmod(0o600)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=None)
    ap.add_argument("--phone", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    phone = a.phone or st.get("phone")
    password = a.password or st.get("password")
    if not phone or not password:
        raise SystemExit("缺手机号/密码（state.json 或 --phone/--password）")

    serial = pick_serial(a.serial)
    print(f"设备: {serial}  手机号: {phone}")

    if a.dry_run:
        print("当前焦点:", focus(serial))
        open_login(serial)
        f = find_login_fields(serial)
        print("登录页字段:", {k: v[0][:20] for k, v in f.items()})
        return

    result = do_login(serial, phone, password)
    print("结果:", result)
    if result == "success":
        refresh_state(serial, phone, password)
        print("✅ 全自动登录完成，state.json 已更新")
    else:
        sys.exit(2)


if __name__ == "__main__":
    main()
