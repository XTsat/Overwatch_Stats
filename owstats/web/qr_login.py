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

import asyncio
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gsuid_core.logger import logger

from .guard import RateLimiter, prune_sessions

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
    bot_id: str = ""
    qr_image: bytes = b""
    status: str = "waiting"          # waiting / scanned / done / failed / expired
    message: str = "请用大神 App 扫码"
    role_id: int = 0
    ds_token: str = ""
    role_id_source: str = ""          # api / localStorage / token / 手动
    saved: bool = False               # 是否已落库（轮询接口会被反复调用，防止重复写）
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


# 浏览器配置目录：**一次登录一个，用完即删**。
#
# 历史做法是所有用户共用 data/OverwatchStats/browser_profile：
# 1. 前一个用户登录成功后，GOD_UUID / GL-XSRF-TOKEN 与 localStorage 全留在
#    这个目录里；下一个用户发起登录时浏览器直接带着**别人的登录态**起来，
#    _wait_logged_in() 看到 GOD_UUID 就判定「已登录」，于是把上一个人的
#    role_id 与 ds_token 写进新用户名下——跨用户凭据串号；
# 2. Chromium 对 user_data_dir 加独占锁，两个人同时登录第二个直接锁冲突崩溃。
#
# 现在每次会话 mkdtemp 一个独立目录，登录结束（成功/失败/超时/取消）立刻
# 递归删除：凭据不落盘、不跨用户、不并发抢锁。代价是每次都是「新设备」，
# 网易侧弹验证码的概率略高，但安全性优先。
_PROFILE_ROOT: "Path | None" = None

# 同时最多开几个 Chromium：每个约 200-400MB，不限并发能被反复点击打爆内存。
BROWSER_SLOTS = 2
_SLOTS = threading.BoundedSemaphore(BROWSER_SLOTS)



class BrowserBusy(LoginUnavailable):
    """并发登录已满（Chromium 名额用尽），属于「暂时不可用」而不是崩溃。"""


def _profile_root() -> Path:
    """临时配置目录的父目录（懒加载，避免 import 时就建目录）。"""
    global _PROFILE_ROOT
    if _PROFILE_ROOT is None:
        from ..const import DATA_DIR

        # 老版本留下的共享目录里有历史用户 cookie，首次运行时一并删掉
        legacy = Path(DATA_DIR) / "browser_profile"
        if legacy.is_dir():
            shutil.rmtree(legacy, ignore_errors=True)
            logger.info("[OverwatchStats] 已清理历史共享浏览器配置目录（含旧登录态）")
        path = Path(DATA_DIR) / "browser_profiles"
        path.mkdir(parents=True, exist_ok=True)
        _PROFILE_ROOT = path
    return _PROFILE_ROOT


def new_profile_dir() -> Path:
    """给一次登录会话分配全新的浏览器配置目录（调用方负责用完删除）。"""
    return Path(tempfile.mkdtemp(prefix="login-", dir=str(_profile_root())))


def release_profile_dir(path: "Path | None") -> None:
    """删除会话的浏览器配置目录；删不掉只记日志（幂等清理路径）。"""
    if path is None:
        return
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001 - 清理失败不该影响登录结果
        logger.debug(f"[OverwatchStats] 清理浏览器配置目录失败: {exc}")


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


def resolve_and_fetch_token(page: Any, role_id: int = 0) -> dict[str, Any]:
    """在已登录的页面上识别 role_id 并换 token。

    扫码和密码登录共用这一段：先收候选（充值中心接口 + 网络监听 + 页面链接），
    再逐个拿候选去换 token，**只有换出 token 的那个才算数**——
    错误 ID 会被上游直接拒绝，所以猜来的值不会污染配置。

    返回 ``{"token": str, "role_id": int, "source": str, "error": str}``。
    """
    candidates: list[int] = []
    if role_id > 0:
        candidates.append(role_id)
    else:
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
                logger.info(f"[OverwatchStats] 从 {url.split('?')[0]} 抓到 role_id 候选 {len(sniffed)} 个")

        page.on("response", _on_response)
        try:
            page.goto(_PAY_BIND_PAGE, timeout=45000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
        except Exception as exc:  # noqa: BLE001 - 绑定页失败退回充值中心
            logger.debug(f"[OverwatchStats] 打开绑定页失败，退回充值中心: {exc}")
            try:
                page.goto(_PAY_HOME, timeout=45000, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
            except Exception as exc2:  # noqa: BLE001 - 都失败就在当前页识别
                logger.debug(f"[OverwatchStats] 充值中心也打不开，仍在原页识别: {exc2}")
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
                logger.info(f"[OverwatchStats] role_id 候选 {len(candidates)} 个（来源 {info.get('source')}）")
            else:
                tried = info.get("tried") or []
                logger.info(f"[OverwatchStats] 没有 role_id 候选，已尝试: {' / '.join(tried) or '无'}")
        except Exception as exc:  # noqa: BLE001 - 识别失败不影响手填
            logger.warning(f"[OverwatchStats] 识别 role_id 异常: {exc}")

    if not candidates:
        return {"token": "", "role_id": 0, "source": "", "error": "没能拿到 role_id"}

    # 换 token 必须回到 ds.163.com —— window.sig 只在该域存在
    for _attempt in range(3):
        try:
            page.goto(DS_HOME, timeout=45000, wait_until="domcontentloaded")
            if page.evaluate("typeof window.sig") == "object":
                break
        except Exception as exc:  # noqa: BLE001 - 重试
            logger.debug(f"[OverwatchStats] 回到 ds.163.com 失败: {exc}")
        page.wait_for_timeout(2000)

    token = ""
    confirmed_id = 0
    last_raw = ""
    logger.info(f"[OverwatchStats] 开始逐个验证 role_id 候选（共 {len(candidates)} 个）")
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
            logger.info(f"[OverwatchStats] 候选 {candidate} 换不出 token（响应 {len(last_raw)} 字符）")
            continue
        token = got_token
        try:
            confirmed_id = int(result.get("roleId") or candidate)
        except (TypeError, ValueError):
            confirmed_id = candidate
        if confirmed_id != candidate:
            logger.info(
                f"[OverwatchStats] 候选 {candidate} 换出 token，但响应 roleId={confirmed_id}，以响应为准"
            )
        break

    if token:
        return {"token": token, "role_id": confirmed_id, "source": "token响应", "error": ""}
    return {"token": "", "role_id": candidates[0], "source": "", "error": last_raw or "（无响应）"}


def start(user_id: str, role_id: int = 0, timeout: float = QR_TTL, bot_id: str = "") -> QrSession:
    """起一个扫码会话：同步打开浏览器并抓到二维码，返回带图片的会话。

    浏览器会留在后台线程里继续轮询，直到扫码完成、超时或被取消。
    ``role_id`` 可留 0：登录成功后会自动识别，识别不到才置为失败并提示手填。
    """
    session = QrSession(user_id=user_id, bot_id=str(bot_id), role_id=role_id)
    ready = threading.Event()
    error: list[BaseException] = []

    def worker() -> None:
        profile = new_profile_dir()
        try:
            if not _SLOTS.acquire(timeout=30):
                busy = BrowserBusy(f"同时进行的登录已有 {BROWSER_SLOTS} 个，请稍后重试")
                error.append(busy)
                # 会话状态也要写：调用方可能早已返回（start 只等一小段），
                # 光往 error 里塞异常，页面轮询会一直看到「等待中」。
                session.status = "failed"
                session.message = str(busy)
                return
            try:
                _run_session(session, profile, role_id, timeout, error, ready)
            except BaseException as exc:  # noqa: BLE001 - 线程顶层必须兜住
                # _run_session 开头的 _require_playwright() 在它自己的 try 之外，
                # 缺依赖时会直接抛到这里；不兜住的话线程静默死掉，
                # 调用方只会看到「二维码生成超时」这种误导性提示。
                if not error:
                    error.append(exc if isinstance(exc, LoginUnavailable) else LoginUnavailable(str(exc)))
                session.status = "failed"
                session.message = str(exc)
            finally:
                _SLOTS.release()
        finally:
            # 无论成功、失败、超时还是取消，都要醒着等待方 + 删掉本次的浏览器配置目录
            ready.set()
            release_profile_dir(profile)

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


def _run_session(
    session: QrSession,
    profile: Path,
    role_id: int,
    timeout: float,
    error: list[BaseException],
    ready: threading.Event,
) -> None:
    """后台线程里的完整流程：开浏览器 → 抓二维码 → 轮询扫码 → 换 token。"""
    sync_playwright = _require_playwright()
    with sync_playwright() as pw:
        # 用持久化上下文启动（launch_persistent_context 自带 context，不用再 new_context）。
        # 目录是本次会话专属的空目录：会话结束由 worker 的 finally 删掉，不留任何登录态。
        context = pw.chromium.launch_persistent_context(
            str(profile),
            headless=True,
            viewport={"width": 1280, "height": 900},
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                # 关掉自动化标志，配合 _STEALTH_JS 一起降低被识别概率
                "--disable-blink-features=AutomationControlled",
            ],
        )
        try:
            context.add_init_script(_STEALTH_JS)
            page = context.pages[0] if context.pages else context.new_page()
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
            # 二维码到手就把等待方放行：调用方要立刻把图发给用户，
            # 不能等整个扫码流程（最长 3 分钟）结束才返回。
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

            # ── 识别 role_id 并换 token（与密码登录共用同一段逻辑）──
            session.message = "正在换取 token…"
            result = resolve_and_fetch_token(page, role_id)
            token = str(result.get("token") or "")
            confirmed_id = int(result.get("role_id") or 0)
            last_raw = str(result.get("error") or "")

            if not token:
                best = confirmed_id or 0
                session.role_id = best
                # role_id 的落库放在 async 侧（写数据库要走事件循环，线程里不能直接写）
                session.status = "failed"
                if "NOT_LOGGED_IN" in last_raw:
                    session.message = (
                        "扫码确认了，但登录态没建立起来（缺少 GOD_UUID）。\n"
                        "请确认在大神 App 里真的点了「确认登录」，然后重发 ow扫码。"
                    )
                elif "签名无效" in last_raw or '"code":825' in last_raw:
                    session.message = (
                        f"已识别到 role_id={best or '（未知）'}，但大神接口拒绝网页端签名（code 825）。\n"
                        "token 需要在**大神 App** 里取一次，再发「ow登录」按页面提示补进来。"
                    )
                else:
                    session.message = (
                        f"扫码成功，但换 token 失败。\n上游返回：{last_raw[:120] or '（无响应）'}\n"
                        "可重发 ow扫码 再试一次；持续失败请查看 GsCore 日志"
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
            try:
                context.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                pass


# ── HTTP 路由（网页内扫码）────────────────────────────────────────
# 让用户直接在插件页面里看到二维码，不用回群里发指令。

from fastapi import Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from gsuid_core.web_app import app  # noqa: E402

_web_sessions: dict[str, QrSession] = {}

# 同一链接每分钟最多起 3 次扫码：每次都会拉起一个 Chromium，不限速就能被打爆内存。
_QR_LIMITER = RateLimiter(limit=3, window=60.0, max_failures=0)

# 会话表上限：每个会话攥着一个浏览器线程 + 二维码图片字节。
MAX_SESSIONS = 32


def _prune() -> None:
    prune_sessions(_web_sessions, ttl=QR_TTL * 2, maxsize=MAX_SESSIONS, keep_finished=True)


def start_allowed(key: str) -> tuple[bool, str]:
    """扫码入口频控（与「ow登录」发链接共用同一份计数）。"""
    return _QR_LIMITER.allow(key)


def _invalidate_link(auth: str) -> None:
    """凭据一旦完整落库，一次性登录链接立即作废。"""
    from .login import _sessions as _login_sessions

    link = _login_sessions.get(auth)
    if link is not None:
        link.done = True


@app.post("/api/overwatchstats/qr/start")
async def ow_qr_web_start(request: Request) -> JSONResponse:
    """在网页里起一次扫码登录，返回二维码 base64。"""
    import base64 as _b64

    from .login import _session_or_none

    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - 空请求体也允许
        payload = {}
    auth = str(payload.get("auth") or "")
    login_session = _session_or_none(auth)
    if login_session is None:
        return JSONResponse({"ok": False, "message": "链接已失效，请重新发送 ow登录"}, status_code=410)

    allowed, why = _QR_LIMITER.allow(auth or login_session.user_id)
    if not allowed:
        return JSONResponse({"ok": False, "message": why}, status_code=429)
    _prune()
    old = _web_sessions.get(auth)
    if old is not None and not old.finished:
        old.cancel()
    try:
        # 会话必须带上真实 user_id / bot_id：凭据要落到「谁的」名下，不能用链接 token 顶替
        session = await asyncio.to_thread(
            lambda: start(login_session.user_id, 0, bot_id=login_session.bot_id)
        )
    except BrowserBusy as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
    except LoginUnavailable as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=503)
    except Exception as exc:  # noqa: BLE001 - 浏览器异常要给出可读原因
        logger.warning(f"[OverwatchStats] 网页扫码启动失败: {exc}")
        return JSONResponse({"ok": False, "message": f"扫码启动失败：{exc}"}, status_code=500)
    _web_sessions[auth] = session
    return JSONResponse(
        {
            "ok": True,
            "status": session.status,
            "qr": "data:image/png;base64," + _b64.b64encode(session.qr_image).decode(),
        }
    )


@app.get("/api/overwatchstats/qr/status")
async def ow_qr_web_status(auth: str = "") -> JSONResponse:
    """查询网页扫码进度；成功后写进**发起人自己**的凭据。"""
    from .. import pool

    _prune()
    session = _web_sessions.get(auth)
    if session is None:
        return JSONResponse({"ok": False, "message": "没有进行中的扫码"}, status_code=404)
    body = {"ok": True, **session.snapshot()}
    if session.role_id > 0 and not session.saved:
        has_token = bool(session.ds_token)
        note = "扫码登录" if has_token else "扫码识别 role_id，待补 token"
        try:
            outcome = await pool.persist_login(
                session.user_id, session.bot_id, session.role_id, session.ds_token, note=note
            )
            session.saved = True
            # 已落库就把内存里的凭据与二维码字节清掉：页面后续轮询只需要状态文案
            session.ds_token = ""
            session.qr_image = b""
            body["saved"] = True
            body["added"] = outcome.created
            body["bnet_id"] = outcome.bnet_id
            if has_token:
                _invalidate_link(auth)
        except Exception as exc:  # noqa: BLE001 - 写库失败要告诉页面
            logger.error(f"[OverwatchStats] 网页扫码结果写入数据库失败: {exc}")
            body["saved"] = False
            body["message"] = "拿到 role_id 了，但写入数据库失败，请查看 GsCore 日志"
    return JSONResponse(body)
