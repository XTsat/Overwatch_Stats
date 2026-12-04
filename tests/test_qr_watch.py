"""扫码监听的三个出口都必须给用户回话。

用户反馈「扫码完成后没有提示，也没说成功还是失败」——根因是后台 Task
既没有异常兜底、也没有强引用，异常时静默死掉。这些测试固定住三个出口。
"""

from __future__ import annotations

import asyncio

import pytest

from owstats.commands import qr
from owstats.web import qr_login


class _ActiveBot:
    """模拟 gss.active_bot 里的活动连接：记录 target_send 的内容。"""

    def __init__(self, sent: list[str]) -> None:
        self.sent = sent
        self.bot_id = "onebot"

    async def target_send(self, message, target_type, target_id, bot_id, bot_self_id, msg_id="", **kwargs):
        if isinstance(message, dict):
            self.sent.append(str(message.get("data", "")))
        else:
            self.sent.append(str(getattr(message, "data", message)))


class _Bot:
    """Bot 桩：记录发送内容，并模拟框架的 bg_tasks 持有强引用。"""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.bg_tasks: set[asyncio.Task] = set()

    def _add_bg_task(self, task: asyncio.Task) -> None:
        self.bg_tasks.add(task)
        task.add_done_callback(self.bg_tasks.discard)

    async def send(self, msg: str, **kwargs) -> None:
        self.sent.append(str(msg))


class _Ev:
    bot_id = "onebot"
    user_id = "1001"
    group_id = "2002"


def _session(status: str, **kwargs) -> qr_login.QrSession:
    session = qr_login.QrSession(user_id="1001")
    session.status = status
    for key, value in kwargs.items():
        setattr(session, key, value)
    return session


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    """把 gss.active_bot 换成受控的活动连接，_push 才会真的「发」出去。

    注意 gss 是 GsServer 单例（模块里的对象），要改的是实例属性，不是模块属性。
    """
    from gsuid_core.gss import gss

    sent: list[str] = []
    monkeypatch.setattr(gss, "active_bot", {"onebot": _ActiveBot(sent)}, raising=False)
    qr._sessions.clear()
    qr._watchers.clear()
    async def _fake_persist(*args, **kwargs):
        return qr.pool.accounts.LoginSave(created=True, bnet_id="甲#1234")

    monkeypatch.setattr(qr.pool, "persist_login", _fake_persist)
    yield sent
    qr._sessions.clear()
    qr._watchers.clear()


def test_done_sends_success_message(_clean) -> None:
    session = _session("done", role_id=123, ds_token="T", role_id_source="accounts")
    asyncio.run(qr._watch(_Bot(), _Ev(), session))
    assert len(_clean) == 1
    # 成功只回一句「登录成功」，不再抛 role_id / 识别来源 / 写库过程。
    assert _clean[0].strip() == "✅ 登录成功！"


def test_done_unpaired_hints_bind(_clean, monkeypatch) -> None:
    async def _unpaired(*args, **kwargs):
        return qr.pool.accounts.LoginSave(created=True, bnet_id="")

    monkeypatch.setattr(qr.pool, "persist_login", _unpaired)
    session = _session("done", role_id=123, ds_token="T")
    asyncio.run(qr._watch(_Bot(), _Ev(), session))
    assert _clean[0].strip().startswith("✅ 登录成功！")
    assert "ow绑定" in _clean[0]


def test_failed_sends_reason(_clean) -> None:
    session = _session("failed", message="没能自动识别 role_id")
    asyncio.run(qr._watch(_Bot(), _Ev(), session))
    assert len(_clean) == 1
    assert "没能自动识别 role_id" in _clean[0]


def test_expired_sends_message(_clean) -> None:
    session = _session("expired", message="二维码已失效")
    asyncio.run(qr._watch(_Bot(), _Ev(), session))
    assert len(_clean) == 1
    assert "二维码已失效" in _clean[0]


def test_save_failure_still_notifies(_clean, monkeypatch) -> None:
    """写配置抛异常时必须告诉用户，不能静默死掉。"""

    async def _boom(*args, **kwargs):
        raise RuntimeError("数据库只读")

    monkeypatch.setattr(qr.pool, "persist_login", _boom)
    session = _session("done", role_id=123, ds_token="T")
    asyncio.run(qr._watch(_Bot(), _Ev(), session))
    assert len(_clean) == 1
    assert "写入数据库失败" in _clean[0]


def test_unexpected_exception_still_notifies(_clean, monkeypatch) -> None:
    """监听循环里的意外异常也要回一条，而不是让任务静默消失。"""

    class _Broken:
        finished = False

        @property
        def expired(self):
            raise RuntimeError("状态读取炸了")

    monkeypatch.setattr(qr, "POLL_INTERVAL", 0)
    asyncio.run(qr._watch(_Bot(), _Ev(), _Broken()))  # type: ignore[arg-type]
    assert _clean, "意外异常时必须发出提示"
    assert "出错" in _clean[-1]


def test_watch_cleans_up_registry(_clean) -> None:
    """会话结束后要从登记表摘掉，否则长时间运行会越积越多。"""
    bot = _Bot()
    session = _session("done", role_id=123, ds_token="T")
    key = "onebot:1001"
    qr._sessions[key] = session
    qr._watchers[key] = None  # type: ignore[assignment]  # 占位即可，_watch 只 pop
    asyncio.run(qr._watch(bot, _Ev(), session))
    assert key not in qr._sessions
    assert key not in qr._watchers


def test_scanned_state_pushes_intermediate_hint(_clean, monkeypatch) -> None:
    """扫码瞬间就要推一条中间态提示，不能等到最后才有反馈。

    轮询间隔调小，让状态变化能被观察到（生产是 2 秒，最多延迟一轮）。
    """
    monkeypatch.setattr(qr, "POLL_INTERVAL", 0.02)
    bot = _Bot()
    session = _session("waiting")

    async def _drive():
        task = asyncio.create_task(qr._watch(bot, _Ev(), session))
        await asyncio.sleep(0.05)
        session.status = "scanned"          # 模拟有人扫码
        await asyncio.sleep(0.05)
        session.status = "processing"       # 模拟手机确认
        await asyncio.sleep(0.05)
        session.status = "done"
        session.role_id = 123
        session.ds_token = "T"
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(_drive())
    joined = "\n".join(_clean)
    assert "已扫码" in joined, f"应提示已扫码，实际: {_clean}"
    assert "换取 token" in joined
    assert "登录成功" in joined


def test_hints_not_missed_when_states_skip(_clean, monkeypatch) -> None:
    """扫码与确认落在同一轮询窗口时，不能漏掉「已扫码」提示。

    status 会从 waiting 直接跳到 processing，用相等比对会漏；按阶段推进才稳。
    """
    monkeypatch.setattr(qr, "POLL_INTERVAL", 0.02)
    bot = _Bot()
    session = _session("waiting")

    async def _drive():
        task = asyncio.create_task(qr._watch(bot, _Ev(), session))
        await asyncio.sleep(0.05)
        session.status = "processing"   # 跳过 scanned
        await asyncio.sleep(0.05)
        session.status = "done"
        session.role_id = 123
        session.ds_token = "T"
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(_drive())
    joined = "\n".join(_clean)
    assert "已扫码" in joined, f"跳过 scanned 时仍应提示已扫码，实际: {_clean}"
    assert "换取 token" in joined
