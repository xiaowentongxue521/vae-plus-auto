#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vaeplus 的 Flask HTTP 示例（给网站后端直接抄的 API 形状）。

    from vaeplus.web import create_app
    app = create_app()                       # 默认 data/
    app.run(host="127.0.0.1", port=8000)

    # 或: python3 -m vaeplus.web --port 8000

接口（全部返回 JSON, ok 字段）:
  GET  /api/health
  GET  /api/accounts
  POST /api/accounts                    {phone, password}            → 新建并登录
  POST /api/accounts/<phone>/login
  GET  /api/accounts/<phone>/status
  POST /api/accounts/<phone>/daily     {wait_online_seconds?: 0}
  POST /api/accounts/<phone>/sign
  POST /api/accounts/<phone>/claim
  POST /api/accounts/<phone>/comment   {text?}
  POST /api/accounts/<phone>/post      {text?, topic?}              → 带话题发帖
  POST /api/accounts/<phone>/farm-exp  {max_comments?, cooldown_seconds?}
  POST /api/accounts/<phone>/online    {minutes?}

注意:
  * login 会起 ruyijs 过验证码，通常 10~30 秒；daily/farm-exp/online 都可能几分钟。
    正式站请把这些接口放后台任务（队列/线程/worker），HTTP 只返回 job id。
  * 这只是示例：上线要加登录鉴权、HTTPS、限流；state.json 里是明文密码，要加密存储。
"""
from __future__ import annotations

import os
import time
import urllib.request
from functools import wraps

from flask import Flask, jsonify, redirect, render_template, request

from .service import ApiError, VaeService, error_kind

# 用 InstantData 管理后台的会话 cookie 做鉴权：wf_admin_session
# （页面在 instantdata.icu 同源下，浏览器会自动带上；服务端拿它去调 wayfair 的 admin 接口确认）
ADMIN_COOKIE = "wf_admin_session"
ADMIN_CHECK_URL = os.environ.get("VAE_AUTH_CHECK_URL", "https://instantdata.icu/wtrinfo/api/admin/monitor")
_AUTH_CACHE = {}


def _admin_authorized() -> bool:
    if os.environ.get("VAE_AUTH_DISABLED") == "1":
        return True
    tok = request.cookies.get(ADMIN_COOKIE)
    if not tok:
        return False
    now = time.time()
    hit = _AUTH_CACHE.get(tok)
    if hit and now - hit[0] < 30:
        return hit[1]
    ok = False
    try:
        req = urllib.request.Request(ADMIN_CHECK_URL,
                                     headers={"Cookie": f"{ADMIN_COOKIE}={tok}"})
        with urllib.request.urlopen(req, timeout=6) as r:
            ok = r.status == 200
    except Exception:
        ok = False
    _AUTH_CACHE[tok] = (now, ok)
    if len(_AUTH_CACHE) > 200:
        _AUTH_CACHE.clear()
    return ok


def create_app(data_dir=None) -> Flask:
    app = Flask(__name__)
    svc = VaeService(data_dir)

    def guarded(fn):
        @wraps(fn)
        def wrap(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except ApiError as e:
                return jsonify(ok=False, errNo=getattr(e, "err_no", "?"),
                               errMsg=str(e), kind=error_kind(e)), 400
            except (KeyError, ValueError) as e:
                return jsonify(ok=False, error=str(e)), 400
            except Exception as e:  # noqa: BLE001
                app.logger.exception("unhandled")
                return jsonify(ok=False, error=repr(e)), 500
        return wrap

    def body():
        return request.get_json(silent=True) or {}

    def account(phone):
        if not svc.store.exists(phone):
            raise KeyError(f"未知账号: {phone}")
        return svc.account(phone)

    # ---------------- 鉴权 / 页面 ----------------
    @app.before_request
    def _guard():
        if request.path.startswith("/api/"):
            if not _admin_authorized():
                return jsonify(ok=False, error="未登录 InstantData 管理后台", need_login=True), 401
        elif request.path in ("/", "/index.html"):
            if not _admin_authorized():
                return redirect("/wtrinfo/admin")
        return None

    @app.get("/")
    def index():
        return render_template("index.html")


    # ---------------- 基础 ----------------
    @app.get("/api/health")
    def health():
        return jsonify(ok=True, accounts=len(svc.accounts()))

    @app.get("/api/accounts")
    def list_accounts():
        out = []
        for phone in svc.accounts():
            st = svc.store.load(phone)
            out.append({"phone": phone, "userId": st.get("userId"),
                        "hasCookie": bool(st.get("cookie_JSESSID"))})
        return jsonify(ok=True, accounts=out)

    # ---------------- 账号 / 登录 ----------------
    @app.post("/api/accounts")
    @guarded
    def add_account():
        j = body()
        phone = str(j.get("phone", "")).strip()
        password = j.get("password", "")
        if not phone or not password:
            return jsonify(ok=False, error="需要 phone 和 password"), 400
        r = svc.add_account(phone, password)     # 登录（ruyijs 过 captcha）
        return jsonify(ok=True, login=r)

    @app.post("/api/accounts/<phone>/login")
    @guarded
    def login(phone):
        return jsonify(ok=True, login=account(phone).login())

    @app.post("/api/accounts/<phone>/ensure-session")
    @guarded
    def ensure_session(phone):
        return jsonify(ok=True, result=account(phone).ensure_session())

    # ---------------- 查询 ----------------
    @app.get("/api/accounts/<phone>/status")
    @guarded
    def status(phone):
        return jsonify(ok=True, status=account(phone).status())

    # ---------------- 每日动作 ----------------
    @app.post("/api/accounts/<phone>/daily")
    @guarded
    def daily(phone):
        wait = int(body().get("wait_online_seconds") or 0)
        return jsonify(ok=True, result=account(phone).daily(wait_online_seconds=wait))

    @app.post("/api/accounts/<phone>/sign")
    @guarded
    def sign(phone):
        return jsonify(ok=True, result=account(phone).sign())

    @app.post("/api/accounts/<phone>/claim")
    @guarded
    def claim(phone):
        return jsonify(ok=True, claimed=[str(x[0]) for x in account(phone).claim()])

    @app.post("/api/accounts/<phone>/online")
    @guarded
    def online(phone):
        return jsonify(ok=True, result=account(phone).wait_online(int(body().get("minutes") or 30)))

    # ---------------- 公开互动 ----------------
    @app.post("/api/accounts/<phone>/comment")
    @guarded
    def comment(phone):
        j = body()
        return jsonify(ok=True, result=account(phone).comment_sofa(j.get("text") or "签到打卡～"))

    @app.post("/api/accounts/<phone>/post")
    @guarded
    def post(phone):
        j = body()
        return jsonify(ok=True, result=account(phone).post_topic(
            j.get("text") or "签到打卡，来报个到～", j.get("topic") or "安泊猜想"))

    # ---------------- 刷经验 ----------------
    @app.post("/api/accounts/<phone>/farm-exp")
    @guarded
    def farm_exp(phone):
        j = body()
        return jsonify(ok=True, result=account(phone).farm_exp(
            max_comments=int(j.get("max_comments") or 20),
            cooldown_seconds=int(j.get("cooldown_seconds") or 60)))

    return app


def main():
    import argparse
    ap = argparse.ArgumentParser(description="vaeplus HTTP 服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--data-dir", default=None)
    a = ap.parse_args()
    create_app(a.data_dir).run(host=a.host, port=a.port, threaded=True)


if __name__ == "__main__":
    main()
