#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""python3 -m vaeplus —— 新服务层的命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys

from .service import VaeService


def out(x):
    print(json.dumps(x, ensure_ascii=False, indent=2))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m vaeplus")
    ap.add_argument("--phone", default=None, help="手机号（默认取 data/accounts 里第一个）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("accounts")
    sub.add_parser("status")
    sub.add_parser("login")
    sub.add_parser("ensure-session")
    sub.add_parser("sign")
    sub.add_parser("claim")
    p = sub.add_parser("daily")
    p.add_argument("--wait-online", type=int, default=0)
    p = sub.add_parser("online")
    p.add_argument("--minutes", type=int, default=30)
    p = sub.add_parser("comment")
    p.add_argument("--text", default="签到打卡～")
    p = sub.add_parser("post")
    p.add_argument("--text", default="签到打卡，来报个到～")
    p.add_argument("--topic", default="安泊猜想")
    p = sub.add_parser("farm-exp")
    p.add_argument("--max-comments", type=int, default=20)
    p.add_argument("--cooldown", type=int, default=60)

    a = ap.parse_args(argv)
    svc = VaeService()

    if a.cmd == "accounts":
        out(svc.accounts())
        return 0

    phone = a.phone or (svc.accounts()[0] if svc.accounts() else None)
    if not phone:
        print("还没有账号，先 python3 -m vaeplus accounts / 用 Flask 接口添加", file=sys.stderr)
        return 1
    acc = svc.account(phone)

    if a.cmd == "status":
        out(acc.status())
    elif a.cmd == "login":
        out(acc.login())
    elif a.cmd == "ensure-session":
        out(acc.ensure_session())
    elif a.cmd == "sign":
        out(acc.sign())
    elif a.cmd == "claim":
        out([str(x[0]) for x in acc.claim()])
    elif a.cmd == "daily":
        out(acc.daily(wait_online_seconds=a.wait_online))
    elif a.cmd == "online":
        out(acc.wait_online(a.minutes))
    elif a.cmd == "comment":
        out(acc.comment_sofa(a.text))
    elif a.cmd == "post":
        out(acc.post_topic(a.text, a.topic))
    elif a.cmd == "farm-exp":
        out(acc.farm_exp(a.max_comments, a.cooldown))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
