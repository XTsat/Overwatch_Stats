"""大神扫码登录：无头浏览器替你完成「扫码 → 登录 → 自动识别 role_id → 签名取 token」。

为什么必须用浏览器：大神取 token 的接口要 ``GL-CheckSum`` / ``GL-Nonce``，
签名由 ``https://g.166.net/opd/latest/sig/bootstrap.js`` 里的 WASM 生成，
只能在大神页面上下文里跑。所以这里起一个无头 Chromium，
二维码与登录态都在这同一个浏览器里，扫完直接在页面里签名取 token。

**role_id 自动识别**：扫码后浏览器已处于登录态，此时在 ds.163.com 页面上下文里
查充值中心接口 ``/v1/plutusuinfo/blizzard/accounts``（该接口只对 ``*.ds.163.com``
放行 CORS），拿不到就退回扫 localStorage 里的角色缓存，再拿不到才让用户手填。
详见 ``_RESOLVE_ROLE_ID_JS``。

依赖：``playwright`` + Chromium。缺依赖时抛 ``LoginUnavailable``，
由上层降级为「网页登录」（在浏览器控制台跑脚本，或手动填 role_id / token）。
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

# 二维码状态码（网易统一登录 q.reg.163.com 的约定）
#
# 408 = 还没扫；400 = 已扫码、等待手机端确认；200 = 登录完成。
# 之前把 408/400 合并成「等待中」，导致扫码瞬间与等待扫码无法区分，
# 用户永远收不到「有人扫码了」的中间态提示。
_ST_NOT_SCANNED = {"408"}
_ST_SCANNED = {"400"}             # 已扫码，等手机确认
_ST_OK = "200"
_ST_DEAD = {"403", "404", "410"}  # 二维码失效
_ST_WAITING = _ST_NOT_SCANNED | _ST_SCANNED


class LoginUnavailable(Exception):
    """环境不具备扫码登录条件（缺 playwright / Chromium）。"""


# 与前端 JS 里 ID_KEYS 保持一致：不同接口字段名不一样，统一按这些键取值。
_ROLE_ID_KEYS = ("role_id", "roleId", "bind_role_id", "appRoleId", "account", "roleid")


def _deep_role_ids(node: object, depth: int = 0) -> list[int]:
    """深度遍历响应，收集所有「像 role_id」的正整数。

    与页面里 ``pickAll`` 同一套规则：命中已知键名且是 4 位以上数字才算，
    避免把时间戳、数量等普通数字误当成 role_id。
    """
    found: list[int] = []
    if depth > 6 or node is None:
        return found
    if isinstance(node, list):
        for item in node:
            found.extend(_deep_role_ids(item, depth + 1))
        return found
    if not isinstance(node, dict):
        return found
    for key in _ROLE_ID_KEYS:
        value = node.get(key)
        if value is None or isinstance(value, bool):
            continue
        text = str(value).strip()
        if text.isdigit() and len(text) >= 4:
            number = int(text)
            if number not in found:
                found.append(number)
    for value in node.values():
        if isinstance(value, (dict, list)):
            found.extend(_deep_role_ids(value, depth + 1))
    return found


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise LoginUnavailable(
            "当前环境没有 playwright，无法扫码登录。"
            "可执行 pip install playwright && playwright install chromium 后重启；"
            "或改用 ow登录 的网页方式。"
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
    role_id_source: str = ""          # api / localStorage / token / 手动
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
# 反无头检测。
#
# 大神接口会对**无头浏览器**的签名返回 825「签名无效」，而同样的代码在有头
# 浏览器里能正常换到 token（已实测：headed 拿到 token，headless 恒 825）。
# 这些补丁把最常被检测的几个特征抹平，让无头模式的指纹与真实浏览器一致。
_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh']});
window.chrome = window.chrome || {runtime: {}};
"""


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

# 轮询扫码状态。
#
# 必须用 JSONP（动态 <script>）而不是 fetch：q.reg.163.com 的
# /qrcode/qrcodeauthstatus 只返回 JSONP，**不带任何 access-control-allow-origin**，
# 在页面里 fetch 会被 CORS 拦掉，表现为 TypeError: Failed to fetch。
# 之前正因为此，轮询永远拿不到真实状态，扫码后状态一直停在 waiting，
# 用户看到的就是「扫完没有任何提示」。
_POLL_JS = """async (uuid) => {
  return new Promise((resolve) => {
    const cb = "owcb_" + Math.random().toString(36).slice(2);
    const script = document.createElement("script");
    let settled = false;
    const finish = (v) => {
      if (settled) return;
      settled = true;
      try { delete window[cb]; } catch (e) { window[cb] = undefined; }
      if (script.parentNode) script.parentNode.removeChild(script);
      resolve(v);
    };
    window[cb] = (data) => finish(data || {});
    script.onerror = () => finish({retCode: "ERR", raw: "script load error"});
    script.src = "https://q.reg.163.com/qrcode/qrcodeauthstatus"
      + "?product=godlike_web&uuid=" + encodeURIComponent(uuid)
      + "&callback=" + cb;
    document.head.appendChild(script);
    setTimeout(() => finish({retCode: "TIMEOUT"}), 6000);
  });
}"""

# 登录后自动识别 role_id。
#
# 关键前提：扫码登录落在 ds.163.com，cookie 的 domain 是 ``.ds.163.com``，
# 覆盖 pay.ds.163.com / pay-api.ds.163.com，所以充值中心的接口也带着登录态。
# 但充值中心是**独立子域**，在 ds.163.com 页面里跨域 fetch 它会被 CORS 拦，
# 因此这里先跳到 pay.ds.163.com 再发请求——同源、且能读到页面自己写的 localStorage。
#
# 多个候选接口 + 深度遍历，是因为返回结构因账号/版本而异，只赌一个字段必然漏。
_RESOLVE_ROLE_ID_JS = """async () => {
  const out = {roleId: '', source: '', tried: [], candidates: []};
  // 注意：守望先锋在**充值中心**的游戏编号是 ld5，而**战报签名**用的 appKey 是 bn。
  // 两者不是一个东西——查角色列表必须用 ld5，拿 token 才用 bn。
  // 之前全用 bn 查角色，所以一直拿不到真实角色。
  const GAMES = ['ld5', 'bn'];
  const CANDIDATES = [];
  for (const g of GAMES) {
    CANDIDATES.push({name: 'role_binding_' + g, url: 'https://pay-api.ds.163.com/api/self-charge/channel-role-binding/query?game_code=' + g});
    CANDIDATES.push({name: 'role_list_' + g, url: 'https://pay-api.ds.163.com/api/self-charge/role_list?game_code=' + g});
    CANDIDATES.push({name: 'accounts_' + g, url: 'https://payms.ds.163.com/v1/plutusuinfo/blizzard/accounts?game_code=' + g});
  }
  CANDIDATES.push({name: 'my_game_list', url: 'https://pay-api.ds.163.com/api/self-charge/my_game_list'});
  const ID_KEYS = ['role_id', 'roleId', 'bind_role_id', 'appRoleId', 'account', 'roleid'];
  // 收集全部候选（不是只取第一个）：一个账号可能绑定多个角色，
  // 真伪最终由 getReportToken 的响应判定。
  const pickAll = (node, depth, acc) => {
    if (!node || depth > 6) return acc;
    if (Array.isArray(node)) {
      for (const it of node) pickAll(it, depth + 1, acc);
      return acc;
    }
    if (typeof node !== 'object') return acc;
    for (const key of ID_KEYS) {
      const v = node[key];
      if (v !== undefined && v !== null && /^\\d{4,}$/.test(String(v).trim())) {
        const s = String(v).trim();
        if (!acc.includes(s)) acc.push(s);
      }
    }
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') pickAll(v, depth + 1, acc);
    }
    return acc;
  };

  for (const c of CANDIDATES) {
    try {
      const r = await fetch(c.url, {credentials: 'include'});
      const text = await r.text();
      let j = null;
      try { j = JSON.parse(text); } catch (e) { out.tried.push(c.name + ':非JSON'); continue; }
      if (j && (j.code === 410 || j.code === 403 || j.success === false)) {
        out.tried.push(c.name + ':未登录');
        continue;
      }
      const found = pickAll(j, 0, []);
      if (found.length) {
        out.roleId = found[0];
        out.candidates = found.slice(0, 8);
        out.source = c.name;
        return out;
      }
      out.tried.push(c.name + ':无角色');
    } catch (e) { out.tried.push(c.name + ':请求失败'); }
  }

  try {
    const keys = Object.keys(localStorage).filter(
      (k) => /_bn_role_list$/.test(k) || /-bn-role$/.test(k) || /bn.*role/i.test(k)
    );
    for (const key of keys) {
      let v = null;
      try { v = JSON.parse(localStorage.getItem(key)); } catch (e) { continue; }
      const found = pickAll(v, 0, []);
      if (found.length) {
        out.roleId = found[0];
        out.candidates = found.slice(0, 8);
        out.source = 'localStorage:' + key;
        return out;
      }
    }
  } catch (e) { /* 忽略 */ }

  // 充值中心会把选中角色写进 URL（actRoleId / role_id / roleId 都见过）。
  // 这里只把它当作「候选」：真伪由 getReportToken 响应里的 result.roleId 复核，
  // 对不上就丢弃，所以即使拿到推广位 ID 也不会污染配置。
  try {
    const all = location.href + ' ' + document.documentElement.innerHTML;
    const re = /[?&](?:actRoleId|role_id|roleId)=(\\d{4,})/g;
    const seen = [];
    let m;
    while ((m = re.exec(all)) !== null) {
      if (!seen.includes(m[1])) seen.push(m[1]);
    }
    if (seen.length) {
      out.roleId = seen[0];
      out.candidates = seen.slice(0, 5);
      out.source = '页面链接';
    }
  } catch (e) { /* 忽略 */ }
  return out;
}"""

# 充值中心：跳转后让页面自己拉角色列表。
# 首页不会拉角色；/channel-role-binding/bn（守望先锋=bn）会请求
# channel-role-binding/query 并拿到该账号下的真实角色，是最可靠的来源。
_PAY_HOME = "https://pay.ds.163.com/"
# 守望先锋在充值中心是 ld5（bn 是战报接口的 appKey，不能混用）
_PAY_BIND_PAGE = "https://pay.ds.163.com/channel-role-binding/ld5"


# 登录后用页面自己的 sig 模块签名并取 token
# 等登录态真正落地：GL-Uid 来自 GOD_UUID cookie，空的话取 token 会被判「签名无效」。
# 扫码确认后 cookie 不是立刻写入，必须主动等，而不是固定 sleep 几秒碰运气。
_WAIT_LOGIN_JS = """async () => {
  const ck = n => (document.cookie.split('; ').find(c => c.startsWith(n + '=')) || '')
      .split('=').slice(1).join('=');
  for (let i = 0; i < 40; i++) {
    if (ck('GOD_UUID')) {
      return {ok: true, uid: ck('GOD_UUID'), xsrf: !!ck('GL-XSRF-TOKEN')};
    }
    await new Promise(r => setTimeout(r, 500));
  }
  return {ok: false, uid: '', xsrf: !!ck('GL-XSRF-TOKEN')};
}"""


_FETCH_TOKEN_JS = """async (roleId) => {
  const body = JSON.stringify({
    appKey: 'bn', roleId: String(roleId), server: '1', source: 1, type: 'yearly'
  });
  const cookie = n => (document.cookie.split('; ').find(c => c.startsWith(n + '=')) || '')
      .split('=').slice(1).join('=');
  // 没登录时 GL-Uid 为空，上游只会回一句「签名无效」，把人误导到签名上去。
  // 这里直接给出可读原因，而不是让调用方去猜。
  if (!cookie('GOD_UUID')) {
    return {token: '', roleId: '', raw: 'NOT_LOGGED_IN: 缺少 GOD_UUID，登录态没建立'};
  }
  const mod = await window.sig.default();
  const s = JSON.parse(mod.gen_sign(body));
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


def start(user_id: str, role_id: int = 0, timeout: float = QR_TTL) -> QrSession:
    """起一个扫码会话：同步打开浏览器并抓到二维码，返回带图片的会话。

    浏览器会留在后台线程里继续轮询，直到扫码完成、超时或被取消。
    ``role_id`` 可留 0：登录成功后会自动识别，识别不到才置为失败并提示手填。
    """
    session = QrSession(user_id=user_id, role_id=role_id)
    ready = threading.Event()
    error: list[BaseException] = []

    def worker() -> None:
        sync_playwright = _require_playwright()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    # 关掉自动化标志，配合 _STEALTH_JS 一起降低被识别概率
                    "--disable-blink-features=AutomationControlled",
                ]
            )
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                context.add_init_script(_STEALTH_JS)
                page = context.new_page()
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
                    try:
                        state = page.evaluate(_POLL_JS, uuid)
                    except Exception as exc:  # noqa: BLE001
                        # 扫码后页面常常会自动跳转（登录成功会重定向），
                        # 此时 evaluate 会报 "Execution context was destroyed"。
                        # 这其实**是好消息**：说明登录动作已经发生。
                        msg = str(exc)
                        if "Execution context was destroyed" in msg or "navigation" in msg.lower():
                            logger.info("[OverwatchStats] 检测到页面跳转，判断为已登录，进入取 token 阶段")
                            break
                        logger.debug(f"[OverwatchStats] 轮询异常，继续等待: {exc}")
                        time.sleep(2)
                        continue
                    code = str(state.get("retCode") or "")
                    if code == _ST_OK:
                        break
                    if code in _ST_DEAD:
                        session.status = "expired"
                        session.message = "二维码已失效，请重新发送 ow扫码"
                        return
                    if code in _ST_SCANNED and session.status == "waiting":
                        # 中间态：手机已扫，等用户在大神 App 里点确认
                        session.status = "scanned"
                        session.message = "已扫码，请在手机上确认登录"
                        logger.info("[OverwatchStats] 检测到二维码已被扫描，等待手机端确认")
                    if code not in _ST_WAITING:
                        # TIMEOUT / ERR 多为网络抖动或页面被跳走，继续等而不是判死
                        logger.debug(f"[OverwatchStats] 扫码状态异常，继续等待: {state}")
                    time.sleep(2)
                else:
                    session.status = "expired"
                    session.message = "等待扫码超时，请重新发送 ow扫码"
                    return

                # ── 扫码确认完成：进入换 token 阶段 ──
                session.status = "processing"
                session.message = "已确认，正在换取 token…"
                # 等登录态写入 cookie（GOD_UUID），否则 GL-Uid 为空会被判签名无效。
                #
                # 关键：确认扫码后**不要立刻跳转**。页面此时还在做「用扫码结果换会话」
                # 的请求，马上 goto 会把这次请求打断，GOD_UUID 就永远写不进来。
                # 所以先在原页面等，等不到再重新加载页面（加载后有 cookie 也能续上）。
                login_state = {"ok": False, "uid": ""}
                try:
                    page.wait_for_timeout(2000)
                    login_state = page.evaluate(_WAIT_LOGIN_JS)
                except Exception as exc:  # noqa: BLE001 - 原页等不到就靠下面重载
                    logger.debug(f"[OverwatchStats] 在原页面等待登录态失败: {exc}")
                if login_state.get("ok"):
                    logger.info("[OverwatchStats] 登录态已就绪（GOD_UUID 已写入）")
                else:
                    for attempt in range(3):
                        try:
                            page.goto(DS_HOME, timeout=45000, wait_until="domcontentloaded")
                            login_state = page.evaluate(_WAIT_LOGIN_JS)
                        except Exception as exc:  # noqa: BLE001 - 重试下一轮
                            logger.debug(f"[OverwatchStats] 等待登录态失败（第 {attempt + 1} 次）: {exc}")
                            login_state = {"ok": False, "uid": ""}
                        if login_state.get("ok"):
                            logger.info(f"[OverwatchStats] 重新加载后登录态就绪（第 {attempt + 1} 次）")
                            break
                        logger.info(f"[OverwatchStats] 登录态尚未就绪（第 {attempt + 1} 次），稍后重试")
                        page.wait_for_timeout(2000)
                if login_state.get("ok"):
                    logger.info("[OverwatchStats] 登录态已就绪（GOD_UUID 已写入）")
                else:
                    logger.warning("[OverwatchStats] 登录态未就绪：GOD_UUID 为空，取 token 很可能失败")

                # ── 取 token，并借响应里的 roleId 复核身份 ──
                #
                # 权威来源是 getReportToken 的 result.roleId：只要有一个候选 ID
                # 能换出 token，响应里的 roleId 就是真实值。因此这里不追求
                # 「先准确识别 ID」，而是「先拿到能换 token 的 ID，再用响应纠正」。
                candidates: list[int] = []
                if role_id > 0:
                    candidates.append(role_id)
                else:
                    # 先装网络监听：充值中心页面自己会拉角色列表，
                    # 从真实响应里取 role_id 比猜 DOM/URL 可靠得多。
                    sniffed: list[int] = []

                    def _on_response(resp) -> None:
                        url = resp.url
                        if not any(
                            k in url
                            for k in (
                                "channel-role-binding/query",
                                "role_list",
                                "blizzard/accounts",
                                "my_game_list",
                                "role_record",
                                "act_role_info",
                            )
                        ):
                            return
                        try:
                            payload = resp.json()
                        except Exception:  # noqa: BLE001 - 非 JSON 响应直接跳过
                            return
                        for found in _deep_role_ids(payload):
                            if found not in sniffed:
                                sniffed.append(found)
                        if sniffed:
                            logger.info(f"[OverwatchStats] 从 {url.split('?')[0]} 抓到 role_id 候选: {sniffed}")

                    page.on("response", _on_response)
                    try:
                        page.goto(_PAY_HOME, timeout=45000, wait_until="domcontentloaded")
                        page.wait_for_timeout(4000)
                    except Exception as exc:  # noqa: BLE001 - 跳转失败就退回当前页
                        logger.debug(f"[OverwatchStats] 打开充值中心失败，仍在原页识别: {exc}")
                    for item in sniffed:
                        if item not in candidates:
                            candidates.append(item)
                    try:
                        info = page.evaluate(_RESOLVE_ROLE_ID_JS)
                        raw_list = info.get("candidates") or ([info.get("roleId")] if info.get("roleId") else [])
                        for item in raw_list:
                            try:
                                value = int(str(item))
                            except (TypeError, ValueError):
                                continue
                            if value > 0 and value not in candidates:
                                candidates.append(value)
                        if candidates:
                            logger.info(f"[OverwatchStats] role_id 候选: {candidates}（来源 {info.get('source')}）")
                        else:
                            tried = info.get("tried") or []
                            logger.info(f"[OverwatchStats] 没有 role_id 候选，已尝试: {' / '.join(tried) or '无'}")
                    except Exception as exc:  # noqa: BLE001 - 识别失败不影响手填
                        logger.warning(f"[OverwatchStats] 识别 role_id 异常: {exc}")

                if not candidates:
                    session.status = "failed"
                    session.message = (
                        "扫码成功，但没能拿到 role_id。\n"
                        "可在充值中心 → 守望先锋页面按 F12 → Network 搜 role_id，"
                        "然后发 ow扫码 <role_id> 重试"
                    )
                    return

                # 逐个候选换 token，第一个换出 token 的就是真的。
                # 错误的 ID 会被上游直接拒绝（不会返回 token），因此这里
                # **只采信换出 token 的那个**，任何猜来的 ID 都不会污染配置。
                #
                # 重要：换 token 必须回到 ds.163.com —— window.sig 只在该域存在，
                # 在 pay 页面调用会抛 ReferenceError，被当成「无响应」。
                session.message = "正在换取 token…"
                token = ""
                confirmed_id = 0
                last_raw = ""
                logger.info(f"[OverwatchStats] 开始逐个验证 role_id 候选（共 {len(candidates)} 个）")
                for attempt in range(3):
                    try:
                        page.goto(DS_HOME, timeout=45000, wait_until="domcontentloaded")
                        if page.evaluate("typeof window.sig") == "object":
                            break
                    except Exception as exc:  # noqa: BLE001 - 重试
                        logger.debug(f"[OverwatchStats] 回到 ds.163.com 失败（第 {attempt + 1} 次）: {exc}")
                    page.wait_for_timeout(2000)
                try:
                    probe = page.evaluate("""() => {
                      const ck = n => (document.cookie.split('; ').find(c => c.startsWith(n+'=')) || '')
                          .split('=').slice(1).join('=');
                      return {
                        sig: typeof window.sig,
                        uid: ck('GOD_UUID') ? 'present' : 'EMPTY',
                        xsrf: ck('GL-XSRF-TOKEN') ? 'present' : 'EMPTY',
                        device: localStorage.getItem('ns-client-id') || 'EMPTY',
                        cookies: document.cookie.split('; ').map(c => c.split('=')[0]).join(','),
                      };
                    }""")
                    logger.info(f"[OverwatchStats] 取 token 前的登录态: {probe}")
                except Exception as exc:  # noqa: BLE001 - 仅诊断
                    logger.debug(f"[OverwatchStats] 登录态探测失败: {exc}")

                for candidate in candidates:
                    try:
                        result = page.evaluate(_FETCH_TOKEN_JS, candidate)
                    except Exception as exc:  # noqa: BLE001 - 换下一个候选
                        logger.debug(f"[OverwatchStats] 候选 {candidate} 取 token 异常: {exc}")
                        last_raw = f"EXCEPTION: {exc}"
                        continue
                    last_raw = str(result.get("raw") or "")
                    got_token = str(result.get("token") or "")
                    if not got_token:
                        logger.info(f"[OverwatchStats] 候选 {candidate} 换不出 token: {last_raw[:120]}")
                        continue
                    token = got_token
                    try:
                        confirmed_id = int(result.get("roleId") or candidate)
                    except (TypeError, ValueError):
                        confirmed_id = candidate
                    if confirmed_id != candidate:
                        logger.info(
                            f"[OverwatchStats] 候选 {candidate} 换出 token，"
                            f"但响应 roleId={confirmed_id}，以响应为准"
                        )
                    session.role_id_source = session.role_id_source or "token响应"
                    break

                if not token:
                    # token 拿不到也要把 role_id 留下来（用户可能稍后在 App 侧补 token），
                    # 同时把 session.role_id 设上，让提示能带上具体 ID。
                    best = candidates[0]
                    session.role_id = best
                    try:
                        from .. import config as cfg

                        cfg.save_dashen_account(best, "", note="扫码识别，待补 token")
                        logger.info(f"[OverwatchStats] 已保存 role_id={best}（token 待补）")
                    except Exception as exc:  # noqa: BLE001 - 存不下不影响报错
                        logger.warning(f"[OverwatchStats] 保存 role_id 失败: {exc}")
                    session.status = "failed"
                    if "NOT_LOGGED_IN" in last_raw:
                        session.message = (
                            "扫码确认了，但登录态没建立起来（缺少 GOD_UUID）。\n"
                            "请确认在大神 App 里真的点了「确认登录」，然后重发 ow扫码。"
                        )
                    elif "签名无效" in last_raw or '"code":825' in last_raw:
                        # 已实测：这个接口在网页端签名一律被拒（连大神站点自己的
                        # 签名函数也一样 825），token 需要在 App 侧取。不再让用户
                        # 反复扫码重试，直接给出可执行的下一步。
                        session.message = (
                            f"已识别到 role_id={candidates[0]}，但大神接口"
                            "拒绝网页端签名（code 825）。\n"
                            "token 需要在**大神 App** 里取一次，然后填到插件配置的"
                            "「大神账号」里（token 是年度有效的）。\n"
                            "role_id 已自动识别，只需补 token 即可。"
                        )
                    else:
                        session.message = (
                            f"扫码成功，但 {len(candidates)} 个 role_id 候选都换不出 token。\n"
                            f"上游返回：{last_raw[:120] or '（无响应）'}\n"
                            "可发 ow扫码 <role_id> 手动指定（充值中心 F12 搜 role_id）"
                        )
                    return

                session.ds_token = token
                session.role_id = confirmed_id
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
