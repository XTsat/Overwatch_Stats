"""网页登录：在不依赖无头浏览器的前提下，拿到大神 role_id 与 token。

**为什么旧版会报 `Cannot read properties of undefined (reading 'default')`**：
旧页面直接在本页里调 ``window.sig.default()``。``window.sig`` 是大神站点自己的
WASM 签名模块，只在 ``ds.163.com`` 的页面上下文里存在；我们的登录页跑在
GsCore 的域名下，既没有这个模块，跨域 fetch 也带不上 ds.163.com 的 cookie，
所以必然失败。这不是「没登录」的问题，是执行位置错了。

现在的做法（三种方式，指令里都会提示）：

1. **扫码**（推荐，``ow扫码``）：无头浏览器里完成，扫完自动识别 role_id 并取 token；
2. **网页登录**（``ow登录``）：给出一个链接，页面里展示「复制这段脚本 → 在
   ds.163.com 控制台粘贴」的完整步骤，脚本在大神自己的页面里跑，签名与 cookie
   都合法，结果 POST 回插件；
3. **手动填**：页面上直接粘贴 role_id + token（最终都落到你自己的账号下）。

链接地址可通过配置 ``login_url`` 自定义（仿 XutheringWavesUID 的 WavesLoginUrl），
留空则用 Core 的 HOST/PORT 并探测公网 IP。
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse
from gsuid_core.logger import logger
from gsuid_core.web_app import app

from .. import config as cfg
from .guard import RateLimiter, drop_user_sessions, prune_sessions

# 登录会话：token → 会话。进程内内存即可，重启后链接失效属于预期。
_sessions: dict[str, "LoginSession"] = {}

# 会话表上限：每个 token 都对应一次「可以换到凭据」的机会，不设上限就是内存泄漏。
MAX_SESSIONS = 128

# 发起登录的频控：同一用户/同一 IP 每分钟最多 3 次，避免被反复点出浏览器进程。
_START_LIMITER = RateLimiter(limit=3, window=60.0, max_failures=0)

# 提交凭据的频控：同一链接每分钟最多 5 次，连续 10 次失败锁 10 分钟
_SUBMIT_LIMITER = RateLimiter(limit=5, window=60.0, max_failures=10, block=600.0)


def _ttl() -> float:
    try:
        return float(int(cfg.get_config("login_ttl_seconds") or 600))
    except (TypeError, ValueError):
        return 600.0


@dataclass
class LoginSession:
    user_id: str
    bot_id: str = ""
    created_at: float = field(default_factory=time.time)
    done: bool = False
    message: str = ""

    @property
    def expired(self) -> bool:
        return time.time() - self.created_at > _ttl()


def _purge() -> None:
    """按 TTL 与容量清理会话表；已完成的会话留到 TTL 到期（页面还要读最后一次状态）。"""
    prune_sessions(_sessions, ttl=_ttl() * 2, maxsize=MAX_SESSIONS, keep_finished=True)


def create_session(user_id: str, bot_id: str = "") -> str:
    """新建一次性登录会话，返回可拼进 URL 的 token。

    ``bot_id`` 一并记下：凭据要按 ``(user_id, bot_id)`` 落到数据库，
    光有 user_id 在同一个 QQ 号挂多个 bot 时会串。

    同一个人重复发「ow登录」时，旧 token 立即作废——否则每个旧链接都是一个
    还能换凭据的入口，等于凭据链接越攒越多。
    """
    _purge()
    drop_user_sessions(_sessions, str(user_id))
    _cancel_browser_sessions(str(user_id))
    token = secrets.token_urlsafe(24)
    _sessions[token] = LoginSession(user_id=user_id, bot_id=str(bot_id))
    return token


def _cancel_browser_sessions(user_id: str) -> None:
    """作废旧链接时，连它拉起来的浏览器会话一起取消。

    否则旧链接虽然换不到凭据，后台 Chromium 还会继续跑满 3 分钟。
    延迟 import：pwd_login / qr_login 反过来依赖本模块。
    """
    from .pwd_login import _sessions as pwd_sessions
    from .qr_login import _web_sessions as qr_sessions

    for store in (pwd_sessions, qr_sessions):
        for key in [k for k, v in store.items() if str(getattr(v, "user_id", "")) == user_id]:
            session = store.pop(key)
            cancel = getattr(session, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:  # noqa: BLE001 - 取消失败不影响新链接
                    pass


def cancel_all_login_sessions(timeout: float = 5.0) -> int:
    """停机 / 热重载前收掉所有进行中的登录会话（后台线程 + 它开着的 Chromium）。

    扫码 / 代填密码的会话各自跑一个后台线程，线程里开着无头 Chromium。Core 停掉时
    这些线程是 daemon，解释器退出会把它们掐死，**但 Chromium 子进程不会**——它们
    变成孤儿继续占内存（每个 200~400MB），重载几次就能把机器吃满。
    所以这里先把会话全部 ``cancel()``，再等线程自己退出：线程的 finally 负责关浏览器、
    删掉本次的临时配置目录。

    Args:
        timeout: 等所有线程退出的总时长（秒）；超时的交给进程退出处理。

    Returns:
        实际被取消的会话数。
    """
    from .pwd_login import _sessions as pwd_sessions
    from .qr_login import _web_sessions as qr_sessions

    cancelled = 0
    threads: list[Any] = []
    for store in (pwd_sessions, qr_sessions):
        for key in list(store.keys()):
            session = store.pop(key, None)
            thread = getattr(session, "_thread", None)
            if thread is not None:
                threads.append(thread)
            cancel = getattr(session, "cancel", None)
            if not callable(cancel):
                continue
            try:
                cancel()
                cancelled += 1
            except Exception as exc:  # noqa: BLE001 - 停机路径不能因为一个会话失败就放弃
                logger.warning(f"[OverwatchStats] 取消登录会话失败: {exc}")
    _sessions.clear()

    deadline = time.monotonic() + max(0.0, timeout)
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            thread.join(remaining)
        except RuntimeError as exc:  # 没起过 / 自己 join 自己
            logger.debug(f"[OverwatchStats] 等待登录线程退出失败: {exc}")
    if cancelled:
        logger.info(f"[OverwatchStats] 停机清理：已取消 {cancelled} 个进行中的登录会话")
    return cancelled


def start_allowed(key: str) -> tuple[bool, str]:
    """登录入口频控（发链接 / 起浏览器共用同一份计数）。"""
    return _START_LIMITER.allow(key)


def _session_or_none(token: str) -> LoginSession | None:
    """取可用会话：过期或已提交过的一律视为失效（一次性链接）。"""
    session = _sessions.get(token)
    if session is None or session.expired or session.done:
        return None
    return session


# 在 ds.163.com 控制台里跑的脚本：自动识别 role_id → 签名取 token → 打印结果。
#
# 为什么不直接从控制台 POST 回插件：
# 1. 控制台在 https://ds.163.com，插件多半是 http://内网IP:端口，HTTPS→HTTP 是
#    混合内容，浏览器直接拦，跟 CORS 无关；
# 2. 就算同协议，跨域预检也过不了（GsCore 默认不放行任意 Origin）。
# 所以脚本只负责「把结果算出来」，回填交给插件自己的页面（同源 POST，无跨域）。
# 用 %%AUTH%% 这类占位而不是 str.format 的 {}，因为脚本体里大量花括号。
CONSOLE_SCRIPT = """(async () => {
  const log = (...a) => console.log("[OW]", ...a);
  const say = (t) => {
    // 控制台里醒目一点；不依赖页面上有没有特定元素
    console.log("%c[守望先锋] " + t, "color:#f99e1a;font-weight:bold");
  };

  // ── 0) 先确认已登录 ──
  // 手机号登录（短信 / 邮箱密码 / 扫码）都在 ds.163.com 上完成，登录成功后
  // cookie 里才会有 GOD_UUID。未登录就跑，后面所有接口只会回 410/825，
  // 白白让人以为「脚本坏了」。
  {
    const ck = (n) => (document.cookie.split("; ").find(c => c.startsWith(n + "=")) || "")
      .split("=").slice(1).join("=");
    if (!ck("GOD_UUID")) {
      say("❌ 还没登录。请先在本页点「登录」完成登录"
          + "（短信登录：手机号 + 验证码，滑块需要你手动拖），"
          + "登录成功后再重新运行这段脚本。");
      return;
    }
    say("已登录，开始识别 role_id…");
  }

  // ── 1) 自动识别 role_id：多接口 × 多字段 × 多结构，逐个试 ──
  // 这些接口都要求登录态，且只对 *.ds.163.com 放行 CORS，所以必须在本页跑。
  // 不同账号/版本返回的结构不一样，所以不赌单一字段，统一做深度遍历找 role_id。
  const CANDIDATES = [
    {name: "充值中心-accounts", url: "https://payms.ds.163.com/v1/plutusuinfo/blizzard/accounts?game_code=bn"},
    {name: "充值中心-role_list", url: "https://pay-api.ds.163.com/api/self-charge/role_list?game_code=bn"},
    {name: "大神-绑定角色", url: "https://inf.ds.163.com/v1/web/role-web/list/getRoleBindingListByAppKey?appKey=bn"},
  ];

  // 深度遍历：找到第一个「像 role_id」的字段
  const ID_KEYS = ["role_id", "roleId", "bind_role_id", "appRoleId", "account", "roleid"];
  const pickId = (node, depth) => {
    if (!node || depth > 6) return "";
    if (Array.isArray(node)) {
      for (const it of node) {
        const got = pickId(it, depth + 1);
        if (got) return got;
      }
      return "";
    }
    if (typeof node !== "object") return "";
    for (const key of ID_KEYS) {
      const v = node[key];
      if (v !== undefined && v !== null && /^\\d{4,}$/.test(String(v).trim())) {
        return String(v).trim();
      }
    }
    for (const v of Object.values(node)) {
      const got = pickId(v, depth + 1);
      if (got) return got;
    }
    return "";
  };

  let roleId = "";
  let source = "";
  const tried = [];
  for (const c of CANDIDATES) {
    try {
      const r = await fetch(c.url, {credentials: "include"});
      const text = await r.text();
      let j = null;
      try { j = JSON.parse(text); } catch (e) { tried.push(c.name + ":非JSON"); continue; }
      if (j && (j.code === 410 || j.code === 403)) {
        tried.push(c.name + ":未登录");
        continue;
      }
      const got = pickId(j, 0);
      if (got) { roleId = got; source = c.name; break; }
      tried.push(c.name + ":无角色");
    } catch (e) {
      tried.push(c.name + ":请求失败");
    }
  }

  // 2) 本地缓存兜底：充值中心把选中角色写进 localStorage
  if (!roleId) {
    try {
      const keys = Object.keys(localStorage).filter(
        (k) => /_bn_role_list$/.test(k) || /-bn-role$/.test(k) || /bn.*role/i.test(k)
      );
      for (const key of keys) {
        let v = null;
        try { v = JSON.parse(localStorage.getItem(key)); } catch (e) { continue; }
        const got = pickId(v, 0);
        if (got) { roleId = got; source = "本地缓存 " + key; break; }
      }
    } catch (e) { log("缓存识别失败", e); }
  }

  // 3) 页面 DOM 兜底：有些页面把 role_id 写在链接里
  if (!roleId) {
    try {
      const m = (location.href + " " + document.documentElement.innerHTML).match(
        /[?&](?:role_id|roleId|actRoleId)=(\\d{4,})/
      );
      if (m) { roleId = m[1]; source = "页面链接"; }
    } catch (e) { /* 忽略 */ }
  }

  if (!roleId) {
    log("已尝试：", tried.join(" / ") || "无");
    roleId = (prompt(
      "没能自动识别 role_id。\n" +
      "已尝试：" + (tried.join(" / ") || "无") + "\n" +
      "请确认已登录大神且已绑定战网；\n也可在充值中心 F12 → Network 搜 role_id 手动填入："
    ) || "").trim();
    source = "手动输入";
  }
  if (!/^\\d+$/.test(roleId)) { say("❌ role_id 无效：" + roleId); return; }
  say("已识别 role_id=" + roleId + "（来源：" + source + "），正在换取 token…");

  // 2) 用页面自己的 sig 模块签名取 token
  let token = "";
  try {
    const body = JSON.stringify({
      appKey: "bn", roleId: String(roleId), server: "1", source: 1, type: "yearly",
    });
    const mod = await window.sig.default();
    const s = JSON.parse(mod.gen_sign(body));
    const ck = (n) => (document.cookie.split("; ").find(c => c.startsWith(n + "=")) || "")
      .split("=").slice(1).join("=");
    const r = await fetch("https://inf.ds.163.com/v1/web/game/report/getReportToken", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
        "GL-ClientType": "61",
        "GL-DeviceId": localStorage.getItem("ns-client-id")
          || localStorage.getItem("ds-website-uuid") || "",
        "GL-Uid": ck("GOD_UUID"),
        "GL-X-XSRF-TOKEN": ck("GL-XSRF-TOKEN"),
        "GL-CheckSum": s.sign,
        "GL-Nonce": String(s.timestamp),
      },
      body,
    });
    const j = await r.json();
    token = (j.result || {}).token || "";
    if (!token) log("取 token 失败", j);
  } catch (e) {
    say("❌ 换取 token 出错：" + e + "（确认已登录大神）");
    return;
  }
  if (!token) { say("❌ 没有拿到 token，请确认已登录大神且 role_id 正确"); return; }

  // 3) 把结果交给你带回插件页面
  const payload = JSON.stringify({ role_id: Number(roleId), token: token });
  let copied = false;
  try {
    await navigator.clipboard.writeText(payload);
    copied = true;
  } catch (e) { log("剪贴板不可用，用下面的文本", e); }

  say(copied ? "✅ 结果已复制到剪贴板：登录页能打开就粘回页面，打不开就把整段私聊发给机器人" : "✅ 结果如下，复制整段粘回登录页，或私聊发给机器人");
  console.log("%c" + payload, "user-select:all;background:#222;color:#0f0;padding:6px;");
  console.log("提示：若控制台太长，展开后右键「Copy string contents」也可复制。");
})();"""

_LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>守望先锋数据 · 获取大神凭据</title>
<style>
  :root { color-scheme: light dark; --fg:#1b1b1f; --muted:#6b6b76; --bg:#f6f7fb; --card:#fff;
          --accent:#f99e1a; --ok:#1a7f37; --err:#c62828; --line:rgba(128,128,128,.3); }
  @media (prefers-color-scheme: dark) { :root { --fg:#e8e8ee; --muted:#9a9aa6; --bg:#14151a; --card:#1d1f26; } }
  * { box-sizing: border-box; }
  body { margin:0; padding:24px 16px 64px; background:var(--bg); color:var(--fg);
         font:15px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; }
  .wrap { max-width: 760px; margin: 0 auto; }
  h1 { font-size: 21px; margin: 0 0 6px; }
  .sub { color: var(--muted); font-size: 13px; }
  .card { background: var(--card); border-radius: 12px; padding: 18px 20px; margin: 14px 0;
          box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .step { display:flex; gap:12px; }
  .num { flex:0 0 24px; height:24px; border-radius:50%; background:var(--accent); color:#20140a;
         font-weight:700; font-size:13px; display:grid; place-items:center; margin-top:2px; }
  button { padding:9px 16px; font-size:14px; font-weight:600; border:0; border-radius:8px;
           background:var(--accent); color:#20140a; cursor:pointer; }
  button.ghost { background:transparent; border:1px solid var(--line); color:var(--fg); }
  button:disabled { opacity:.5; cursor:default; }
  pre { background: rgba(128,128,128,.14); border-radius:8px; padding:12px; overflow:auto;
        max-height:260px; font-size:12px; line-height:1.5; white-space:pre-wrap; word-break:break-all; }
  textarea { width:100%; min-height:84px; padding:10px 12px; font-size:13px; border-radius:8px;
             border:1px solid var(--line); background:transparent; color:inherit;
             font-family:ui-monospace,Menlo,Consolas,monospace; }
  code { background: rgba(128,128,128,.18); padding:1px 5px; border-radius:4px; font-size:13px; }
  .out { margin-top:12px; font-size:13px; white-space:pre-wrap; word-break:break-all; }
  .ok { color: var(--ok); } .err { color: var(--err); }
  .tip { border-left:3px solid var(--accent); padding-left:12px; color:var(--muted); font-size:13px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:10px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>守望先锋数据 · 获取大神凭据</h1>
  <div class="sub">链接限时、只能提交一次。推荐直接用扫码，本页是备选。</div>

  <div class="card step">
    <div class="num">1</div>
    <div style="flex:1">
      <strong>方式一 · 扫码登录（推荐）</strong>
      <div class="sub" style="margin:6px 0 10px">
        用<b>大神 App</b> 扫下面的码，在手机上点「确认登录」即可。
      </div>
      <div class="row">
        <button id="qr-go">获取二维码</button>
        <span id="qr-tip" class="sub"></span>
      </div>
      <div id="qr-wrap" style="display:none;margin-top:14px;text-align:center">
        <img id="qr-img" style="width:220px;height:220px;border-radius:8px;background:#fff;padding:8px">
      </div>
      <div id="qr-out" class="out"></div>
    </div>
  </div>

  <div class="card step">
    <div class="num">2</div>
    <div style="flex:1">
      <strong>方式二 · 自己登录后，用控制台脚本带回凭据</strong>
      <div class="sub" style="margin:6px 0 10px">
        不是插件替你登录：你在自己的浏览器里完成登录（短信、邮箱密码、扫码都行，
        滑块自己拖），然后在 <code>F12</code> 控制台跑下面这段脚本，
        由脚本把 role_id 和 token 带回本页。
      </div>
      <div class="tip">
        1. 新标签页打开 <a href="https://ds.163.com/" target="_blank" rel="noreferrer">ds.163.com</a><br>
        2. 点「登录」→ 选 <strong>短信登录</strong>（手机号 + 验证码）或邮箱密码、扫码，
           按页面提示完成登录（滑块需要你手动拖）<br>
        3. 确认页面右上角已是你的账号<br>
        4. 按 <code>F12</code> → <code>Console</code>，复制下面全部代码粘贴回车<br>
        5. 等它提示「✅ 结果已复制」，回到本页粘贴到下面的框里
      </div>
      <pre id="script">__SCRIPT__</pre>
      <div class="row">
        <button id="copy">复制脚本</button>
        <span id="copy-tip" class="sub"></span>
      </div>

      <label class="sub" style="display:block;margin-top:16px">把脚本输出的结果粘贴到这里：</label>
      <textarea id="payload" placeholder='形如 {"role_id":100000001,"token":"..."}'></textarea>
      <div class="row">
        <button id="submit">提交凭据</button>
        <button class="ghost" id="paste">从剪贴板读取</button>
      </div>
      <div id="out" class="out"></div>
    </div>
  </div>

  <div class="card step" id="pwd-card" hidden>
    <div class="num">3</div>
    <div style="flex:1">
      <strong>方式三 · 手机号 + 密码（插件代你登录）</strong>
      <div class="sub" style="margin:6px 0 10px">
        填手机号和密码，插件在服务端浏览器里替你登录，成功后自动取 role_id 和 token。
        密码只在本次登录用一次，不保存、不写日志。
      </div>
      <div class="tip">
        如果网易弹出<strong>滑块</strong>验证，插件无法自动通过——那就改用方式一（扫码）
        或方式二（你自己登录后跑脚本带回）。弹<strong>图片验证码</strong>时会把图片显示在下面，你填一下即可。
      </div>
      <label class="sub" style="display:block;margin-top:14px">手机号（或网易邮箱）</label>
      <input id="pwd-account" type="text" autocomplete="username"
             style="width:100%;padding:10px 12px;border-radius:8px;border:1px solid var(--line);background:transparent;color:inherit">
      <label class="sub" style="display:block;margin-top:10px">密码</label>
      <input id="pwd-pass" type="password" autocomplete="current-password"
             style="width:100%;padding:10px 12px;border-radius:8px;border:1px solid var(--line);background:transparent;color:inherit">
      <div class="row">
        <button id="pwd-go">登录并获取</button>
        <span id="pwd-tip" class="sub"></span>
      </div>
      <div id="pwd-cap-wrap" style="display:none;margin-top:12px">
        <div class="sub">请输入图中的验证码：</div>
        <img id="pwd-cap" style="margin:8px 0;border-radius:6px;max-width:100%">
        <div class="row">
          <input id="pwd-cap-code" type="text" placeholder="验证码"
                 style="padding:8px 10px;border-radius:8px;border:1px solid var(--line);background:transparent;color:inherit">
          <button id="pwd-cap-go">提交验证码</button>
        </div>
      </div>
      <div id="pwd-out" class="out"></div>
    </div>
  </div>

  <div class="card">
    <strong>说明 · role_id 与 token 从哪来</strong>
    <div class="sub" style="margin-top:6px">
      方式一 / 方式三会自动识别 role_id；token 需要在大神 App 里取一次（网页端签名会被拒）。<br>
      自己找 role_id：充值中心 → 守望先锋 → <code>F12</code> → <code>Network</code> → 搜 <code>&amp;role_id</code>。<br>
      提交之后凭据会记到<strong>你自己</strong>名下，和扫码登录完全等价。
    </div>
  </div>
</div>

<script>
const AUTH = __AUTH__;
const out = (t, cls) => {
  const el = document.getElementById('out');
  el.textContent = t;
  el.className = 'out ' + (cls || '');
};

// 非 HTTPS / 非 localhost 时 navigator.clipboard 是 undefined，必须手动兜底选中
function selectNode(node) {
  const range = document.createRange();
  range.selectNodeContents(node);
  const sel = getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

async function copyText(text, tipEl) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) { /* 落到下面的兜底 */ }
  }
  return false;
}

document.getElementById('copy').addEventListener('click', async () => {
  const pre = document.getElementById('script');
  const tip = document.getElementById('copy-tip');
  if (await copyText(pre.textContent, tip)) {
    tip.textContent = '已复制，去 ds.163.com 控制台粘贴。';
    return;
  }
  selectNode(pre);
  tip.textContent = '当前地址不是 HTTPS，浏览器禁止脚本自动复制；已帮你选中，按 Ctrl+C 复制。';
});

document.getElementById('paste').addEventListener('click', async () => {
  const box = document.getElementById('payload');
  try {
    if (!navigator.clipboard || !window.isSecureContext) throw new Error('insecure');
    box.value = await navigator.clipboard.readText();
    out('已从剪贴板读取，点「提交凭据」。');
  } catch (e) {
    box.focus();
    out('浏览器不允许读剪贴板（非 HTTPS），请手动 Ctrl+V 粘贴到框里。', 'err');
  }
});

// ── 方式一：网页内扫码 ──
const qrOut = (t, cls) => {
  const el = document.getElementById('qr-out');
  el.textContent = t;
  el.className = 'out ' + (cls || '');
};
let qrTimer = null;

function stopQrPoll() {
  if (qrTimer) { clearInterval(qrTimer); qrTimer = null; }
}

async function pollQr() {
  try {
    const r = await fetch('/api/overwatchstats/qr/status?auth=' + encodeURIComponent(AUTH));
    const j = await r.json();
    if (!j.ok) { stopQrPoll(); qrOut('❌ ' + (j.message || '状态查询失败'), 'err'); return; }
    if (j.status === 'scanned') {
      qrOut('已扫码，请在手机上点「确认登录」');
      return;
    }
    if (j.status === 'done') {
      stopQrPoll();
      document.getElementById('qr-wrap').style.display = 'none';
      qrOut(j.saved === false
        ? '❌ ' + (j.message || '拿到 token 但写入数据库失败')
        : '✅ 登录成功！', 'ok');
      return;
    }
    if (j.status === 'failed' || j.status === 'expired') {
      stopQrPoll();
      qrOut('❌ ' + (j.message || '扫码失败'), 'err');
      return;
    }
    qrOut('⏳ ' + (j.message || '等待扫码…'));
  } catch (e) {
    stopQrPoll();
    qrOut('❌ 状态查询失败：' + e, 'err');
  }
}

document.getElementById('qr-go').addEventListener('click', async () => {
  const tip = document.getElementById('qr-tip');
  stopQrPoll();
  tip.textContent = '正在生成二维码…';
  qrOut('');
  try {
    const r = await fetch('/api/overwatchstats/qr/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({auth: AUTH}),
    });
    const j = await r.json();
    if (!j.ok) { tip.textContent = ''; qrOut('❌ ' + (j.message || '生成失败'), 'err'); return; }
    document.getElementById('qr-img').src = j.qr;
    document.getElementById('qr-wrap').style.display = 'block';
    tip.textContent = '二维码约 3 分钟内有效';
    qrOut('⏳ 等待扫码…');
    qrTimer = setInterval(pollQr, 2000);
  } catch (e) {
    tip.textContent = '';
    qrOut('❌ 生成失败：' + e, 'err');
  }
});

// ── 方式三：密码登录 ──
// 默认不提供：只有管理员在配置里打开「网页代填密码登录」、且本页是 https 时才显示。
fetch('/api/overwatchstats/login/capabilities').then(r => r.json()).then(j => {
  if (j && j.pwd_login) document.getElementById('pwd-card').hidden = false;
}).catch(() => {});
const pwdOut = (t, cls) => {
  const el = document.getElementById('pwd-out');
  el.textContent = t;
  el.className = 'out ' + (cls || '');
};
let pwdTimer = null;

function stopPwdPoll() {
  if (pwdTimer) { clearInterval(pwdTimer); pwdTimer = null; }
}

async function pollPwd() {
  try {
    const r = await fetch('/api/overwatchstats/pwd/status?auth=' + encodeURIComponent(AUTH));
    const j = await r.json();
    if (!j.ok) { stopPwdPoll(); pwdOut('❌ ' + (j.message || '状态查询失败'), 'err'); return; }
    if (j.status === 'need_captcha') {
      stopPwdPoll();
      document.getElementById('pwd-cap').src = j.captcha || '';
      document.getElementById('pwd-cap-wrap').style.display = 'block';
      pwdOut('网易要求输入图片验证码，填好后点「提交验证码」。');
      return;
    }
    if (j.status === 'done') {
      stopPwdPoll();
      document.getElementById('pwd-cap-wrap').style.display = 'none';
      pwdOut(j.saved === false
        ? '❌ ' + (j.message || '拿到 token 但写入数据库失败')
        : '✅ 登录成功！', 'ok');
      return;
    }
    if (j.status === 'failed' || j.status === 'expired') {
      stopPwdPoll();
      document.getElementById('pwd-cap-wrap').style.display = 'none';
      pwdOut('❌ ' + (j.message || '登录失败'), 'err');
      return;
    }
    pwdOut('⏳ ' + (j.message || '处理中…'));
  } catch (e) {
    stopPwdPoll();
    pwdOut('❌ 状态查询失败：' + e, 'err');
  }
}

document.getElementById('pwd-go').addEventListener('click', async () => {
  const account = document.getElementById('pwd-account').value.trim();
  const password = document.getElementById('pwd-pass').value;
  if (!account || !password) { pwdOut('请先填手机号和密码。', 'err'); return; }
  document.getElementById('pwd-cap-wrap').style.display = 'none';
  pwdOut('⏳ 正在登录…');
  try {
    const r = await fetch('/api/overwatchstats/pwd/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({auth: AUTH, account, password}),
    });
    const j = await r.json();
    if (!j.ok) { pwdOut('❌ ' + (j.message || '启动失败'), 'err'); return; }
    stopPwdPoll();
    pwdTimer = setInterval(pollPwd, 2000);
    pollPwd();
  } catch (e) {
    pwdOut('❌ 启动失败：' + e, 'err');
  }
});

document.getElementById('pwd-cap-go').addEventListener('click', async () => {
  const code = document.getElementById('pwd-cap-code').value.trim();
  if (!code) { pwdOut('请填验证码。', 'err'); return; }
  try {
    const r = await fetch('/api/overwatchstats/pwd/captcha', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({auth: AUTH, code}),
    });
    const j = await r.json();
    if (!j.ok) { pwdOut('❌ ' + (j.message || '提交失败'), 'err'); return; }
    document.getElementById('pwd-cap-wrap').style.display = 'none';
    pwdOut('⏳ 已提交验证码，继续登录…');
    if (!pwdTimer) pwdTimer = setInterval(pollPwd, 2000);
  } catch (e) {
    pwdOut('❌ 提交失败：' + e, 'err');
  }
});

document.getElementById('submit').addEventListener('click', async () => {
  const raw = document.getElementById('payload').value.trim();
  if (!raw) { out('请先粘贴脚本输出的结果。', 'err'); return; }
  let data;
  try {
    data = JSON.parse(raw);
  } catch (e) {
    out('粘贴的内容不是合法 JSON，请确认整段复制了（形如 {"role_id":...,"token":"..."}）。', 'err');
    return;
  }
  const roleId = Number(data.role_id || data.roleId || 0);
  const token = String(data.token || '').trim();
  if (!roleId || !token) { out('role_id 或 token 为空，请检查粘贴内容。', 'err'); return; }
  out('正在提交…');
  try {
    // 同源请求：不跨域、不受混合内容限制
    const resp = await fetch('/api/overwatchstats/login/submit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auth: AUTH, role_id: roleId, token }),
    });
    const rj = await resp.json();
    if (rj.ok) out('✅ 已保存 role_id=' + rj.role_id + ' 到你的账号，可以关掉这个页面回群里查战绩了。', 'ok');
    else out('❌ 提交失败：' + (rj.message || '未知错误'), 'err');
  } catch (e) {
    out('❌ 提交失败：' + e, 'err');
  }
});
</script>
</body>
</html>
"""


def build_login_url(base: str, token: str) -> str:
    """拼登录链接（统一在这里拼，避免各处各写一份）。"""
    return f"{base.rstrip('/')}/api/overwatchstats/login/{token}"


@app.get("/api/overwatchstats/login/capabilities")
async def ow_login_capabilities() -> JSONResponse:
    """登录页可用能力：前端据此决定要不要显示「代填密码」卡片。"""
    from .pwd_login import pwd_login_denied_reason

    return JSONResponse({"pwd_login": not pwd_login_denied_reason()})


@app.get("/api/overwatchstats/login/status")
async def ow_login_status(auth: str = "") -> JSONResponse:
    """给登录页的「检查结果」按钮用：凭据是否已经写回。

    三种状态要分清：会话还在（等待中）、已提交（成功）、查无此会话（过期或从未存在）。
    不能只看 ``_session_or_none``——它对「已完成」和「已过期」都返回 None。
    """
    session = _sessions.get(auth)
    if session is None:
        return JSONResponse({"ok": False, "message": "链接不存在或已过期"})
    if session.done:
        return JSONResponse({"ok": True, "message": session.message})
    if session.expired:
        return JSONResponse({"ok": False, "message": "链接已过期，请重新发送 ow登录"})
    return JSONResponse({"ok": False, "message": "等待中"})


@app.post("/api/overwatchstats/login/submit")
async def ow_login_submit(request: Request) -> JSONResponse:
    """接收页面回传的 role_id / token，写进**发起人自己**的大神账号（数据库）。"""
    try:
        payload: dict[str, Any] = await request.json()
    except ValueError:
        return JSONResponse({"ok": False, "message": "请求体不是合法 JSON"}, status_code=400)
    auth = str(payload.get("auth") or "")
    allowed, why = _SUBMIT_LIMITER.allow(auth or "anonymous")
    if not allowed:
        return JSONResponse({"ok": False, "message": why}, status_code=429)
    session = _session_or_none(auth)
    if session is None:
        return JSONResponse({"ok": False, "message": "链接已失效，请在群里重新发送「ow登录」"}, status_code=410)
    try:
        role_id = int(payload.get("role_id") or 0)
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "message": "role_id 必须是数字"}, status_code=400)
    token = str(payload.get("token") or "").strip()
    if role_id <= 0 or not token:
        _SUBMIT_LIMITER.fail(auth)
        return JSONResponse({"ok": False, "message": "role_id 与 token 都不能为空"}, status_code=400)

    from .. import pool

    try:
        outcome = await pool.persist_login(session.user_id, session.bot_id, role_id, token, note="网页登录")
    except Exception as exc:  # noqa: BLE001 - 写库失败要明确回给页面
        logger.error(f"[OverwatchStats] 网页登录写数据库失败: {exc}")
        return JSONResponse({"ok": False, "message": f"写入数据库失败: {exc}"}, status_code=500)
    _SUBMIT_LIMITER.reset(auth)
    session.done = True
    session.message = f"role_id {role_id}"
    # 不记录 token 本身
    logger.info(
        f"[OverwatchStats] 网页登录成功：user={session.user_id} role_id={role_id} "
        f"新增={outcome.created} 配对={'有' if outcome.paired else '无'}"
    )
    return JSONResponse({"ok": True, "role_id": role_id, "added": outcome.created, "bnet_id": outcome.bnet_id})


# ⚠️ 这条**动态**路由必须放在最后注册：Starlette 按注册顺序匹配，
# 放在 /login/status、/login/capabilities 之前会把它们一起吞掉
# （页面请求状态拿到的是 HTML 登录页，前端永远显示「等待中」）。
@app.get("/api/overwatchstats/login/{auth_token}")
async def ow_login_page(auth_token: str) -> HTMLResponse:
    """登录页。token 无效/过期时给一句明确提示，而不是 404 空白页。"""
    if _session_or_none(auth_token) is None:
        return HTMLResponse(
            "<h3>链接已失效</h3><p>请重新发送「ow登录」获取新链接。</p>",
            status_code=410,
        )
    script = CONSOLE_SCRIPT
    html = (
        _LOGIN_HTML.replace("__AUTH__", json.dumps(auth_token))
        .replace("__SCRIPT__", script.replace("&", "&amp;").replace("<", "&lt;"))
    )
    # 用「登录页地址」判断协议，而不是 request.url.scheme：
    # 反代后面 request 看到的常是 http，配了 https 域名才是真实情况。
    if not str(cfg.get_config("login_url") or "").strip().lower().startswith("https://"):
        # 页面上提交的 role_id / token 是凭据：明文 http 会被链路上任何人看到。
        # 不阻止（内网自用是常见场景），但必须在页面最显眼处说清楚。
        warn = (
            '<div style="background:#ffe9e9;color:#a61b1b;border:1px solid #f3b5b5;'
            'border-radius:8px;padding:12px 14px;margin-bottom:14px;font-size:14px">'
            "⚠️ 当前页面是 <b>http</b> 明文连接。提交的 role_id / token 会以明文经过网络，"
            "请只在可信内网使用；能配 HTTPS 时把「登录页地址」配成 https://"
            "</div>"
        )
        html = html.replace("<body>", "<body>" + warn, 1)
    return HTMLResponse(html)


def register_login_routes() -> None:
    """路由在模块 import 时已通过 ``@app`` 装饰器注册，这里只做日志。"""
    logger.info("[OverwatchStats] 网页登录路由已就绪：/api/overwatchstats/login/{token}")
