"""网页一键登录：在浏览器里跑完大神取 token 的流程，结果直接写回插件配置。

背景：大神取 token 必须用「页面自己的签名模块」（``window.sig.default().gen_sign``），
纯后端拿不到签名，所以这件事只能发生在打开了 ds.163.com 的浏览器里。

做法（参考 NTEUID / MinecraftQueqiao 的登录页思路）：
1. 群里发「ow登录」→ 插件生成一次性 token，回一个只对该 token 有效的网页链接；
2. 用户在浏览器打开链接（需已登录 ds.163.com），页面引导取 role_id、调用同源接口取 token；
3. 页面把 role_id / token POST 回来，插件写入「大神账号」配置，链接随即作废。

安全边界：
- token 一次性、限时（10 分钟）、绑定发起人的 user_id；
- 写回配置前不打印 token；
- 页面不落任何第三方脚本，全部同源内联。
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

# 登录会话：token → 会话。进程内内存即可，重启后链接失效属于预期。
_LOGIN_TTL = 600.0
_sessions: dict[str, "LoginSession"] = {}


@dataclass
class LoginSession:
    user_id: str
    created_at: float = field(default_factory=time.time)
    done: bool = False
    message: str = ""

    @property
    def expired(self) -> bool:
        return time.time() - self.created_at > _LOGIN_TTL


def _purge() -> None:
    for key in [k for k, v in _sessions.items() if v.expired or v.done]:
        _sessions.pop(key, None)


def create_session(user_id: str) -> str:
    """新建一次性登录会话，返回可拼进 URL 的 token。"""
    _purge()
    token = secrets.token_urlsafe(24)
    _sessions[token] = LoginSession(user_id=user_id)
    return token


def _session_or_none(token: str) -> LoginSession | None:
    """取可用会话：过期或已提交过的一律视为失效（一次性链接）。"""
    session = _sessions.get(token)
    if session is None or session.expired or session.done:
        return None
    return session


_LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>守望先锋数据 · 一键获取大神凭据</title>
<style>
  :root { color-scheme: light dark; --fg:#1b1b1f; --muted:#6b6b76; --bg:#f6f7fb; --card:#fff; --accent:#f99e1a; --ok:#1a7f37; --err:#c62828; }
  @media (prefers-color-scheme: dark) { :root { --fg:#e8e8ee; --muted:#9a9aa6; --bg:#14151a; --card:#1d1f26; } }
  * { box-sizing: border-box; }
  body { margin:0; padding:24px 16px 64px; background:var(--bg); color:var(--fg);
         font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; }
  .wrap { max-width: 680px; margin: 0 auto; }
  h1 { font-size: 22px; margin: 0 0 4px; }
  .sub { color: var(--muted); font-size: 13px; margin-bottom: 20px; }
  .card { background: var(--card); border-radius: 12px; padding: 18px 20px; margin-bottom: 14px;
          box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .step { display:flex; gap:10px; align-items:flex-start; }
  .num { flex:0 0 24px; height:24px; border-radius:50%; background:var(--accent); color:#20140a;
         font-weight:700; font-size:13px; display:grid; place-items:center; }
  label { display:block; font-size:13px; color:var(--muted); margin:12px 0 6px; }
  input { width:100%; padding:10px 12px; font-size:15px; border-radius:8px;
          border:1px solid rgba(128,128,128,.35); background:transparent; color:inherit; }
  button { margin-top:14px; padding:10px 18px; font-size:15px; font-weight:600; border:0;
           border-radius:8px; background:var(--accent); color:#20140a; cursor:pointer; }
  button:disabled { opacity:.5; cursor:default; }
  .out { margin-top:14px; font-size:13px; white-space:pre-wrap; word-break:break-all; }
  .ok { color: var(--ok); } .err { color: var(--err); }
  code { background: rgba(128,128,128,.18); padding:1px 5px; border-radius:4px; font-size:13px; }
  a { color: var(--accent); }
</style>
</head>
<body>
<div class="wrap">
  <h1>守望先锋数据 · 一键获取大神凭据</h1>
  <div class="sub">在同一个浏览器里跑完流程，role_id 与 token 会自动写回机器人配置。链接 10 分钟内有效、只能提交一次。</div>

  <div class="card step">
    <div class="num">1</div>
    <div>
      <strong>先登录大神</strong>
      <div class="sub" style="margin:4px 0 0">没登录的话下一步取不到 token。</div>
      <button onclick="window.open('https://ds.163.com/','_blank')">打开 ds.163.com 登录</button>
    </div>
  </div>

  <div class="card step">
    <div class="num">2</div>
    <div style="flex:1">
      <strong>填 role_id 并获取 token</strong>
      <label for="roleId">role_id（数字）</label>
      <input id="roleId" inputmode="numeric" placeholder="例如 100000001" autocomplete="off">
      <div class="sub" style="margin-top:8px">取法：充值中心 → 守望先锋 → F12 → Network → 搜 <code>role_id</code>。</div>
      <button id="go" onclick="run()">获取并提交</button>
      <div id="out" class="out"></div>
    </div>
  </div>
</div>

<script>
const AUTH = __AUTH__;

function show(text, cls) {
  const el = document.getElementById('out');
  el.textContent = text;
  el.className = 'out ' + (cls || '');
}

function getCookie(name) {
  return (document.cookie.split('; ').find(r => r.startsWith(name + '=')) || '').split('=').slice(1).join('=');
}

async function run() {
  const btn = document.getElementById('go');
  const roleId = (document.getElementById('roleId').value || '').trim();
  if (!/^\\d+$/.test(roleId)) { show('role_id 必须是纯数字', 'err'); return; }
  btn.disabled = true;
  show('正在请求大神签名…');
  try {
    const body = JSON.stringify({ appKey: 'bn', roleId, server: '1', source: 1, type: 'yearly' });
    const sigMod = await window.sig.default();
    const signObj = JSON.parse(sigMod.gen_sign(body));
    const deviceId = localStorage.getItem('ns-client-id') || localStorage.getItem('ds-website-uuid') || '';
    const resp = await fetch('https://inf.ds.163.com/v1/web/game/report/getReportToken', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json;charset=UTF-8',
        'GL-ClientType': '61',
        'GL-DeviceId': deviceId,
        'GL-Uid': getCookie('GOD_UUID'),
        'GL-X-XSRF-TOKEN': getCookie('GL-XSRF-TOKEN'),
        'GL-CheckSum': signObj.sign,
        'GL-Nonce': String(signObj.timestamp),
      },
      body,
    });
    const text = await resp.text();
    let data = null;
    try { data = JSON.parse(text); } catch (e) {}
    const token = data && data.result && data.result.token;
    if (!token) {
      show('没有拿到 token（HTTP ' + resp.status + '）。请确认已登录大神、role_id 正确。\\n原始返回：' + text.slice(0, 300), 'err');
      btn.disabled = false;
      return;
    }
    show('拿到 token，正在写回机器人配置…');
    const save = await fetch('/api/overwatchstats/login/submit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auth: AUTH, role_id: Number(roleId), token: token }),
    });
    const result = await save.json();
    if (result.ok) {
      show('✅ 已保存：role_id ' + result.role_id + '\\n可以关掉这个页面，回群里直接查战绩了。', 'ok');
    } else {
      show('❌ 写回失败：' + (result.message || '未知错误'), 'err');
      btn.disabled = false;
    }
  } catch (e) {
    show('出错了：' + e + '\\n常见原因：没登录大神，或浏览器拦截了跨站请求。', 'err');
    btn.disabled = false;
  }
}
</script>
</body>
</html>
"""


@app.get("/overwatchstats/login/{auth_token}")
async def ow_login_page(auth_token: str) -> HTMLResponse:
    """登录页。token 无效/过期时给一句明确提示，而不是 404 空白页。"""
    if _session_or_none(auth_token) is None:
        return HTMLResponse(
            "<h3>链接已失效</h3><p>请在群里重新发送「ow登录」获取新链接。</p>",
            status_code=410,
        )
    return HTMLResponse(_LOGIN_HTML.replace("__AUTH__", json.dumps(auth_token)))


@app.post("/api/overwatchstats/login/submit")
async def ow_login_submit(request: Request) -> JSONResponse:
    """接收页面回传的 role_id / token，写进「大神账号」配置。"""
    try:
        payload: dict[str, Any] = await request.json()
    except ValueError:
        return JSONResponse({"ok": False, "message": "请求体不是合法 JSON"}, status_code=400)
    auth = str(payload.get("auth") or "")
    session = _session_or_none(auth)
    if session is None:
        return JSONResponse({"ok": False, "message": "链接已失效，请在群里重新发送「ow登录」"}, status_code=410)
    try:
        role_id = int(payload.get("role_id") or 0)
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "message": "role_id 必须是数字"}, status_code=400)
    token = str(payload.get("token") or "").strip()
    if role_id <= 0 or not token:
        return JSONResponse({"ok": False, "message": "role_id 与 token 都不能为空"}, status_code=400)

    accounts = [dict(item) for item in (cfg.get_config("dashen_accounts") or []) if isinstance(item, dict)]
    replaced = False
    for item in accounts:
        try:
            if int(item.get("role_id") or 0) == role_id:
                item["token"] = token
                replaced = True
                break
        except (TypeError, ValueError):
            continue
    if not replaced:
        accounts.append({"role_id": role_id, "token": token, "note": "网页一键登录"})
    cfg.CONFIG.set_config("dashen_accounts", accounts)
    session.done = True
    session.message = f"role_id {role_id}"
    # 不记录 token 本身
    logger.info(f"[OverwatchStats] 网页一键登录成功：user={session.user_id} role_id={role_id} 新增={not replaced}")
    return JSONResponse({"ok": True, "role_id": role_id, "replaced": replaced})


def register_login_routes() -> None:
    """路由在模块 import 时已通过 ``@app`` 装饰器注册，这里只做日志。"""
    logger.info("[OverwatchStats] 网页一键登录路由已就绪：/overwatchstats/login/{token}")
