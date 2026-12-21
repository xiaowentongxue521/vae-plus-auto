#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vae+（许嵩官方粉丝社区 App，com.taihe.fans v2.6.8）每日自动签到 / 自动任务脚本。

用法（在本目录）:
    python3 vae_auto.py status            # 看今天签到状态 + 任务进度
    python3 vae_auto.py sign              # 每日签到
    python3 vae_auto.py daily             # 签到 + 自动做任务 + 领奖
    python3 vae_auto.py daily --wait-online 1800   # 另加等待“在线半小时”任务
    python3 vae_auto.py tasks             # 只看任务清单
    python3 vae_auto.py claim             # 领所有可领的奖励
    python3 vae_auto.py rank              # 看排行榜（任务 205）
    python3 vae_auto.py share             # 分享任务（任务 206）
    python3 vae_auto.py chat              # 许老师对话（任务 207）
    python3 vae_auto.py like              # 赞别人帖子（任务 210）
    python3 vae_auto.py online --minutes 35

会话：state.json（由已登录手机 App 导出的 JSESSID / userId / uvkey）。
    密码直登会被腾讯 TCaptcha 拦下（服务端 errNo=upErcaptcha100），
    所以脚本复用 App 的登录会话；会话失效时去手机上重新登录一次，
    然后更新 state.json 的 cookie_JSESSID 即可。

接口行为全部来自 App v2.6.8 反编译 + 实测（2026-12-21，账号 559449）。
只用标准库，无第三方依赖。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import random
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = "https://api1.starfans.com"
HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "state.json"
LOG_FILE = HERE / "logs" / "vae_auto.log"

ALPHANUM = string.ascii_lowercase + string.digits


class ApiError(Exception):
    def __init__(self, err_no, err_msg):
        super().__init__(f"[{err_no}] {err_msg}")
        self.err_no = err_no
        self.err_msg = err_msg

    @property
    def session_expired(self):
        # 登录态失效 / 被踢 / 未登录时服务端返回的 errNo 不固定，统一按文案兜底提示
        s = (self.err_msg or "")
        return ("登录" in s and ("失效" in s or "过期" in s or "请重新" in s)) or \
               "token" in s.lower() or "not login" in s.lower()


def log(msg):
    line = f"[{datetime.now().strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line)
    try:
        LOG_FILE.parent.mkdir(exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_state():
    if not STATE_FILE.exists():
        raise SystemExit(f"缺少 {STATE_FILE}，先放一份已登录会话的 state.json")
    st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    missing = [k for k in ("userId", "cookie_JSESSID", "uvkey") if not st.get(k)]
    if missing:
        raise SystemExit(f"state.json 缺少字段: {missing}")
    return st


class VaeClient:
    """最小化的 Vae+ HTTP 客户端。模拟 OkHttpHelper 的签名字段。"""

    def __init__(self, state):
        self.state = state
        self.uid = str(state["userId"])
        self.cookie = state["cookie_JSESSID"].strip().removeprefix("JSESSID=")

    # ---- 请求签名 ---------------------------------------------------------
    @staticmethod
    def signed(params):
        """对应 RequestParams.getParams(true, true)：TreeMap 排序拼接 + '#xusong#' 的 MD5。"""
        p = {k: str(v) for k, v in params.items()}
        p["_authOnce"] = "".join(random.choice(ALPHANUM) for _ in range(40))
        material = "&".join(f"{k}={p[k]}" for k in sorted(p)) + "#xusong#"
        p["_authKey"] = hashlib.md5(material.encode("utf-8")).hexdigest()
        return p

    def _public(self):
        st = self.state
        return {
            "sys_v": st.get("sys_v", "35"),
            "app_v": st.get("app_v", "2.6.8"),
            "terminal": st.get("terminal", "android"),
            "self_userid": self.uid,
            "uvkey": st["uvkey"],          # App 里是 cacheString() 处理后的加密 IMEI
            "app_o": st.get("app_o", "0"),
            "sysModel": st.get("sysModel", "23013RK75C"),
        }

    # ---- 底层请求 ---------------------------------------------------------
    def post(self, path, **params):
        payload = self._public()
        payload["loginUserId"] = self.uid
        payload.update({k: str(v) for k, v in params.items()})
        payload = self.signed(payload)
        body = urllib.parse.urlencode(payload).encode()
        req = urllib.request.Request(
            BASE + path,
            data=body,
            headers={
                "Cookie": "JSESSID=" + self.cookie,
                "User-Agent": "okhttp/3.12.0",
                "Accept-Encoding": "gzip",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                data = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ApiError("http", f"HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise ApiError("net", str(e)) from e
        if not data.get("state"):
            raise ApiError(data.get("errNo", "?"), data.get("errMsg", "接口失败"))
        return data

    # ---- 业务接口 ---------------------------------------------------------
    def record(self):
        r = self.post("/USER_HOME/getRecord.json")["result"]
        return r

    def tasks(self):
        r = self.post("/GAME/getTaskList.json")["result"]
        return r

    def sign(self):
        return self.post("/USER_HOME/addRecord.json")

    def claim(self, task_key):
        r = self.post("/GAME/completeTask.json", taskKey=task_key)
        return r.get("result")


# ---------------------------------------------------------------------------
# 展示
# ---------------------------------------------------------------------------
def fmt_progress(t):
    p = t.get("progress") or {}
    return f"{p.get('now', '-')}/{p.get('max', '-')}"


def show_status(c: VaeClient):
    rec = c.record()
    sr = rec.get("signRecord") or {}
    print("== 签到 ==")
    print(f"  今日已签: {sr.get('signToday')}  连续 {sr.get('continuity')} 天  累计 {sr.get('totalCount')} 天  今日排名 {sr.get('rank')}")
    tp = rec.get("taskProress") or {}
    print(f"  任务完成度: {tp.get('rate')}%  红点: {tp.get('hotPoint')}  今日剩余看广告次数: {rec.get('watchAdCount')}")
    show_tasks(c)


def show_tasks(c: VaeClient):
    tl = c.tasks()
    print("== 每日任务 ==")
    for t in tl.get("taskList") or []:
        flag = "已完成" if t.get("receiveReward") else ("可领奖" if t.get("canReceive") else ("待完成" if not t.get("complete") else "已达成(未领)"))
        print(f"  {t['taskKey']:>4} {t['name']:<18} {flag:<6} {fmt_progress(t):<10} 奖励 vbi={t.get('vbiReward')} exp={t.get('expReward')} score={t.get('scoreReward')}")
    for name in ("half", "full"):
        t = (tl.get("progressTask") or {}).get(name)
        if t:
            flag = "已领" if t.get("receiveReward") else ("可领" if t.get("canReceive") else "")
            print(f"  进度任务 {t['taskKey']} {t['name']:<12} {flag} {fmt_progress(t)} 奖励 score={t.get('scoreReward')}")
    p = tl.get("progress") or {}
    print(f"  ---- {p.get('showRate')}  completeTask={p.get('completeTask')}/{p.get('totalTask')}")


# ---------------------------------------------------------------------------
# 动作
# ---------------------------------------------------------------------------
def do_sign(c: VaeClient):
    sr = c.record().get("signRecord") or {}
    if sr.get("signToday"):
        log("签到：今天已经签过了")
        return False
    r = c.sign()
    res = r.get("result") or {}
    log(f"签到成功: +{res.get('addExp')} exp, 连续 {res.get('continuity')} 天, 累计 {res.get('totalCount')} 天")
    return True


def claim_ready(c: VaeClient):
    """领所有 canReceive 的奖励（含 201 等任务和 50%/100% 进度奖）。"""
    got = []
    for _ in range(20):
        tl = c.tasks()
        ready = [t for t in (tl.get("taskList") or []) if t.get("canReceive") and not t.get("receiveReward")]
        for k, t in (tl.get("progressTask") or {}).items():
            if t.get("canReceive") and not t.get("receiveReward"):
                ready.append(t)
        if not ready:
            break
        for t in ready:
            try:
                res = c.claim(t["taskKey"])
                got.append((t["taskKey"], t["name"], res))
                log(f"领奖成功 {t['taskKey']} {t['name']}: {res}")
            except ApiError as e:
                log(f"领奖失败 {t['taskKey']} {t['name']}: {e}")
                if e.session_expired:
                    raise
        # 再拉一次，可能新增可领（比如领完 50% 后）
    return got


def _task(c, key):
    for t in c.tasks().get("taskList") or []:
        if t.get("taskKey") == str(key):
            return t
    return None


def do_rank(c: VaeClient):
    t = _task(c, 205)
    if t and t.get("complete"):
        log("排行榜任务：已完成")
        return
    c.post("/RANK/getRankHomePage.json")
    t = _task(c, 205)
    log(f"排行榜任务：{fmt_progress(t)} complete={t.get('complete')}")


def do_share(c: VaeClient):
    t = _task(c, 206)
    if t and t.get("complete"):
        log("分享任务：已完成")
        return
    c.post("/USER/shareExp.json")
    t = _task(c, 206)
    log(f"分享任务：{fmt_progress(t)} complete={t.get('complete')}")


def do_sing(c: VaeClient, max_sessions=8):
    """许老师对话：按脚本选答案走完对话；action=xs_sing_* 就是“唱歌”。"""
    t = _task(c, 207)
    if t and t.get("complete"):
        log("唱歌任务：已完成")
        return
    for s in range(max_sessions):
        t = _task(c, 207)
        if t and t.get("complete"):
            break
        try:
            r = c.post("/ASSISTANT/chat.json", type=1).get("result") or {}
        except ApiError as e:
            log(f"聊天失败: {e}")
            return
        if not r:
            log("聊天：返回空")
            return
        log(f"对话开始：{str(r.get('content'))[:40]}  ({r.get('action')}) 剩余 {r.get('chatCount2')}")
        if str(r.get("action", "")).startswith("xs_sing"):
            log("  >>> 触发唱歌 xs_sing")
        steps = 0
        while str(r.get("chatType")) != "2" and str(r.get("isEnd")) != "1" and steps < 20:
            al = r.get("answerList") or []
            if not al:
                break
            a = al[(s + steps) % len(al)]
            try:
                r = c.post("/ASSISTANT/chat.json", type=1,
                           mainChatId=r.get("mainChatId"), chatId=r.get("chatId"),
                           answerId=a.get("point")).get("result") or {}
            except ApiError as e:
                log(f"对话中失败: {e}")
                break
            if not r:
                break
            if str(r.get("action", "")).startswith("xs_sing"):
                log(f"  >>> 触发唱歌 xs_sing：{str(r.get('content'))[:40]}")
            steps += 1
        t = _task(c, 207)
        log(f"第 {s + 1} 轮对话后：唱歌任务 {fmt_progress(t)} complete={t.get('complete')}")
        if t and t.get("complete"):
            break


def do_like(c: VaeClient, need=None):
    """赞别人帖子：从文章流里挑别人发的、未点赞的 article，targetType=article。"""
    t = _task(c, 210)
    if t and t.get("complete"):
        log("点赞任务：已完成")
        return
    if need is None:
        need = int((t or {}).get("progress", {}).get("max", 10)) - int((t or {}).get("progress", {}).get("now", 0))
    done = 0
    for page in range(1, 6):
        if done >= need:
            break
        arts = c.post("/ARTICLE/articleHomePage.json", page=page).get("result", {}).get("articleList") or []
        if not arts:
            break
        for a in arts:
            if done >= need:
                break
            if str(a.get("addUserId")) == c.uid or a.get("userDingFlag"):
                continue
            try:
                c.post("/DIGG/postNewDigg.json", targetType="article", targetId=a["id"], type=1)
            except ApiError as e:
                log(f"点赞失败 {a['id']}: {e}")
                continue
            done += 1
            log(f"已点赞 article {a['id']} ({str(a.get('title'))[:20]})  {done}/{need}")
            time.sleep(0.8)
    t = _task(c, 210)
    log(f"点赞任务：{fmt_progress(t)} complete={t.get('complete')}")
    return done


def wait_online(c: VaeClient, minutes=35, interval=60):
    """在线半小时任务：轮询任务进度直到完成。app 保持前台会累计在线时长。"""
    deadline = time.time() + minutes * 60
    last = None
    while time.time() < deadline:
        t = _task(c, 208)
        if not t:
            log("找不到 208 任务")
            return
        now = t.get("progress", {}).get("now")
        if t.get("complete"):
            log(f"在线任务已完成：{fmt_progress(t)}")
            return
        if now != last:
            log(f"在线进度：{fmt_progress(t)}")
            last = now
        time.sleep(interval)
    log(f"在线任务仍未完成：{fmt_progress(_task(c, 208))}")


def do_daily(c: VaeClient, wait_online_seconds=0):
    do_sign(c)
    claim_ready(c)
    do_rank(c)
    do_share(c)
    do_sing(c)
    do_like(c)
    claim_ready(c)
    if wait_online_seconds:
        wait_online(c, minutes=max(1, wait_online_seconds // 60))
        claim_ready(c)
    show_status(c)


# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="Vae+ 自动签到 / 自动任务")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sub.add_parser("tasks")
    sub.add_parser("sign")
    sub.add_parser("claim")
    sub.add_parser("rank")
    sub.add_parser("share")
    sub.add_parser("chat")
    sub.add_parser("like")
    p_online = sub.add_parser("online")
    p_online.add_argument("--minutes", type=int, default=35)
    p_daily = sub.add_parser("daily")
    p_daily.add_argument("--wait-online", type=int, default=0,
                         help="等待在线任务的秒数（默认 0 = 不等）")

    args = ap.parse_args(argv)
    c = VaeClient(load_state())

    try:
        if args.cmd in (None, "status"):
            show_status(c)
        elif args.cmd == "tasks":
            show_tasks(c)
        elif args.cmd == "sign":
            do_sign(c)
        elif args.cmd == "claim":
            claim_ready(c)
        elif args.cmd == "rank":
            do_rank(c); claim_ready(c)
        elif args.cmd == "share":
            do_share(c); claim_ready(c)
        elif args.cmd == "chat":
            do_sing(c); claim_ready(c)
        elif args.cmd == "like":
            do_like(c); claim_ready(c)
        elif args.cmd == "online":
            wait_online(c, args.minutes); claim_ready(c)
        elif args.cmd == "daily":
            do_daily(c, args.wait_online)
    except ApiError as e:
        log(f"接口失败: {e}")
        if e.session_expired:
            log("会话可能失效：请到手机 Vae+ 里重新登录，然后把 state.json 的 cookie_JSESSID 换成新的。")
        sys.exit(1)


if __name__ == "__main__":
    main()
