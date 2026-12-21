# Vae+ 自动签到 / 自动挂机

> **已上线（2026-12-21）**
> - 管理页：https://instantdata.icu/vae/ （复用 InstantData 后台的 wf_admin_session 登录）
> - 入口：UCloud `instantdata.icu` 的 `/vae/*` → SSH 隧道 → 阿里云 47.116.21.90 的 vaeplus（127.0.0.1:18500）
> - InstantData 管理后台 `/wtrinfo/admin` 侧栏已加「Vae+ 账号」标签（iframe 内嵌 /vae/）
> - 部署细节/回滚：`deploy/DEPLOY.md`
> - 源码：https://github.com/xiaowentongxue521/vae-plus-auto （别的代码改动在 wayfair-api 仓库）


对象：许嵩官方粉丝 App **Vae+**（`com.taihe.fans` v2.6.8，Android）。
账号：18789641009（userId `559449`，昵称“酒歌哥”）。
工作日期：2026-12-21（实测）。

## 实测成果（今天）

已经用脚本把今天能做的都跑了一遍（全部通过 `https://api1.starfans.com` 的 App 私有接口）：

| 任务 | 结果 |
|---|---|
| 每日签到 `/USER_HOME/addRecord.json` | ✅ 成功，+3 exp，连续 1 天 |
| 201 每日登录 | ✅ 已领 +50 vbi |
| 205 看 1 次排行榜 | ✅ 已领 +50 vbi |
| 206 分享 1 次 | ✅ 已领 +50 vbi（还涨了 exp，升到 Lv.2） |
| 207 许老师为你唱歌 3 次 | ✅ 已领 +50 vbi（对话分支触发 `xs_sing_*`） |
| 210 赞别人帖子 10 次 | ✅ 已领 +50 vbi（`targetType=article`） |
| 301 50% 进度任务 | ✅ 已领 +1 score |
| 208 在线半小时 | ✅ 已领 +50 vbi（17:57 完成 1800/1800；电脑端轮询就能涨，见下） |
| 211 带话题发帖 1 条 | ⛔ 试了：服务端拒绝 `upErArticleLevelLimit`“等级不足不可继续发帖”（账号 Lv.4） |
| 212 抢评论沙发 1 次 | ✅ 已领 +50 vbi（在帖子 33250590 发首评，floor=1） |
| 302 100% 进度任务 | 87.5/100（7/8 完成）；只剩 211 被等级门槛挡住 |

签到 + 7 个任务（201/205/206/207/208/210/212）+ 50% 进度奖励已到账（脚本日志在 `logs/vae_auto.log`）。

## 网站接入：vaeplus 服务层

```
vaeplus/
  service.py     VaeService / VaeAccountService / AccountStore / error_kind
  web.py         Flask 示例 API（create_app）
  __main__.py    python3 -m vaeplus <cmd>
data/
  device.json    设备固定字段（uvkey / app_v / sys_v / sysModel ...）
  accounts/<phone>.json   每账号一份：phone、password、cookie_JSESSID、userId...
```

Python 调用：

```python
from vaeplus import VaeService
svc = VaeService()                   # 默认 data/
acc = svc.account("18789641009")
acc.status()                         # 给前端：等级/经验/签到/任务列表
acc.daily()                          # 今日任务全流程（可加 wait_online_seconds=1800）
acc.login()                          # ruyijs 过 TCaptcha 重新登录
acc.comment_sofa("签到打卡～")         # 公开首评
acc.post_topic("签到打卡，来报个到～", "安泊猜想")
acc.farm_exp(20, 60)                  # 评论刷经验：最多20条，冷却60s
```

HTTP（Flask 示例）：

```bash
python3 -m vaeplus.web --port 8000
# GET  /api/health
# GET  /api/accounts
# POST /api/accounts                         {phone, password}
# GET  /api/accounts/<phone>/status
# POST /api/accounts/<phone>/login
# POST /api/accounts/<phone>/daily           {wait_online_seconds?}
# POST /api/accounts/<phone>/sign
# POST /api/accounts/<phone>/claim
# POST /api/accounts/<phone>/comment         {text?}
# POST /api/accounts/<phone>/post            {text?, topic?}
# POST /api/accounts/<phone>/farm-exp        {max_comments?, cooldown_seconds?}
# POST /api/accounts/<phone>/online          {minutes?}
```

命令行：`python3 -m vaeplus status|login|daily|sign|claim|comment|post|farm-exp|online [--phone ...]`

需要上生产注意：
- `login()` 会起 ruyijs 过验证码，10~30 秒；`daily/farm-exp/online` 可能几分钟 → **把长任务丢到队列/后台线程，HTTP 只返回 job id**
- 失败是 `ApiError`，`error_kind(e)` → `session_expired`（可自动 `ensure_session()` 重登）/ `level_too_low` / `rate_limited` / `network`
- 这是示例，不带鉴权；上线要自己加登录态、HTTPS、限流；`data/accounts/*.json` 里是明文密码，要加密/放私有盘

## 文件## 文件

| 文件 | 用途 |
|---|---|
| `vae_run.py` | **一条命令**：账号密码 → 自动登录(ruyijs+ddddocr) → 签到 → 日常任务 |
| `vae_auto.py` | 主脚本：签到、任务、领奖、许老师对话、点赞、等在线时长 |
| `ruyi_login.py` | **纯代码登录（推荐，无浏览器）**：ruyijs（Firefox JS 引擎）过 TCaptcha → ticket → 登录接口 |
| `tc_login.py` | 纯代码登录（headless Chrome 版）：Chrome 开 TCaptcha → 取 #slideBg/#slideBlock 原图 → ddddocr → CDP 触摸拖动 → ticket → 登录接口 |
| `phone_login.py` | 全自动登录（adb 版）：adb 操作 App → 自动过 TCaptcha 滑块 → 刷新 state.json |
| `refresh_from_phone.py` | 用 adb + root 从手机 App 的 shared_prefs 刷新 state.json（会话） |
| `vendor/` | ddddocr + onnxruntime + opencv 等（pip --target 装的） |
| `state.json` | 会话 + 账号（cookie JSESSID / userId / uvkey / 手机号 / 密码），权限 600 |
| `probe.py` | 调试用的小工具（签名 + 发一个请求） |
| `jadx/`、`apktool_res/`、`devdump/`、`apk/` | 静态分析素材（Vae+ 2.6.8 APK 及反编译结果） |

## 一键：给账号密码 → 登录 → 签到 → 做任务

```bash
python3 vae_run.py --phone 18789641009 --password 123qwe
python3 vae_run.py --phone ... --password ... --wait-online 1800   # 顺带等在线半小时
python3 vae_run.py --skip-login      # 已有会话，只做每日任务（=vae_auto.py daily）
python3 vae_run.py --login-only      # 只验证登录
```

流程：更新 state.json 的 phone/password → ruyi_login.solve_ticket()（ruyijs 过 TCaptcha）
→ tc_login.api_login() → 写 cookie → vae_auto.do_daily()。

实测：`vae_run.py --phone 18789641009 --password 123qwe` 跑通：
ticket OK → 登录成功 → 今日已签=True → 显示 5/8 已完成（已领的自动跳过）。

## 用法

```bash
cd /Users/aran/crawler-api/vae-plus-auto

python3 vae_auto.py status          # 看今天签到/任务进度
python3 vae_auto.py daily           # 每日：签到 → 自动做任务 → 领奖
python3 vae_auto.py daily --wait-online 1800   # 顺带等“在线半小时”并领奖
python3 vae_auto.py sign            # 只签到
python3 vae_auto.py claim           # 只领可领的奖励
python3 vae_auto.py rank            # 看1次排行榜（205）
python3 vae_auto.py share           # 分享任务（206）
python3 vae_auto.py chat            # 许老师对话，唱到 3 次为止（207）
python3 vae_auto.py like            # 赞别人帖子，补到 10 个（210）
python3 vae_auto.py online --minutes 25        # 轮询在线任务直到完成
```

重复执行是安全的：已签/已完成/已领的会被跳过，不会重复领。
`like` 只挑 `addUserId != 559449` 且 `userDingFlag == false` 的 article（帖子），不会赞自己。

## 全自动登录（推荐）：ruyi_login.py — ruyijs，不需要浏览器

```bash
python3 ruyi_login.py
```

**不用无头 Chrome 也行**：ruyijs 0.4.5 是 Firefox 的 SpiderMonkey JS 引擎 + Necko 网络栈，
没有窗口/渲染，纯 Python 调。流程和 Chrome 版一模一样，只是把 CDP 换成了 ruyijs Context：

1. `Context.load_page(TC_URL, html)` 载入 `TCaptcha.js`；`ctx.eval(...)` 里 `new TencentCaptcha(appid, cb).show()`
2. 验证码 iframe 的 DOM 从 host eval 直接读（ruyijs 的 eval 是特权，跨域 `contentDocument` 也可读）：
   `document.querySelector('iframe').contentDocument.getElementById('slideBg')` …
3. 取图：`contentWindow.fetch(src).arrayBuffer()` → `btoa` → Python（和 Chrome 版一样）
4. `ddddocr slide_match(block, bg, simple_target=False)` → `target_x` → `dx`
5. 滑动：`ctx.dispatch_input('mousedown' / 'mousemove' / 'mouseup', target=thumb 元素表达式, clientX=…, clientY=…, buttons=…)`
   —— ruyijs 的“可信输入”事件，20 步 mousemove → mouseup
6. `window.__tc_res` → `{ret:0, ticket, randstr}` → `/USER/loginVsPass.json` → JSESSID → state.json

坑：ruyijs 的 Necko 子进程是 `python -I -B -m ruyijs_necko.oneshot` 起的，
`-I` 会忽略 PYTHONPATH → `No module named ruyijs_necko`。
脚本会生成 `vendor/ruyijs_necko_python.sh` 当 `RUYIJS_NECKO_PYTHON`：去掉 `-I/-B`、
PYTHONPATH 指向 `vendor/` 再 exec；设好这两个 env 之后再创建 Context。
（安装：`pip3 install --target ./vendor ruyijs`）

实测跑通：`ddddocr target_x=567 → dx=212 → callback ret 0 → 登录成功 → getRecord OK`。

## 全自动登录 A：headless Chrome + ddddocr（纯代码，不用手机/adb）

```bash
python3 tc_login.py            # 弹验证码 → 代码取图 → ddddocr 算 → CDP 拖 → ticket → 调登录接口 → 更新 state.json
python3 tc_login.py --headful  # 开窗口看
```

这也是“**滑块图片能不能用代码请求**”的答案：

1. headless Chrome 打开本地页，加载腾讯官方 `https://turing.captcha.qcloud.com/TCaptcha.js`
   （appid `2098216795`，App 里用的同一个），`new TencentCaptcha(appid, cb).show()`
2. 验证码在跨域 iframe 里（Chrome `/json` 把它单独列为 `iframe` target），连它的 CDP WebSocket
3. 两张**原图**就在 DOM 里：
   - `#slideBg` → `https://turing.captcha.qcloud.com/hycdn?index=1&image=<id>`（680×390 JPEG 背景，缺口在上）
   - `#slideBlock` → `.../hycdn?index=2&image=<id>`（136×136 透明 PNG 拼图块）
   - 直接 urllib GET 这两个 URL 是 `200` 但 body 0 字节（绑浏览器会话）
     → 在页面里用 `fetch(src).arrayBuffer()` 取 bytes（base64 回 Python）
4. `ddddocr.DdddOcr(det=False, ocr=False).slide_match(block, bg, simple_target=False)` → target_x
   - 用 Canny 边缘模式（`simple_target=False`）。**`simple_target=True`（灰度模板）会时而给错位**
     （实测给 146，实际 518）
5. 换算 CSS 坐标：`target_css = bg.rect.x + target_x * bg.rect.width / bg.naturalWidth`，
   `dx = target_css − (block.rect.x + block.rect.width/2)`
   - 坑：`#slideBlock` 有入场动画（x 从 ~11 变到 35.6），要等两次 `getBoundingClientRect` 一致
6. CDP `Input.dispatchTouchEvent`：在 `#tcaptcha_drag_thumb` 中心 touchStart → 20 步 touchMove(+dx) → touchEnd
7. 父页面 `window.__tc_res` 回调拿到 `{ret:0, ticket, randstr}`
8. 用 ticket/randstr 调 `POST /USER/loginVsPass.json`（`_authOnce/_authKey` 签名同 App）
   → `Set-Cookie: JSESSID` → 写回 `state.json` → `getRecord` 验证

实测：`tc_login.py` 跑通（第一轮就过），ticket → 登录成功 → getRecord OK，state.json 已更新。
要求：本机有 Chrome（`CHROME_BIN` 可指定），`vendor/` 里的 ddddocr 可用。
headless 在这个环境要加 `--no-sandbox`（脚本已处理，仅影响本机调试）。

## 全自动登录 B：adb 操作手机（phone_login.py）

```bash
python3 phone_login.py            # adb 操作手机：登录页→填手机号密码→点登录→过滑块→进主页→更新 state.json
python3 phone_login.py --dry-run  # 只检查登录页控件，不点登录
```

`phone_login.py` 做的事（全线无人值守，仅需 USB 连着手机、adb 可用）：

1. `am force-stop com.taihe.fans` → `am start -n com.taihe.fans/.ui.login.LoginAcitivity`
2. `uiautomator dump` 找 `et_phone / et_password / btn_login`，`input text` 填手机号+密码
3. 点「登录」→ App 弹 `TCaptchaActivity`（腾讯滑块）
4. `screencap` 截图 → **自己算几何**：
   - 屏幕下半部找蓝色滑块把手（限制 y>0.58H，避开截图里的蓝天）
   - 在拼图区对灰度图求竖向边缘，按“强度+纵向跨度”筛掉卡片/图片边框，
     剩下 4 条边 = 拼图块左/右 + 缺口左/右 → `dx = 缺口左 − 拼图块左`
   - `input swipe 把手x,y → 把手x+dx,y 700ms`（真实触摸轨迹）
5. 验证码页关闭后等焦点（过渡时是 null）→ 自动点掉权限弹窗（拒绝/取消）→ 进 MainTabActivity
6. 调 `refresh_from_phone.py` 读新 JSESSID 写回 state.json

实测：能跑通（有一次第 1 次就过；有一次滑了 4 次才过，脚本内部会重试）。
注意：重登一次会让“在线半小时(208)”的当日进度归零（实测 1140→60），所以**登录完当天别再重复登**；
每天跑 `vae_auto.py daily` 复用 cookie 即可，cookie 失效了再跑 tc_login / phone_login。

### ddddocr 小记

- 手机**截图**里拼图块是画在背景上的，`slide_match` 不好使（匹配到拼图块自己），
  所以 phone_login 走的是上面的几何竖边办法。
- tc_login 拿到**两张原图**（背景 + 透明 PNG 块）后，ddddocr 就能用了（用 `simple_target=False` 的边缘模式）。

想定时每天跑，可以加一条 crontab（示例，09:10）：

```cron
10 9 * * * cd /Users/aran/crawler-api/vae-plus-auto && /usr/bin/python3 vae_auto.py daily >> logs/cron.log 2>&1
```

## “在线半小时”(208) 说明（已纠正）

之前说“电脑端调接口不涨”是错的。实测（2026-12-21）：

- 17:26 重新登录 → 208 变成 60（**重登会清零当日在线时长**，之前 1140→60 就是重登）
- 17:27:12 → 17:29:23 空闲 131 秒不发请求：120 → 120（不涨）
- 之后每 20 秒调一次 `/GAME/getTaskList.json`：
  17:29:36 180 → 17:30:37 240 → 17:31:22 300 → 17:32:25 360 → 17:33:25 420 → 17:34:26 480 → 17:35:28 540
  （约 60 秒 +60）
- 更早每 60 秒调一次 getTaskList，13 分钟里 660 → 1440

结论：**不需要手机前台，也没有“标识没对齐”**。服务端按“活跃的在线时间”累加：
会话有 API 请求就算活跃、在线时长继续涨；长时间不发请求就暂停累积。
之前误判的原因：① 30/60 秒轮询时计数是延迟更新的，看起来像没涨；② 频繁重登把在线时长清零了。

做法：`python3 vae_auto.py online --minutes 30`（或 `daily --wait-online 1800`），
它每 60 秒调一次 getTaskList 保持活跃，到 1800 自动领 208 的奖；中途别重新登录。

## 接口是怎么工作的（还原结果）

* API：`https://api1.starfans.com`（HTTPS，gzip JSON）；会话 cookie 名 `JSESSID`
* 公共 form 参数：`sys_v=35, app_v=2.6.8, terminal=android, self_userid=<uid>, uvkey=<加密IMEI>, app_o=0, sysModel=23013RK75C, loginUserId=<uid>`
* 签名（RequestParams.getParams）：
  1. 加 `_authOnce` = 40 位小写字母+数字
  2. 所有参数按 key 排序拼成 `k=v&k=v...`，末尾加 `#xusong#`
  3. `_authKey = md5(上面的串)`（32 位小写）
* App 登录后本来会把参数再用 native `libvae.so` 的 `Security.restoreString()` 做 RSA 封装后放进 `/auth/` 的 `q=`；
  实测服务端同时接受普通明文参数（本脚本走的就是明文参数，签到/任务/领奖都成功）。
* 登录：`POST /USER/loginVsPass.json` `{countryCode:86, telephone, pw, Ticket, Randstr}`；
  其中 Ticket/Randstr 是腾讯 TCaptcha 的验证码票据。**不带验证码直登会被拒**：
  `state:false, errNo:"upErcaptcha100"`。所以登录这一步只能在手机 App 上过滑块。

### 用到的接口

| 功能 | 接口 |
|---|---|
| 签到 | `POST /USER_HOME/addRecord.json` |
| 签到/任务总览 | `POST /USER_HOME/getRecord.json` → `signRecord{signToday,continuity,totalCount}`、`taskProress{rate,hotPoint}`、`watchAdCount` |
| 任务列表 | `POST /GAME/getTaskList.json` → `taskList[]`（taskKey/name/complete/canReceive/receiveReward/progress/vbiReward…）+ `progressTask.half/full` |
| 领任务奖励 | `POST /GAME/completeTask.json` `taskKey=` → 201/205/206/207/210/301/302 都用它 |
| 排行榜 | `POST /RANK/getRankHomePage.json` → 完成 205 |
| 分享 | `POST /USER/shareExp.json` → 完成 206（+exp） |
| 许老师对话 | `POST /ASSISTANT/chat.json` `type=1`，之后带 `mainChatId/chatId/answerId`；返回里的 `action` 以 `xs_sing_` 开头 = 唱歌一次 |
| 许老师状态 | `POST /ASSISTANT/status.json` → `welcomeType, chatCount, chatCount2` |
| 文章流（帖子） | `POST /ARTICLE/articleHomePage.json` `page=1` → `articleList[]`（含 `addUserId`, `userDingFlag`, `dingCount`） |
| 点赞 | `POST /DIGG/postNewDigg.json` `targetType=article & targetId=<id> & type=1` → 让 210 的 ding_other 进度 +1 |

## 公开互动（211 / 212）实测

用户点头后试的（代码在 `vae_public.py`）：

- **212 抢评论沙发：✅ 成功。** `articleHomePage` 里找一个 `reviewCount==0` 的别人的帖子（33250590），
  `POST /REVIEW/postNewReview.json`：`mainId=33250590, reviewId="", content="签到打卡～", mode="article", hiddenCity=1, sysAddress=北京`
  → 返回 `floor: 1`（首评）→ 任务 212 达成 → 领 +50 vbi → 7/8 (87.5%)
- **211 带话题发帖：⛔ 被等级门槛挡住。** 用话题 9022「安泊猜想」发文字帖：
  `POST /ARTICLE/postNewArticle.json`：`type=7, channelId=9022, reviewType=0, secureType=0, showSquare=1, hiddenCity=0,
  content=[{"type":1,"content":"签到打卡，来报个到～"},{"type":0,"content":"{\"bgColor\":\"#FFFFFF\",\"bgImage\":\"\"}"}], sysAddress=北京`
  → 服务端：`errNo=upErArticleLevelLimit`，`errMsg=等级不足不可继续发帖,评论、分享、赞等可以增长等级经验`
  → 账号当前 **Lv.4, expScore 37**（levelStatus 2/35，下一级 70）→ 发不了帖

App 的帮助页（https://wap.starfans.com/app/help/8 ，接口 `/api/h5/help/entry/8.json`）里的经验规则：
发表评论 +2（20次/天）、分享 +5（5次/天）、收到评论 +2（20次/天）、收到赞 +1（10次/天）、
被赞主页 +1（10次/天）、签到 3→20（连续 7 天后 20/天）、在线时长 5 分钟起 2→30 经验等。

> 网上有 Vae+ 用户说“15 级才能发帖”（未经官方确认）。

### 加经验路径实测（18:26–18:33）

- **分享** `POST /USER/shareExp.json`：**+5 / 次**，有每日上限（连续调：37→42→47→52，之后返回 state true 但 exp 不再涨）
- **评论** `POST /REVIEW/postNewReview.json`：**+2 / 次**，有冷却（太快 → `upErWaitReview` “慢一点！过一会儿后再评论”）
  连续评论：59→63→65→67→69→71 → **Lv.4 升到 Lv.5**（nextReqTotalExp 70 → 115）
- **点赞** `DIGG/postNewDigg`：不加 exp
- **收藏** `FAVORITE/addFavorite`（targetType=4）：不加 exp
- **排行榜**接口（getRankLevel/Rq/Vbi/Sign/LiveGift/Cost）：不加 exp
- 回复自己的评论 / 给自己的评论点赞：不加 exp
- 升到 **Lv.5（exp 71/115）** 后再试发帖 → 仍 `upErArticleLevelLimit`

结论：目前只有 评论(+2)、分享(+5)、签到、在线时长 等路径真的加 exp。
按每天评论 20 次(40)+分享 5 次(25)+在线最高(30)+签到(20) ≈ 115 exp/天，要升到发帖等级还得很多天。

## 会话过期怎么办

`JSESSID` 不是永久的。过期后 `vae_auto.py` 会报接口错（“登录失效/请重新登录”之类）。
直接跑纯代码登录（推荐，不用手机）：

```bash
python3 tc_login.py                  # headless Chrome 过腾讯滑块 → 登录接口 → 更新 state.json
python3 vae_auto.py status           # 验证
```

或者用 adb 版 `python3 phone_login.py`；手机手动登录后 `python3 refresh_from_phone.py` 也能同步 cookie。

`refresh_from_phone.py` 会从手机读取 `userId` / `login_phone` / `imei(uvkey)` 和
`CookiePersistence.xml` 里的 JSESSID（HEX 编码的 Java 序列化）。
`state.json` 里存了手机号 + 密码（仅本地，chmod 600），但纯 HTTP 直登过不了腾讯验证码。

## 其他已确认的功能（App 本身支持）

* 每日签到 + 签到日历 / 补签卡 / 签到排行
* 任务中心（8 个每日任务 + 50% / 100% 进度奖励）
* 许老师（许嵩）虚拟形象：对话、唱歌、悄悄话（对话有选项分支，歌手任务就是听它“唱”3次）
* 圈子帖子：发帖（文字/图片/视频/语音/投票）、评论、点赞、收藏、话题、排行榜
* 首页官方动态：新闻 / 图集 / 视频 / MV / 行程 / 活动
* 发现：附近的人、发现群组、Vae+ 直播间、商城、最热帖排行
* 消息（私信/群组/官方消息）、会员/等级/积分（vbi、score、exp）、看广告次数（watchAdCount）
