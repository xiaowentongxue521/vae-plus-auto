# Vae+ 管理台部署（2026-12-21）

## 拓扑

```
https://instantdata.icu/vae/            （UCloud 152.32.151.205, Caddy）
  └─ handle_path /vae/* → 127.0.0.1:18500
       └─ SSH tunnel (ucloud ubuntu → aliyun root)
            └─ Aliyun 47.116.21.90: 127.0.0.1:18500  gunicorn vaeplus.web:create_app()
                 └─ 代码 /opt/vaeplus   venv /opt/vaeplus/venv
鉴权: 复用 InstantData 后台的 wf_admin_session cookie
      vaeplus 服务端请求 https://instantdata.icu/wtrinfo/api/admin/monitor 校验
管理平台: /wtrinfo/admin 的侧栏多了「Vae+ 账号」tab，里面是 /vae/ 的 iframe
```

## Aliyun (47.116.21.90)

- 代码 `/opt/vaeplus/`：vaeplus/ + vae_auto.py ruyi_login.py tc_login.py + data/
- venv `/opt/vaeplus/venv`（Python 3.14）：flask ddddocr ruyijs pillow numpy websocket-client gunicorn
- systemd: `/etc/systemd/system/vaeplus.service`（见 deploy/vaeplus.service）
- 监听 `127.0.0.1:18500`，不对外网开放
- 数据 `data/device.json` + `data/accounts/<phone>.json`（含密码/cookie，0600，**不要进 git**）

同步代码（本地这台 Mac）：

```bash
cd /Users/aran/crawler-api/vae-plus-auto
rsync -az --exclude='__pycache__' vaeplus vae_auto.py ruyi_login.py tc_login.py data README.md ali:/opt/vaeplus/
ssh ali 'systemctl restart vaeplus'
```

## UCloud (152.32.151.205)

- SSH tunnel systemd: `/etc/systemd/system/vae-tunnel.service`
  （ubuntu 用 ~/.ssh/aliyun_47_116_21_90 连 aliyun，-L 127.0.0.1:18500:127.0.0.1:18500）
- Caddy `/etc/caddy/Caddyfile`（instantdata.icu 块内、Wayfair 兜底 handle 之前）：

```
    # === Vae+ 管理台（阿里云 47.116.21.90，经本机 SSH 隧道 127.0.0.1:18500）===
    redir /vae /vae/ 308
    handle_path /vae/* {
        reverse_proxy 127.0.0.1:18500
    }
```

- 改前备份 `/etc/caddy/Caddyfile.bak-vae-*`，`caddy validate` 之后 `systemctl reload caddy`
- 后台 tab：`~/crawler-api/wayfair/private/admin.html`（git commit af62a97，pull 生效，无需重启）

## 管理平台 tab

`private/admin.html`:
- 侧栏按钮 `<button class="tab nav-btn" data-tab="vae">Vae+ 账号</button>`
- `<section id="tab-vae">` 里一个 `<iframe id="vae-frame" src="/vae/">`
- `activateTab('vae')` → `loadVae()` 首次切过去才给 iframe 设 src

## 回滚

```bash
# UCloud caddy
ssh ucloud 'sudo ls /etc/caddy/Caddyfile.bak-vae-*'      # 选一个
ssh ucloud 'sudo cp /etc/caddy/Caddyfile.bak-vae-XXXX /etc/caddy/Caddyfile && sudo systemctl reload caddy'
# UCloud tunnel
ssh ucloud 'sudo systemctl disable --now vae-tunnel'
# Aliyun service
ssh ali 'systemctl disable --now vaeplus'
# admin.html via git
cd ~/crawler-api/wayfair && git checkout af62a97~1 -- private/admin.html
```

## 注意

- 验证码登录（ruyijs）很占 CPU/内存（会起 Firefox 引擎子进程）——2C2G 机器上别并发多个登录。
- Gunicorn 2 workers × 4 threads，`--timeout 900`；`daily/farm-exp/online` 等请求可能跑几分钟。
- vaeplus 的 `/api/*` 全部要 wf_admin_session；没登录 → 401 / 页面 302 到 /wtrinfo/admin。

## Linux 上 ruyijs 的两个坑（都已在代码/主机里处理）

1. ruyijs 的 Necko 在 Linux 要用 wheel 自带的 python：
   `.../site-packages/ruyijs/_runtime/vendor/necko-derived/python/bin/python3`
   （它不是普通 venv 的 python；不设置会出现 `No module named ruyijs_necko` → `Necko request failed`）。
   `ruyi_login.setup_necko()` 现在在 Linux 上会自动找这个 bundled python 并设 `RUYIJS_NECKO_PYTHON`；
   macOS 仍用原来的 wrapper。
2. 要装系统字体，否则 ruyijs 做文字测量会抛
   `TypeError: Element text geometry exceeds supported font resources`
   → 阿里云上执行过：`apt-get install -y fontconfig fonts-noto-cjk fonts-dejavu-core`
   （还需 fc-list 看得到中文字体）。
   最后 `solve_ticket()` 在阿里云实跑成功（拿到 ticket → 登录 API 200）。
