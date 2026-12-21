#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一条命令：账号 + 密码 → 全自动登录（ruyijs 过 TCaptcha）→ 自动签到 + 日常任务。

用法:
    python3 vae_run.py --phone 18789641009 --password 123qwe
    python3 vae_run.py --phone 18789641009 --password 123qwe --wait-online 1800
    python3 vae_run.py --skip-login            # 用 state.json 里已有的会话直接 daily
    python3 vae_run.py --login-only ...         # 只登录，不做任务

流程:
  1. 用 phone/password 更新 local state（uvkey 等设备参数沿用 state.json）
  2. ruyi_login.solve_ticket() → ruyijs 跑 TCaptcha（ddddocr + dispatch_input）→ ticket/randstr
  3. tc_login.api_login() → /USER/loginVsPass.json → JSESSID → 写回 state.json
  4. vae_auto.do_daily() → 签到 → 领奖 → 排行/分享/唱歌/点赞 → 再领奖（可选等在线）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

STATE = HERE / "state.json"


def _load(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv=None):
    ap = argparse.ArgumentParser(description="Vae+ 一键登录 + 每日任务")
    ap.add_argument("--phone", default=None, help="手机号（不填用 state.json）")
    ap.add_argument("--password", default=None)
    ap.add_argument("--skip-login", action="store_true", help="不登录，用现有 state.json 的会话")
    ap.add_argument("--login-only", action="store_true")
    ap.add_argument("--wait-online", type=int, default=0,
                    help="等在线半小时任务的秒数（要手机 App 在前台；默认 0）")
    a = ap.parse_args(argv)

    st = json.loads(STATE.read_text(encoding="utf-8"))
    if a.phone:
        st["phone"] = a.phone
    if a.password:
        st["password"] = a.password
    if not st.get("phone") or not st.get("password"):
        raise SystemExit("缺账号或密码：--phone/--password，或写进 state.json")
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    STATE.chmod(0o600)

    if not a.skip_login:
        print(f"== 登录 {st['phone']}（ruyijs TCaptcha） ==")
        ruyi = _load("ruyi_login")
        tc = _load("tc_login")
        ticket, randstr = ruyi.solve_ticket()
        print("[login] ticket ok:", ticket[:24] + "…")
        data, jsess, setc = tc.api_login(ticket, randstr, st["phone"], st["password"], st)
        print("[login] state =", data.get("state"), "errMsg =", data.get("errMsg", ""))
        if not data.get("state"):
            print(json.dumps(data, ensure_ascii=False)[:500])
            return 1
        res = data.get("result") or {}
        user = res.get("userInfo") or {}
        st["cookie_JSESSID"] = jsess or res.get("saveKey")
        if user.get("userId") or user.get("id"):
            st["userId"] = str(user.get("userId") or user.get("id"))
        STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        STATE.chmod(0o600)
        print(f"[login] OK userId={st['userId']} 昵称={user.get('name')} cookie={str(st['cookie_JSESSID'])[:8]}…")
        if a.login_only:
            return 0

    print("== 每日任务 ==")
    va = _load("vae_auto")
    c = va.VaeClient(va.load_state())
    va.do_daily(c, wait_online_seconds=a.wait_online)
    return 0


if __name__ == "__main__":
    sys.exit(main())
