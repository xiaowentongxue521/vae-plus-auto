#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vae+ 服务层：账号存储 / 登录 / 签到 / 任务 / 公开互动 / 刷经验。

给网站（Flask / 其他 HTTP 框架）调用的干净入口。

    from vaeplus import VaeService
    svc = VaeService()                       # 默认 data/
    acc = svc.account("18789641009")        # VaeAccountService
    acc.status()                             # dict（给前端展示）
    acc.daily()                              # 同步跑今日任务
    acc.comment_sofa("签到打卡～")            # 公开评论
    acc.post_topic("签到打卡，来报个到～")      # 带话题发帖（可能被等级门槛挡）

所有方法失败抛 vae_auto.ApiError（带 err_no / err_msg），
用 error_kind() 判断是不是 session_expired / level_too_low / rate_limited。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import vae_auto  # noqa: E402
from vae_auto import ApiError, VaeClient  # noqa: E402

DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_CITY = "北京"
DEFAULT_TOPIC = "安泊猜想"

_scripts = {}


def script(name):
    """加载根目录里的旧脚本模块（ruyi_login / tc_login / vae_public），结果缓存。"""
    if name in _scripts:
        return _scripts[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    _scripts[name] = m
    return m


def error_kind(err) -> str:
    """把 ApiError 粗分类，方便上层决定重登/提示/等待。"""
    code = str(getattr(err, "err_no", "") or "")
    msg = str(getattr(err, "err_msg", "") or "")
    if code == "10000" or "登录身份已经过期" in msg or "请重新登录" in msg:
        return "session_expired"
    if code == "upErArticleLevelLimit":
        return "level_too_low"
    if code == "upErWaitReview":
        return "rate_limited"
    if code == "net" or code == "http":
        return "network"
    return "api_error"


# ---------------------------------------------------------------------------
# 账号 / 会话存储
# ---------------------------------------------------------------------------
class AccountStore:
    """data/device.json + data/accounts/<phone>.json 的简单文件存储。

    一个账号一个 JSON；字段和之前 state.json 一致：
      userId, phone, password, cookie_JSESSID, uvkey, app_v, sys_v, sysModel, terminal, app_o
    """

    def __init__(self, data_dir=None):
        self.dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.accounts_dir = self.dir / "accounts"
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # -- device ---------------------------------------------------------
    def device(self) -> dict:
        f = self.dir / "device.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        # 兼容旧用法：从 ROOT/state.json 抠设备字段
        st = ROOT / "state.json"
        if st.exists():
            s = json.loads(st.read_text(encoding="utf-8"))
            return {k: s.get(k) for k in ("uvkey", "app_v", "sys_v", "sysModel", "terminal", "app_o")
                    if k in s}
        raise FileNotFoundError(f"缺 {f}（device.json: uvkey/app_v/sys_v/sysModel/...）")

    # -- accounts -------------------------------------------------------
    def phones(self):
        return sorted(p.stem for p in self.accounts_dir.glob("*.json"))

    def exists(self, phone) -> bool:
        return (self.accounts_dir / f"{phone}.json").exists()

    def load(self, phone) -> dict:
        f = self.accounts_dir / f"{phone}.json"
        if not f.exists():
            raise KeyError(f"账号不存在: {phone}")
        return json.loads(f.read_text(encoding="utf-8"))

    def save(self, phone, state: dict) -> None:
        f = self.accounts_dir / f"{phone}.json"
        with self._lock:
            tmp = f.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, f)

    def create(self, phone, password) -> dict:
        """新建一个账号槽位（还没登录）：填手机号密码 + 设备模板。"""
        phone = str(phone)
        if self.exists(phone):
            raise ValueError(f"账号已存在: {phone}")
        st = dict(self.device())
        st.update({"phone": phone, "password": password,
                   "userId": "", "cookie_JSESSID": ""})
        self.save(phone, st)
        return st

    def update(self, phone, **fields) -> dict:
        st = self.load(phone)
        st.update(fields)
        self.save(phone, st)
        return st

    def delete(self, phone):
        f = self.accounts_dir / f"{phone}.json"
        if f.exists():
            f.unlink()


# ---------------------------------------------------------------------------
class VaeAccountService:
    """一个 Vae+ 账号的自动化操作。"""

    def __init__(self, store: AccountStore, phone):
        self.store = store
        self.phone = str(phone)

    # -- state / client -------------------------------------------------
    @property
    def state(self) -> dict:
        return self.store.load(self.phone)

    def client(self) -> VaeClient:
        return VaeClient(self.state)

    def _save(self, st):
        self.store.save(self.phone, st)

    # -- 登录 ------------------------------------------------------------
    def login(self) -> dict:
        """全自动登录（ruyijs 过 TCaptcha）→ 写回 JSESSID。可能耗时 ~10-30s。"""
        st = self.state
        ruyi = script("ruyi_login")
        tc = script("tc_login")
        ticket, randstr = ruyi.solve_ticket()
        data, jsess, _ = tc.api_login(ticket, randstr, st["phone"], st["password"], st)
        if not data.get("state"):
            raise ApiError(data.get("errNo", "login_failed"), data.get("errMsg", "登录失败"))
        res = data.get("result") or {}
        user = res.get("userInfo") or {}
        cookie = jsess or res.get("saveKey")
        if not cookie:
            raise ApiError("no_cookie", "登录响应里没有 JSESSID")
        st["cookie_JSESSID"] = cookie
        if user.get("userId") or user.get("id"):
            st["userId"] = str(user.get("userId") or user.get("id"))
        self._save(st)
        return {"ok": True, "userId": st.get("userId"), "name": user.get("name"),
                "cookie": cookie[:8] + "..."}

    def ensure_session(self) -> dict:
        """检查 cookie 还活着；过期就自动重新登录。"""
        try:
            self.client().record()
            return {"ok": True, "relogin": False}
        except ApiError as e:
            if error_kind(e) != "session_expired":
                raise
            r = self.login()
            return {"ok": True, "relogin": True, "login": r}

    # -- 查询 ------------------------------------------------------------
    def userinfo(self, c: VaeClient | None = None) -> dict:
        c = c or self.client()
        r = c.post("/USER_HOME/getUserInfo.json", loginUserId=c.uid)
        return (r.get("result") or {}).get("userInfo") or {}

    def status(self) -> dict:
        """一次拿齐前端要显示的东西：签到、任务、等级。"""
        c = self.client()
        rec = c.record()
        tl = c.tasks()
        u = self.userinfo(c)
        return {
            "phone": self.phone,
            "userId": self.state.get("userId"),
            "name": u.get("name"),
            "level": u.get("level"),
            "expScore": u.get("expScore"),
            "levelStatus": u.get("levelStatus"),
            "vbi": u.get("vbi"),
            "signToday": (rec.get("signRecord") or {}).get("signToday"),
            "continuity": (rec.get("signRecord") or {}).get("continuity"),
            "totalCount": (rec.get("signRecord") or {}).get("totalCount"),
            "taskRate": rec.get("taskProress"),
            "tasks": tl.get("taskList") or [],
            "progressTasks": tl.get("progressTask") or {},
            "taskProgress": tl.get("progress") or {},
            "watchAdCount": rec.get("watchAdCount"),
        }

    def tasks(self) -> dict:
        return self.client().tasks()

    def record(self) -> dict:
        return self.client().record()

    # -- 每日任务 --------------------------------------------------------
    def sign(self) -> dict:
        c = self.client()
        sr = (c.record().get("signRecord") or {})
        if sr.get("signToday"):
            return {"ok": True, "already": True}
        r = c.sign()
        return {"ok": True, "already": False, "result": r.get("result")}

    def claim(self) -> list:
        """领所有 canReceive 的任务奖（含进度奖）。返回领到的列表。"""
        return vae_auto.claim_ready(self.client())

    def daily(self, wait_online_seconds: int = 0) -> dict:
        """今日全流程：签到 → 领奖 → 排行/分享/唱歌/点赞 → 领奖（可选等在线）。"""
        c = self.client()
        before = self.userinfo(c)
        vae_auto.do_sign(c)
        vae_auto.claim_ready(c)
        vae_auto.do_rank(c)
        vae_auto.do_share(c)
        vae_auto.do_sing(c)
        vae_auto.do_like(c)
        claimed = vae_auto.claim_ready(c)
        if wait_online_seconds:
            vae_auto.wait_online(c, minutes=max(1, wait_online_seconds // 60))
            vae_auto.claim_ready(c)

        after = self.userinfo(c)
        st = self.status()
        return {
            "ok": True,
            "expBefore": before.get("expScore"), "expAfter": after.get("expScore"),
            "levelBefore": before.get("level"), "levelAfter": after.get("level"),
            "claimed": [str(x[0]) for x in (claimed or [])],
            "taskProgress": st.get("taskProgress"),
            "signToday": st.get("signToday"),
        }

    def wait_online(self, minutes: int = 30) -> dict:
        c = self.client()
        vae_auto.wait_online(c, minutes=minutes)
        vae_auto.claim_ready(c)
        return self.status().get("taskProgress")

    # -- 公开互动 --------------------------------------------------------
    def comment_sofa(self, text: str = "签到打卡～", city: str = DEFAULT_CITY) -> dict:
        """在 reviewCount==0 的别人的帖子下发首评（任务 212）。"""
        c = self.client()
        d = c.post("/ARTICLE/articleHomePage.json", page="1")["result"]
        target = next((a for a in (d.get("articleList") or [])
                       if a.get("reviewCount", 0) == 0 and str(a.get("addUserId")) != c.uid), None)
        if not target:
            raise ApiError("no_target", "没找到 reviewCount==0 的帖子")
        r = c.post("/REVIEW/postNewReview.json",
                   mainId=str(target["id"]), reviewId="", content=text,
                   mode="article", hiddenCity="1", sysAddress=city)
        res = r.get("result") or {}
        return {"ok": True, "articleId": target["id"], "reviewId": res.get("id"),
                "floor": res.get("floor"), "sofa": res.get("floor") == 1}

    def post_topic(self, text: str, topic: str = DEFAULT_TOPIC, city: str = DEFAULT_CITY) -> dict:
        """带话题发文字帖（任务 211）。等级不够时抛 ApiError(upErArticleLevelLimit)。"""
        c = self.client()
        topics = c.post("/BASE_INFO/getTopicLatest.json").get("result") or []
        t = next((x for x in topics if x.get("name") == topic), None)
        if not t:
            raise ApiError("topic_not_found", f"找不到话题 {topic}")
        content = [{"type": 1, "content": text},
                   {"type": 0, "content": json.dumps({"bgColor": "#FFFFFF", "bgImage": ""})}]
        params = dict(type="7", hiddenCity="0", channelId=str(t["id"]), reviewType="0",
                      secureType="0", content=json.dumps(content, ensure_ascii=False),
                      sysAddress=city, showSquare="1")
        r = c.post("/ARTICLE/postNewArticle.json", **params)
        return {"ok": True, "topic": t["name"], "topicId": t["id"], "result": r.get("result")}

    # -- 刷经验（评论 +2/次，约 60s 冷却，20 次/天上限） --------------------
    def farm_exp(self, max_comments: int = 20, cooldown_seconds: int = 60,
                 city: str = DEFAULT_CITY) -> dict:
        """循环发表评论涨经验；到今日上限（exp 不再涨）自动停。"""
        c = self.client()
        u0 = self.userinfo(c)
        start_level, start_exp = u0.get("level"), u0.get("expScore")
        done = 0
        hits = 0
        while done < max_comments and hits < max_comments * 3:
            hits += 1
            before = self.userinfo(c).get("expScore")
            try:
                d = c.post("/ARTICLE/articleHomePage.json", page=str(1 + (hits % 3)))["result"]
                arts = [a for a in (d.get("articleList") or []) if str(a.get("addUserId")) != c.uid]
                if not arts:
                    break
                a = arts[hits % len(arts)]
                c.post("/REVIEW/postNewReview.json", mainId=str(a["id"]), reviewId="",
                       content="签到打卡～", mode="article", hiddenCity="1", sysAddress=city)
            except ApiError as e:
                if error_kind(e) == "rate_limited":
                    time.sleep(15)       # 冷却，等一会重试
                    continue
                raise
            done += 1
            after = self.userinfo(c).get("expScore")
            if after is not None and before is not None and after <= before:
                break                    # 今日评论经验上限（或其它原因没涨）
            time.sleep(cooldown_seconds)
        u1 = self.userinfo(c)
        return {"ok": True, "comments": done, "levelBefore": start_level,
                "levelAfter": u1.get("level"), "expBefore": start_exp,
                "expAfter": u1.get("expScore")}


# ---------------------------------------------------------------------------
class VaeService:
    """多账号入口：管理 AccountStore + 每个手机号一个 VaeAccountService。"""

    def __init__(self, data_dir=None):
        self.store = AccountStore(data_dir)

    def accounts(self):
        return self.store.phones()

    def account(self, phone) -> VaeAccountService:
        return VaeAccountService(self.store, phone)

    def add_account(self, phone, password) -> dict:
        """新建账号并登录。已存在则只更新密码。"""
        phone = str(phone)
        if self.store.exists(phone):
            self.store.update(phone, password=password)
        else:
            self.store.create(phone, password)
        return self.account(phone).login()
