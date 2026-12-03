"""手机号 / 密码登录：在插件页面填凭据，服务端浏览器完成登录并接管会话。

为什么还要走浏览器而不是纯 HTTP：
网易 URS 的登录接口带易盾（yidun）风控，请求体里 ``NECaptchaValidate`` 由
风控脚本生成，纯 HTTP 复现不了。所以这里用真实浏览器把表单填好、提交，
让页面自己去跑风控脚本；只有在风控要求人工介入时，才把验证码图片交给用户。

与扫码的区别：
- 扫码：手机上确认，浏览器不需要人工输入；
- 密码：账号密码由用户提供，插件代填；遇到图片验证码就回传图片让用户补。
"""

from __future__ import annotations

import base64
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from gsuid_core.logger import logger

from .qr_login import (
    _STEALTH_JS,
    DS_HOME,
    QR_TTL,
    _require_playwright,
    profile_dir,
    resolve_and_fetch_token,
)

# 登录框所在的 iframe
URS_FRAME_HINT = "dl.reg.163.com"


@dataclass
class PwdSession:
    """一次密码登录会话。状态由后台线程更新，主线程只读。"""

    user_id: str
    bot_id: str = ""
    status: str = "waiting"  # waiting / need_captcha / done / failed / expired
    message: str = "正在打开登录页…"
    role_id: int = 0
    ds_token: str = ""
    role_id_source: str = ""
    saved: bool = False  # 是否已落库（页面会轮询，防止重复写）
    captcha_image: bytes = b""
    created_at: float = field(default_factory=time.time)
    _thread: threading.Thread | None = None
    _cancel: threading.Event = field(default_factory=threading.Event)
    # 主线程写入、后台线程读取
    _captcha_input: str = ""
    _captcha_ready: threading.Event = field(default_factory=threading.Event)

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
            "has_captcha": bool(self.captcha_image),
        }

    def submit_captcha(self, code: str) -> None:
        self._captcha_input = (code or "").strip()
        self._captcha_ready.set()

    def cancel(self) -> None:
        self._cancel.set()


def _find_urs_frames(page) -> list:
    return [f for f in page.frames if URS_FRAME_HINT in f.url]


def _wait_urs_frames(page, timeout: float = 15.0) -> list:
    """等登录 iframe 真正就绪。

    点「登录」后 iframe 是异步插入的，立刻去找会拿到空列表，
    表现为「没找到使用密码验证登录 / 找不到账号输入框」。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        frames = _find_urs_frames(page)
        for frame in frames:
            try:
                if frame.locator("input").count() > 0:
                    return frames
            except Exception:  # noqa: BLE001 - frame 正在加载
                continue
        page.wait_for_timeout(500)
    return _find_urs_frames(page)


def _switch_to_password_tab(page, timeout_ms: int = 4000) -> bool:
    """切到「使用密码验证登录」。

    网易把密码登录 tab（``a.tab0``）默认设成隐藏（0×0，``offsetParent === null``），
    页面上只露出短信登录。直接点会一直超时，所以先用 JS 把它显示出来，
    再用 force 点击——实测这样密码框才会出现。
    """
    for frame in _find_urs_frames(page):
        try:
            revealed = frame.evaluate(
                """() => {
                  const tab = document.querySelector('a.tab0');
                  const wrap = document.querySelector('.u-tab');
                  if (!tab) return false;
                  if (wrap) {
                    wrap.style.display = 'block';
                    wrap.style.width = 'auto';
                    wrap.style.height = 'auto';
                  }
                  tab.style.display = 'inline-block';
                  tab.style.visibility = 'visible';
                  return true;
                }"""
            )
        except Exception:  # noqa: BLE001 - frame 可能正在重建
            continue
        if not revealed:
            continue
        try:
            frame.locator("a.tab0").click(timeout=timeout_ms, force=True)
            logger.info("[OverwatchStats] 已切到密码登录 tab")
            return True
        except Exception:  # noqa: BLE001 - 换下一个 frame
            continue
    return False


def _frame_has_tab(frame) -> bool:
    """frame 里是否有密码登录 tab 节点（不管它当前是否可见）。"""
    try:
        return bool(frame.evaluate("() => !!document.querySelector('a.tab0')"))
    except Exception:  # noqa: BLE001 - frame 正在重建
        return False


def _dismiss_dialog(page) -> None:
    """关掉「你确定放弃注册吗」这类遮挡弹窗。"""
    for frame in _find_urs_frames(page):
        for sel in ("text=继续", "text=放弃"):
            try:
                if frame.locator(sel).first.is_visible(timeout=500):
                    frame.locator(sel).first.click(timeout=1500)
                    return
            except Exception:  # noqa: BLE001 - 没弹窗就算了
                continue


def _grab_captcha_image(frame) -> bytes:
    """抓登录框里的图片验证码（不是滑块）。"""
    for sel in ("img#checkcode", "img.j-checkcode", "img[id*=checkcode]", "img[class*=checkcode]"):
        try:
            el = frame.locator(sel).first
            if el.count() > 0:
                return el.screenshot()
        except Exception:  # noqa: BLE001 - 换下一个选择器
            continue
    return b""


def start(user_id: str, account: str, password: str, timeout: float = QR_TTL) -> PwdSession:
    """起一个密码登录会话。

    ``account`` 可以是手机号或邮箱，``password`` 是网易账号密码。
    凭据只在本进程内存里用一次，不落盘、不写日志。
    """
    session = PwdSession(user_id=user_id)
    ready = threading.Event()

    def worker() -> None:
        sync_playwright = _require_playwright()
        with sync_playwright() as pw:
            # 与扫码共用同一份持久化配置：同一台设备反复访问，风控更宽松。
            context = pw.chromium.launch_persistent_context(
                str(profile_dir()),
                headless=True,
                viewport={"width": 1280, "height": 900},
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"],
            )
            try:
                context.add_init_script(_STEALTH_JS)
                page = context.pages[0] if context.pages else context.new_page()

                session.message = "正在打开大神登录页…"
                page.goto(DS_HOME, timeout=45000, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                for sel in ("text=登录", "text=登录/注册"):
                    try:
                        page.locator(sel).first.click(timeout=4000)
                        break
                    except Exception:  # noqa: BLE001 - 选择器随版本变
                        continue
                frames = _wait_urs_frames(page)
                logger.info(f"[OverwatchStats] 登录 iframe 就绪，共 {len(frames)} 个")
                # 等登录框里的 tab 节点渲染出来（它是隐藏的，用 DOM 判断而非可见性）
                for _ in range(16):
                    page.wait_for_timeout(500)
                    if any(
                        _frame_has_tab(fr)
                        for fr in page.frames
                        if URS_FRAME_HINT in fr.url
                    ):
                        break
                _dismiss_dialog(page)

                session.message = "正在切到密码登录…"
                if not _switch_to_password_tab(page):
                    logger.warning("[OverwatchStats] 没找到「使用密码验证登录」，可能页面结构变了")
                page.wait_for_timeout(2500)
                _dismiss_dialog(page)
                _wait_urs_frames(page, timeout=8)

                page.wait_for_timeout(1500)

                # 切 tab 后密码框是异步插入的，要轮询等它出现（不能只查一次）
                target = None
                for _ in range(20):
                    for frame in _find_urs_frames(page):
                        try:
                            if frame.locator("input[type=password]").count() > 0:
                                target = frame
                                break
                        except Exception:  # noqa: BLE001 - frame 重建中
                            continue
                    if target is not None:
                        break
                    page.wait_for_timeout(500)
                if target is None:
                    session.status = "failed"
                    session.message = "没找到密码登录表单，网易可能改了登录页，请改用 ow扫码"
                    return

                session.message = "正在填写账号密码…"
                # 页面上有多套表单（短信/邮箱/密码）同时存在，必须只填**可见**的输入框。
                filled = target.evaluate(
                    """([acct, pwd]) => {
                      const vis = Array.from(document.querySelectorAll('input'))
                        .filter(i => i.offsetParent !== null && i.type !== 'hidden' && i.type !== 'checkbox');
                      // 账号框：第一个可见的 text/tel
                      const accBox = vis.find(i => i.type === 'text' || i.type === 'tel');
                      // 密码框：第一个可见的 password
                      const pwdBox = vis.find(i => i.type === 'password');
                      if (!accBox || !pwdBox) return {ok: false, why: !accBox ? 'no_account' : 'no_pwd'};
                      const setVal = (el, v) => {
                        el.focus();
                        el.value = v;
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                      };
                      setVal(accBox, acct);
                      setVal(pwdBox, pwd);
                      return {ok: true};
                    }""",
                    [account, password],
                )
                if not filled.get("ok"):
                    why = filled.get("why")
                    session.status = "failed"
                    session.message = (
                        "找不到密码登录的输入框，网易可能改了登录页，请改用 ow扫码"
                        if why == "no_pwd"
                        else "找不到账号输入框，请改用 ow扫码"
                    )
                    return

                # 勾上协议（没勾会被前端拦住）
                try:
                    target.locator("input[type=checkbox]").last.check(timeout=2000)
                except Exception:  # noqa: BLE001 - 有的版本默认已勾
                    pass

                session.message = "正在提交登录…"
                for sel in ("a.j-login", "text=登录/注册", "button[type=submit]"):
                    try:
                        target.locator(sel).first.click(timeout=3000)
                        break
                    except Exception:  # noqa: BLE001 - 换下一个
                        continue
                page.wait_for_timeout(5000)

                # 风控要求图片验证码时，把图给用户
                if not _wait_logged_in(page, timeout=8):
                    img = b""
                    for frame in _find_urs_frames(page):
                        img = _grab_captcha_image(frame)
                        if img:
                            break
                    if img:
                        session.captcha_image = img
                        session.status = "need_captcha"
                        session.message = "网易要求输入图片验证码，请在页面里填写后继续"
                        if session._captcha_ready.wait(timeout=120):
                            code = session._captcha_input
                            for frame in _find_urs_frames(page):
                                for sel in ("input[name=checkcode]", "input[id*=checkcode]", ".j-inputtext.cktext"):
                                    try:
                                        frame.fill(sel, code, timeout=3000)
                                        for bsel in ("a.j-login", "text=登录/注册"):
                                            try:
                                                frame.locator(bsel).first.click(timeout=2500)
                                                break
                                            except Exception:  # noqa: BLE001
                                                continue
                                        break
                                    except Exception:  # noqa: BLE001
                                        continue
                            page.wait_for_timeout(5000)

                if not _wait_logged_in(page, timeout=20):
                    session.status = "failed"
                    session.message = (
                        "登录没成功。常见原因：账号或密码不对；或网易弹了滑块验证（插件无法自动过）。\n"
                        "可改用 ow扫码，或先在浏览器手动登录后跑网页登录的脚本。"
                    )
                    return

                # 登录成功：复用扫码那套「识别 role_id + 换 token」
                session.message = "登录成功，正在识别 role_id 并换取 token…"
                result = resolve_and_fetch_token(page, 0)
                if result.get("token"):
                    session.ds_token = str(result["token"])
                    session.role_id = int(result.get("role_id") or 0)
                    session.role_id_source = str(result.get("source") or "token响应")
                    session.status = "done"
                    session.message = "登录成功"
                else:
                    session.role_id = int(result.get("role_id") or 0)
                    session.status = "failed"
                    session.message = str(result.get("error") or "登录成功但没能换到 token")
            except BaseException as exc:  # noqa: BLE001 - 线程内必须兜住
                logger.warning(f"[OverwatchStats] 密码登录失败: {exc}")
                session.status = "failed"
                session.message = f"密码登录出错：{exc}"
            finally:
                ready.set()
                try:
                    context.close()
                except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                    pass

    thread = threading.Thread(target=worker, name="ow-pwd-login", daemon=True)
    session._thread = thread
    thread.start()
    ready.wait(timeout=20)
    return session


def _wait_logged_in(page, timeout: float = 20) -> bool:
    """等登录态落地：GOD_UUID 出现即视为已登录。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            state = page.evaluate(
                """() => {
                  const ck = n => (document.cookie.split('; ').find(c => c.startsWith(n + '=')) || '')
                      .split('=').slice(1).join('=');
                  return ck('GOD_UUID') ? 'yes' : 'no';
                }"""
            )
            if state == "yes":
                return True
        except Exception:  # noqa: BLE001 - 页面跳转中，继续等
            pass
        time.sleep(1)
    return False


# ── HTTP 路由 ──────────────────────────────────────────────────────
# 页面提交账号密码 → 后台线程登录 → 页面轮询状态；遇到图片验证码时回传图片。

from fastapi import Request  # noqa: E402 - 放在末尾避免与上面的浏览器逻辑混在一起
from fastapi.responses import JSONResponse  # noqa: E402
from gsuid_core.web_app import app  # noqa: E402

_sessions: dict[str, PwdSession] = {}


def _invalidate_link(auth: str) -> None:
    """凭据一旦完整落库，一次性登录链接立即作废。"""
    from .login import _sessions as _login_sessions

    link = _login_sessions.get(auth)
    if link is not None:
        link.done = True


@app.post("/api/overwatchstats/pwd/start")
async def ow_pwd_start(request: Request) -> JSONResponse:
    """开始密码登录。

    请求体：``{"auth": "<登录链接 token>", "account": "手机号或邮箱", "password": "..."}``
    凭据只在本次请求里用于填表，不落盘、不写日志。
    """
    from .login import _session_or_none

    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - 非法请求体
        return JSONResponse({"ok": False, "message": "请求格式不对"}, status_code=400)
    auth = str(payload.get("auth") or "")
    account = str(payload.get("account") or "").strip()
    password = str(payload.get("password") or "")
    login_session = _session_or_none(auth)
    if login_session is None:
        return JSONResponse({"ok": False, "message": "链接已失效，请重新发送 ow登录"}, status_code=410)
    if not account or not password:
        return JSONResponse({"ok": False, "message": "账号和密码都要填"}, status_code=400)

    old = _sessions.get(auth)
    if old is not None and not old.finished:
        old.cancel()
    session = start(auth, account, password)
    # 凭据要落到「谁的」名下：会话里存的是链接 token，必须换成真实 user_id / bot_id
    session.user_id = login_session.user_id
    session.bot_id = login_session.bot_id
    _sessions[auth] = session
    logger.info(f"[OverwatchStats] 密码登录已启动 auth_len={len(auth)}")
    return JSONResponse({"ok": True, "status": session.status, "message": session.message})


@app.get("/api/overwatchstats/pwd/status")
async def ow_pwd_status(auth: str = "") -> JSONResponse:
    """查询密码登录进度；需要图片验证码时返回 base64 图片。"""
    session = _sessions.get(auth)
    if session is None:
        return JSONResponse({"ok": False, "message": "没有进行中的登录"}, status_code=404)
    body = {"ok": True, **session.snapshot()}
    if session.status == "need_captcha" and session.captcha_image:
        body["captcha"] = "data:image/png;base64," + base64.b64encode(session.captcha_image).decode()
    if session.role_id > 0 and not session.saved:
        from .. import pool

        note = "密码登录" if session.ds_token else "密码登录识别到 role_id，待补 token"
        try:
            outcome = await pool.persist_login(
                session.user_id, session.bot_id, session.role_id, session.ds_token, note=note
            )
            session.saved = True
            body["saved"] = True
            body["added"] = outcome.created
            body["bnet_id"] = outcome.bnet_id
            if session.ds_token:
                _invalidate_link(auth)
        except Exception as exc:  # noqa: BLE001 - 写库失败要告诉页面
            logger.error(f"[OverwatchStats] 密码登录结果写入数据库失败: {exc}")
            body["saved"] = False
            body["message"] = "拿到 role_id 了，但写入数据库失败，请查看 GsCore 日志"
    return JSONResponse(body)


@app.post("/api/overwatchstats/pwd/captcha")
async def ow_pwd_captcha(request: Request) -> JSONResponse:
    """提交图片验证码，让后台线程继续登录。"""
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - 非法请求体
        return JSONResponse({"ok": False, "message": "请求格式不对"}, status_code=400)
    auth = str(payload.get("auth") or "")
    code = str(payload.get("code") or "").strip()
    session = _sessions.get(auth)
    if session is None:
        return JSONResponse({"ok": False, "message": "没有进行中的登录"}, status_code=404)
    if not code:
        return JSONResponse({"ok": False, "message": "验证码不能为空"}, status_code=400)
    session.submit_captcha(code)
    return JSONResponse({"ok": True})
