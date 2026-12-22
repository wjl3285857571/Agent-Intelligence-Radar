"""仓库外的蒸馏路线配置（模型 / 网关）。

这个仓库要能公开开源：代码里**不带任何本机特征** —— 没有内置默认模型，
也没有默认指向某个本机网关的地址。解析顺序：

    AIR_DISTILL_MODEL 环境变量
      → 配置文件 $AIR_CONFIG（默认 ~/.config/air/config.toml，仓库外）的
        [distill].model
        → 都没有：抛 NEED_CONFIG，错误文案本身就是修复指引

网关同理：``AIR_DISTILL_BASE_URL`` → ``[distill].base_url`` →
``https://api.openai.com/v1``（公开、可预期；任何本机地址都不做默认）。

钥匙不落在这里：只认 ``OPENAI_API_KEY``（环回网关是例外，见 pipeline 里的
非机密哨兵）。配置文件只放在仓库外，仓库里只有 ``examples/config.toml.example``
占位模板。

    [distill]
    model = "gpt-4o-mini"
    base_url = "https://api.openai.com/v1"
"""

import os
from pathlib import Path

from .common import PlatformError

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - 只有 3.10 及更早会走到
    tomllib = None

DISTILL_MODEL_ENV = "AIR_DISTILL_MODEL"
DISTILL_BASE_URL_ENV = "AIR_DISTILL_BASE_URL"
CONFIG_PATH_ENV = "AIR_CONFIG"
DEFAULT_CONFIG_PATH = "~/.config/air/config.toml"
# 公开的 OpenAI 兼容端点：通用、可预期，不含任何本机地址。使用者想换就设
# AIR_DISTILL_BASE_URL（或在配置文件里写 base_url）。
DEFAULT_DISTILL_BASE_URL = "https://api.openai.com/v1"
README_SECTION = "README「凭据与独立运行」一节"
CREDENTIAL_CONFIG_KEYS = {
    "SUPADATA_API_KEY": "supadata_api_key",
    "GROQ_API_KEY": "groq_api_key",
    "ZHIHU_OPEN_SECRET": "zhihu_open_secret",
    "KEENABLE_API_KEY": "keenable_api_key",
    "KEENABLE_API_KEY_2": "keenable_api_key_2",
    "TAVILY_API_KEY": "tavily_api_key",
    "TAVILY_API_KEY_2": "tavily_api_key_2",
}


def need_credential_reason(name):
    """缺取料/转写凭据时的唯一文案：统一指向 ~/.config/air/config.toml。"""
    key_name = CREDENTIAL_CONFIG_KEYS.get(name, name.lower())
    return (
        f"NEED_CREDENTIAL: 缺少 {name}（音视频取料/转写凭据）。"
        f"请写入 {config_path()} 的 [credentials] 段（{key_name} = \"...\"），"
        f"详见 {README_SECTION}。"
    )


def resolve_credential(name):
    """解析取料/转写凭据：进程环境变量 → $AIR_CONFIG 的 [credentials] 段。"""
    raw = (os.environ.get(name) or "").strip()
    if raw:
        return raw
    try:
        data = load_config()
    except NeedConfigError:
        return None
    section = data.get("credentials")
    if not isinstance(section, dict):
        return None
    mapped = CREDENTIAL_CONFIG_KEYS.get(name, name.lower())
    for candidate_key in (mapped, name):
        value = section.get(candidate_key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def resolve_credential_pool(*names):
    """按顺序解析多账号凭据池（环境变量优先，其次 $AIR_CONFIG [credentials]），去重返回。"""
    pool = []
    seen = set()
    for name in names:
        val = resolve_credential(name)
        if val and val not in seen:
            seen.add(val)
            pool.append(val)
    return pool


def need_config_reason():
    """缺配置时的唯一文案：使用者照着做就能跑起来。"""
    return (
        "未配置蒸馏模型。请设置 AIR_DISTILL_MODEL（例如 gpt-4o-mini）\n"
        f"与 AIR_DISTILL_BASE_URL（OpenAI 兼容端点，默认 {DEFAULT_DISTILL_BASE_URL}），\n"
        "并在 OPENAI_API_KEY 里放钥匙；或者写进配置文件 "
        f"{config_path()} 的 [distill] 段。\n"
        f"详见 {README_SECTION}。"
    )


class NeedConfigError(PlatformError):
    """缺配置（不是缺凭据）：错误文案本身就是修复指引。"""

    def __init__(self, reason=None, error_class="NEED_CONFIG"):
        self.error_class = error_class
        super().__init__(reason or need_config_reason())


def config_path():
    """配置文件路径：``$AIR_CONFIG`` 优先，否则 ``~/.config/air/config.toml``。"""
    raw = (os.environ.get(CONFIG_PATH_ENV) or "").strip()
    return Path(raw).expanduser() if raw else Path(DEFAULT_CONFIG_PATH).expanduser()


def load_config(path=None):
    """读配置文件；不存在返回 ``{}``，存在但读不了/不是合法 TOML 就抛错。

    解析失败必须响亮：静默当成「没配」会让使用者以为自己设的值没生效。
    """
    target = Path(path) if path is not None else config_path()
    if not target.is_file():
        return {}
    if tomllib is None:
        raise NeedConfigError(
            f"配置文件 {target} 需要 Python 3.11+ 的 tomllib 才能读。\n"
            "请升级 Python，或直接用环境变量 AIR_DISTILL_MODEL / "
            "AIR_DISTILL_BASE_URL（详见 " + README_SECTION + "）。")
    try:
        with target.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, ValueError) as exc:  # TOMLDecodeError 是 ValueError 的子类
        raise NeedConfigError(
            f"配置文件 {target} 读不了或不是合法 TOML（{exc.__class__.__name__}）。\n"
            "请对照 examples/config.toml.example 修正，或用环境变量覆盖。"
        ) from exc
    return data if isinstance(data, dict) else {}


def _config_value(key):
    """``[distill].<key>`` 的字符串值；缺失返回 ``None``，类型不对抛错。"""
    data = load_config()
    section = data.get("distill")
    if section is None:
        return None
    if not isinstance(section, dict):
        raise NeedConfigError(
            f"配置文件 {config_path()} 里的 [distill] 必须是一个表（table），"
            f"现在是 {type(section).__name__}。")
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise NeedConfigError(
            f"配置文件 {config_path()} 里的 [distill].{key} 必须是字符串，"
            f"现在是 {type(value).__name__}。")
    return value.strip() or None


def resolve_distill_model():
    """蒸馏模型：环境变量 → 配置文件 → NEED_CONFIG（**没有**内置默认值）。"""
    raw = (os.environ.get(DISTILL_MODEL_ENV) or "").strip()
    if raw:
        return raw
    configured = _config_value("model")
    if configured:
        return configured
    raise NeedConfigError()


def resolve_distill_base_url():
    """蒸馏网关：环境变量 → 配置文件 → 公开的 OpenAI 兼容端点。

    刻意不读 ``OPENAI_BASE_URL``：那个变量属于「直接运行 ed」的场景，AIR 自己
    决定网关，避免被外部环境悄悄改道。
    """
    raw = (os.environ.get(DISTILL_BASE_URL_ENV) or "").strip()
    if raw:
        return raw
    configured = _config_value("base_url")
    if configured:
        return configured
    return DEFAULT_DISTILL_BASE_URL
