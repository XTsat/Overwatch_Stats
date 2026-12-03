"""大神扫码登录：无头浏览器替你完成「扫码 → 登录 → 签名 → 取 token」。

为什么必须用浏览器：大神取 token 的接口要 ``GL-CheckSum`` / ``GL-Nonce``，
签名由 ``https://g.166.net/opd/latest/sig/bootstrap.js`` 里的 WASM 生成，
只能在大神页面上下文里跑。所以这里起一个无头 Chromium，
二维码与登录态都在这同一个浏览器里，扫完直接在页面里签名取 token。

关键约束：**二维码的 uuid 与登录 cookie 属于同一个浏览器会话**，
因此「出码」和「轮询/取 token」必须在同一个 context 里，不能拆成两次请求。

依赖：``playwright`` + Chromium。缺依赖时抛 ``LoginUnavailable``，
由上层降级为「网页一键登录」（手动填 role_id / token）。
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from gsuid_core.logger import logger

DS_HOME = "https://ds.163.com/"
QR_TTL = 180.0

# 二维码状态码
_ST_WAITING = {"408", "400"}      # 未扫码 / 已扫待确认
_ST_OK = "200"
_ST_DEAD = {"403", "404", "410"}  # 二维码失效


class LoginUnavailable(Exception):
    """环境不具备扫码登录条件（缺 playwright / Chromium）。"""


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise LoginUnavailable(
            "当前环境没有 playwright，无法扫码登录。"
            "可执行 pip install playwright && playwright install chromium 后重启；"
            "或改用网页方式手动填 role_id 与 token。"
        ) from exc
    return sync_playwright


@dataclass
class QrSession:
    """一次扫码登录会话。状态由后台线程更新，主线程只读。"""

    user_id: str
    qr_image: bytes = b""
    status: str = "waiting"          # waiting / scanned / done / failed / expired
    message: str = "请用大神 App 扫码"
    role_id: int = 0
    ds_token: str = ""
    created_at: float = field(default_factory=time.time)
    _thread: threading.Thread | None = None
    _cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def expired(self) -> bool:
        return time.time() - self.created_at > QR_TTL

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed", "expired")

    def snapshot(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "role_id": self.role_id,
            "expired": self.expired,
        }

    def cancel(self) -> None:
        self._cancel.set()


# ── 页面脚本 ──────────────────────────────────────────────────────

# 打开登录面板并抓到二维码地址
_GRAB_QR_JS = """async () => {
  const find = () => Array.from(document.querySelectorAll('img'))
    .map(e => e.src).find(s => s && s.includes('getGeneralUrlQrcode'));
  for (let i = 0; i < 60; i++) {
    const u = find();
    if (u) return u;
    await new Promise(r => setTimeout(r, 250));
  }
  return '';
}"""

# 轮询扫码状态（JSONP 形式）
_POLL_JS = """async (uuid) => {
  const url = 'https://q.reg.163.com/qrcode/qrcodeauthstatus'
    + '?product=godlike_web&uuid=' + encodeURIComponent(uuid) + '&callback=cb';
  try {
    const r = await fetch(url, {credentials: 'include'});
    const t = await r.text();
    const m = t.match(/^[^(]*\\((.*)\\)\\s*;?$/s);
    return m ? JSON.parse(m[1]) : {raw: t};
  } catch (e) { return {retCode: 'ERR', raw: String(e)}; }
}"""

# 登录后用页面自己的 sig 模块签名并取 token
_FETCH_TOKEN_JS = """async (roleId) => {
  const body = JSON.stringify({
    appKey: 'bn', roleId: String(roleId), server: '1', source: 1, type: 'yearly'
  });
  const mod = await window.sig.default();
  const s = JSON.parse(mod.gen_sign(body));
  const cookie = n => (document.cookie.split('; ').find(c => c.startsWith(n + '=')) || '')
      .split('=').slice(1).join('=');
  const r = await fetch('https://inf.ds.163.com/v1/web/game/report/getReportToken', {
    method: 'POST',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json;charset=UTF-8',
      'GL-ClientType': '61',
      'GL-DeviceId': localStorage.getItem('ns-client-id')
          || localStorage.getItem('ds-website-uuid') || '',
      'GL-Uid': cookie('GOD_UUID'),
      'GL-X-XSRF-TOKEN': cookie('GL-XSRF-TOKEN'),
      'GL-CheckSum': s.sign,
      'GL-Nonce': String(s.timestamp),
    },
    body,
  });
  const t = await r.text();
  try {
    const j = JSON.parse(t);
    return {token: (j.result || {}).token || '', roleId: (j.result || {}).roleId || '', raw: t.slice(0, 200)};
  } catch (e) {
    return {token: '', roleId: '', raw: t.slice(0, 200)};
  }
}"""


def start(user_id: str, role_id: int, timeout: float = QR_TTL) -> QrSession:
    """起一个扫码会话：同步打开浏览器并抓到二维码，返回带图片的会话。

    浏览器会留在后台线程里继续轮询，直到扫码完成、超时或被取消。
    """
    session = QrSession(user_id=user_id, role_id=role_id)
    ready = threading.Event()
    error: list[BaseException] = []

    def worker() -> None:
        sync_playwright = _require_playwright()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 900})
                page.goto(DS_HOME, timeout=45000, wait_until="domcontentloaded")
                for sel in ("text=登录", "text=登录/注册"):
                    try:
                        page.locator(sel).first.click(timeout=4000)
                        break
                    except Exception:  # noqa: BLE001 - 选择器随页面版本变，找不到就跳过
                        continue
                src = page.evaluate(_GRAB_QR_JS)
                if not src:
                    raise RuntimeError("没能在页面上找到登录二维码")
                match = re.search(r"uuid=([0-9a-f]+)", src)
                if not match:
                    raise RuntimeError("二维码地址里没有 uuid")
                uuid = match.group(1)
                resp = page.request.get(src)
                if resp.status != 200:
                    raise RuntimeError(f"下载二维码失败 HTTP {resp.status}")
                session.qr_image = resp.body()
                ready.set()

                # ── 轮询扫码 ──
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if session._cancel.is_set():
                        session.status = "expired"
                        session.message = "已取消"
                        return
                    state = page.evaluate(_POLL_JS, uuid)
                    code = str(state.get("retCode") or "")
                    if code == _ST_OK:
                        break
                    if code in _ST_DEAD:
                        session.status = "expired"
                        session.message = "二维码已失效，请重新发送 ow扫码"
                        return
                    if code not in _ST_WAITING:
                        logger.debug(f"[OverwatchStats] 扫码状态异常: {state}")
                    time.sleep(2)
                else:
                    session.status = "expired"
                    session.message = "等待扫码超时，请重新发送 ow扫码"
                    return

                # ── 扫码成功：等登录态落地，再取 token ──
                session.status = "scanned"
                session.message = "已扫码，正在换取 token…"
                page.wait_for_timeout(2500)
                page.goto(DS_HOME, timeout=45000, wait_until="domcontentloaded")
                page.wait_for_timeout(1500)

                result = page.evaluate(_FETCH_TOKEN_JS, role_id)
                token = str(result.get("token") or "")
                if not token:
                    session.status = "failed"
                    session.message = f"取 token 失败：{result.get('raw', '')[:120]}"
                    return
                session.ds_token = token
                try:
                    session.role_id = int(result.get("roleId") or role_id)
                except (TypeError, ValueError):
                    session.role_id = role_id
                session.status = "done"
                session.message = "登录成功"
            except BaseException as exc:  # noqa: BLE001 - 线程内必须兜住所有异常
                if isinstance(exc, LoginUnavailable):
                    error.append(exc)
                else:
                    logger.warning(f"[OverwatchStats] 扫码登录失败: {exc}")
                    session.status = "failed"
                    session.message = f"扫码登录失败：{exc}"
            finally:
                ready.set()
                browser.close()

    thread = threading.Thread(target=worker, name="ow-qr-login", daemon=True)
    session._thread = thread
    thread.start()
    ready.wait(timeout=90)
    if error:
        raise error[0]
    if not session.qr_image:
        session.status = "failed"
        session.message = session.message or "二维码生成超时"
        raise LoginUnavailable(session.message)
    return session
