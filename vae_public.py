#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vae+ 公开互动：抢评论沙发 (212) / 带话题发帖 (211)。

数据来自 App 反编译：
  * 评论：POST /REVIEW/postNewReview.json
      mainId=<articleId>, reviewId="", content=<文字>, mode="article",
      hiddenCity="1", sysAddress=<city>            （App: ReViewUtils.review -> ApiUtil.review）
      返回 result.floor == 1 就是“沙发”（第一个评论）。
  * 发帖：POST /ARTICLE/postNewArticle.json
      type=7（文字贴）, channelId=<话题 id>, reviewType="0", secureType="0",
      showSquare="1", hiddenCity="0",
      content=[{"type":1,"content":"<正文>"},{"type":0,"content":"{\\"bgColor\\":\\"#FFFFFF\\",\\"bgImage\\":\\"\\"}"}],
      sysAddress=<city>                              （App: TextPublishActivity.publishArticle）
      ⚠️ 服务端有等级门槛：等级不足会返回 errNo=upErArticleLevelLimit
         "等级不足不可继续发帖,评论、分享、赞等可以增长等级经验"

用法:
    python3 vae_public.py comment --text "签到打卡～"
    python3 vae_public.py post --text "签到打卡，来报个到～" --topic 安泊猜想
    python3 vae_public.py post --text "..." --dry-run   # 只打印 payload
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

DEFAULT_CITY = "北京"


def _va():
    spec = importlib.util.spec_from_file_location("vae_auto", HERE / "vae_auto.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def find_sofa_target(c):
    """找一个 reviewCount==0 的、别人的帖子（这样评论 floor 一定是 1）。"""
    d = c.post("/ARTICLE/articleHomePage.json", page="1")["result"]
    for a in d.get("articleList") or []:
        if a.get("reviewCount", 0) == 0 and str(a.get("addUserId")) != c.uid:
            return a
    return None


def comment_sofa(c, text, city=DEFAULT_CITY):
    a = find_sofa_target(c)
    if not a:
        print("没找到 reviewCount==0 的帖子")
        return None
    print(f"目标帖子: {a['id']}（作者 {a.get('addUserId')}，reviewCount=0）")
    r = c.post("/REVIEW/postNewReview.json",
               mainId=str(a["id"]), reviewId="", content=text,
               mode="article", hiddenCity="1", sysAddress=city)
    res = r.get("result") or {}
    print(f"评论成功: id={res.get('id')} floor={res.get('floor')} content={res.get('content')!r}")
    if res.get("floor") == 1:
        print("✅ 抢到沙发（floor=1）")
    return res


def post_text_topic(c, text, topic="安泊猜想", city=DEFAULT_CITY, dry_run=False):
    topics = c.post("/BASE_INFO/getTopicLatest.json").get("result") or []
    t = next((x for x in topics if x.get("name") == topic), None)
    if not t:
        print("没找到话题:", topic)
        return None
    content = [{"type": 1, "content": text},
               {"type": 0, "content": json.dumps({"bgColor": "#FFFFFF", "bgImage": ""})}]
    params = dict(type="7", hiddenCity="0", channelId=str(t["id"]), reviewType="0",
                  secureType="0", content=json.dumps(content, ensure_ascii=False),
                  sysAddress=city, showSquare="1")
    print("话题:", t["id"], t["name"])
    if dry_run:
        print(json.dumps(params, ensure_ascii=False)[:1200])
        return params
    try:
        r = c.post("/ARTICLE/postNewArticle.json", **params)
        print("发帖成功:", json.dumps(r, ensure_ascii=False)[:400])
        return r
    except Exception as e:
        print("发帖失败:", e)
        return None


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    pc = sub.add_parser("comment")
    pc.add_argument("--text", default="签到打卡～")
    pc.add_argument("--city", default=DEFAULT_CITY)
    pp = sub.add_parser("post")
    pp.add_argument("--text", default="签到打卡，来报个到～")
    pp.add_argument("--topic", default="安泊猜想")
    pp.add_argument("--city", default=DEFAULT_CITY)
    pp.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        return

    va = _va()
    c = va.VaeClient(va.load_state())
    if a.cmd == "comment":
        comment_sofa(c, a.text, a.city)
    elif a.cmd == "post":
        post_text_topic(c, a.text, a.topic, a.city, a.dry_run)


if __name__ == "__main__":
    main()
