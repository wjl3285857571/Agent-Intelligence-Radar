"""项目级配置：定位项目根目录、读取 .env。

查找顺序（先命中先用）：
    1. 环境变量 `ED_ENV_FILE` 指定的文件（显式覆盖）
    2. 项目根目录的 .env（即 everything_distill/ 的上一级）
    3. 当前工作目录的 .env（从别处运行时也能用）
    4. 进程环境变量
"""

import os
from typing import Dict, List

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

_CREDENTIAL_TOML_KEYS = {
    "SUPADATA_API_KEY": "supadata_api_key",
    "GROQ_API_KEY": "groq_api_key",
}


def air_config_path() -> str:
    """统一凭据入口：$AIR_CONFIG，默认 ~/.config/air/config.toml。"""
    raw = os.environ.get("AIR_CONFIG", "").strip()
    return os.path.expanduser(raw or "~/.config/air/config.toml")


def _load_air_credentials() -> Dict[str, str]:
    """从统一配置文件的 [credentials] 段读取凭据（不依赖 air 包）。"""
    path = air_config_path()
    if tomllib is None or not os.path.isfile(path):
        return {}
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError):
        return {}
    section = data.get("credentials") if isinstance(data, dict) else None
    if not isinstance(section, dict):
        return {}
    out: Dict[str, str] = {}
    for env_name, toml_key in _CREDENTIAL_TOML_KEYS.items():
        val = section.get(toml_key) or section.get(env_name)
        if isinstance(val, str) and val.strip():
            out[env_name] = val.strip()
    # 支持额外键（如 groq_api_key2）
    for k, v in section.items():
        if isinstance(v, str) and v.strip():
            out.setdefault(k.upper(), v.strip())
    return out


def project_root() -> str:
    """项目根目录：everything_distill/config.py -> everything_distill/ -> 根。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# 短内容不做个人关联：几百字的网页/短帖，硬扯「跟你有关」只会显得牵强。
SHORT_DOC_CHARS = 3000


def env_file_candidates() -> List[str]:
    """按优先级返回可能存在的 .env 路径（去重保序）。"""
    paths: List[str] = []
    explicit = os.environ.get("ED_ENV_FILE", "").strip()
    if explicit:
        paths.append(os.path.expanduser(explicit))
    paths.append(os.path.join(project_root(), ".env"))
    paths.append(os.path.join(os.getcwd(), ".env"))

    out: List[str] = []
    seen = set()
    for p in paths:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _parse_env_file(path: str):
    """.env 里的 KEY=VALUE 逐行产出；忽略注释和空行。"""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                yield k.strip(), v.strip().strip('"').strip("'")
    except OSError:
        return


def get_env(name: str, default: str = "") -> str:
    """按查找顺序取一个配置值：.env → 进程环境变量 → ~/.config/air/config.toml [credentials]。"""
    for path in env_file_candidates():
        if not os.path.isfile(path):
            continue
        for k, v in _parse_env_file(path):
            if k == name and v:
                return v
    env_val = os.environ.get(name, "").strip()
    if env_val:
        return env_val
    creds = _load_air_credentials()
    if name in creds:
        return creds[name]
    return default


def get_all_env(prefix: str) -> List[str]:
    """取所有以 prefix 开头的值（用于 GROQ_API_KEY / GROQ_API_KEY2..9）。

    顺序：.env → 进程环境变量 → ~/.config/air/config.toml [credentials]；去重保序。
    """
    values: List[str] = []
    for path in env_file_candidates():
        if not os.path.isfile(path):
            continue
        for k, v in _parse_env_file(path):
            if k.startswith(prefix) and v and v not in values:
                values.append(v)
    for k, v in os.environ.items():
        if k.startswith(prefix) and v and v not in values:
            values.append(v)
    for k, v in _load_air_credentials().items():
        if k.startswith(prefix) and v and v not in values:
            values.append(v)
    return values
