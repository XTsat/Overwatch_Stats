"""插件级常量与路径。

数据落盘一律走 GsCore 的数据目录（``get_res_path()``），
**不写插件自身目录**——插件更新/重装会覆盖目录，用户数据会丢。
"""

from __future__ import annotations

from pathlib import Path

from gsuid_core.data_store import get_res_path

# 插件目录名即 GsCore 里的插件名（plugins/<目录名>），下面多处依赖它保持稳定。
PLUGIN_NAME: str = Path(__file__).resolve().parent.parent.name

# 数据根目录：data/OverwatchStats/
DATA_DIR: Path = get_res_path() / "OverwatchStats"

# 后端（Overstats）安装目录：data/OverwatchStats/overstats_backend/
# 必须与 deploy/manager.py 里实际落盘的目录名一致，否则「有没有装过」的判断会错位。
BACKEND_DIR: Path = DATA_DIR / "overstats_backend"

# 临时图片目录：data/OverwatchStats/temp/
TEMP_DIR: Path = DATA_DIR / "temp"

CONFIG_PATH: Path = DATA_DIR / "config.json"

# 部署状态文件（供「状态」命令与网页读取）
STATE_PATH: Path = DATA_DIR / "backend_state.json"

for _path in (DATA_DIR, TEMP_DIR):
    _path.mkdir(parents=True, exist_ok=True)

# 后端默认监听地址与端口（插件托管模式）
DEFAULT_BACKEND_HOST = "127.0.0.1"
DEFAULT_BACKEND_PORT = 18081

# 上游后端仓库
DEFAULT_BACKEND_REPO = "https://github.com/AddOneSecondL/Overstats.git"

# 默认固定的上游版本（commit）。
#
# 部署会克隆第三方仓库 + pip install + 起进程，等于在本机执行远端代码；
# 不固定版本时，上游默认分支被改动（或仓库被接管）就会直接把新代码装进来。
# 所以默认锁在发布这个插件版本时核对过的 commit 上：
#   main @ 2026-12-07（overstats-qr / guess-packs-2026.10.19 之后）
# 想升级就改配置项「后端代码版本」；`ow后端 更新` 发现上游有新提交时会提示新 commit。
DEFAULT_BACKEND_REPO_REF = "311259f56bf5a0d0e81a29ca109daa6422249fbb"

# 请求后端时的默认超时（秒）：出图接口普遍偏慢
DEFAULT_TIMEOUT = 600

# 后端返回的错误码 → 给用户的友好文案
FRIENDLY_UPSTREAM_ERRORS: dict[str, str] = {
    "bnet_not_found": "❌ 查询不到该战网账号，请检查 ID 是否正确（严格区分大小写，形如 昵称#12345）",
    "customer_token_error": "❌ 大神账号凭据失效，请重新发「ow扫码」登录一次",
    "dashen_account_missing": "❌ 还没有可用的大神账号：请发「ow扫码」登录（一人一条）",
    "summary_empty": "ℹ️ 这段时间没有对局记录",
    "dashen_not_bound": "❌ 该大神账号还没有绑定战网账号，请先在大神侧完成绑定",
    "backend_not_ready": "❌ 后端尚未就绪：首次自动安装/启动需要几分钟，稍后再试",
    "network_error": "❌ 连不上后端：请确认后端地址正确、服务已启动",
    "invalid_image": "❌ 后端返回的图片数据无效，请稍后重试",
}

# 模式文案（错误文案里的 {mode} 占位）
MODE_LABELS: dict[str, str] = {"quick": "快速", "competitive": "竞技"}

# 按需自动安装（懒部署）的提示文案。见 owstats/autodeploy.py：只在「后端地址」
# 留空（自托管）且探测不到后端时才会用到，填了地址的用户看的是 network_error。
MSG_AUTO_INSTALL = (
    "⏳ 没检测到后端，已开始自动安装（克隆代码 + 建虚拟环境 + 装依赖，首次约 2–3 分钟）。\n"
    "装好后重新发送本条指令即可，进度看「ow后端 状态」"
)
MSG_AUTO_INSTALL_DISABLED = (
    "❌ 后端还没装好，且不会由普通查询自动下载安装（避免在宿主机执行第三方代码）。\n"
    "请让管理员发「ow后端 部署」安装一次，或在配置里填写「后端地址」改用现成后端"
)
MSG_AUTO_INSTALLING = (
    "⏳ 后端正在自动安装中（约 2–3 分钟），装好后重新发送本条指令即可，进度看「ow后端 状态」"
)
MSG_AUTO_FAILED = (
    "❌ 上次自动安装后端失败：{reason}\n"
    "可发「ow后端 部署」重试，或在配置里填写「后端地址」改用现成后端"
)
MSG_AUTO_FAILED_UNKNOWN = "❌ 上次自动安装后端失败；可发「ow后端 部署」重试，或填写「后端地址」改用现成后端"
