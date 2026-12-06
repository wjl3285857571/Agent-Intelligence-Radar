"""浏览器通道的并发闸门：同平台 ≤2、全局 ≤4。

照搬 agent-reach 的策略，防的是「并行搜五个平台 → 每个平台连开三页 → 一起撞风控」。
只限**并发**，不限频率：频率由各通道自己的 ``min_interval_ms`` / ``max_per_minute``
（:class:`air.common.RateLimiter`）管，两者互补，别互相替代。

用法是包住一次桥调用：

    with slot("x"):
        run_bridge(...)

闸门是进程级的（同一进程内所有通道共享），不跨进程 —— 跨进程的并发控制交给
各通道已有的限速与 ``AIR_BROWSER_*_LIMIT`` 环境变量。
"""

import os
import threading
from contextlib import contextmanager
from urllib.parse import urlsplit

DEFAULT_PLATFORM_LIMIT = 2
DEFAULT_GLOBAL_LIMIT = 4
PLATFORM_LIMIT_ENV = "AIR_BROWSER_PLATFORM_LIMIT"
GLOBAL_LIMIT_ENV = "AIR_BROWSER_GLOBAL_LIMIT"

_HOSTS = (
    (("x.com", "twitter.com"), "x"),
    (("xiaohongshu.com",), "xiaohongshu"),
    (("douyin.com",), "douyin"),
    (("weibo.com", "weibo.cn"), "weibo"),
    (("zhihu.com",), "zhihu"),
    (("xueqiu.com",), "xueqiu"),
    (("reddit.com",), "reddit"),
    (("kuaishou.com",), "kuaishou"),
    (("tieba.baidu.com",), "tieba"),
)

_lock = threading.Lock()
_platform_slots = {}
_global_slot = None
_configured = None


def _limit(name, default):
    raw = (os.environ.get(name) or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def limits():
    """(同平台上限, 全局上限)。"""
    return _limit(PLATFORM_LIMIT_ENV, DEFAULT_PLATFORM_LIMIT), _limit(
        GLOBAL_LIMIT_ENV, DEFAULT_GLOBAL_LIMIT)


def _semaphores():
    """按当前配置取（必要时重建）信号量。配置变了就换新的，旧的自然回收。"""
    global _global_slot, _configured
    platform_limit, global_limit = limits()
    with _lock:
        if _global_slot is None or _configured != (platform_limit, global_limit):
            _global_slot = threading.BoundedSemaphore(global_limit)
            _configured = (platform_limit, global_limit)
            _platform_slots.clear()
        return _global_slot, platform_limit


@contextmanager
def slot(platform):
    """占一个并发位：先拿全局位，再拿平台位；退出时按相反顺序归还。"""
    key = (platform or "web").strip().lower()
    global_slot, platform_limit = _semaphores()
    with _lock:
        per_platform = _platform_slots.get(key)
        if per_platform is None:
            per_platform = _platform_slots[key] = threading.BoundedSemaphore(platform_limit)
    global_slot.acquire()
    try:
        per_platform.acquire()
        try:
            yield
        finally:
            per_platform.release()
    finally:
        global_slot.release()


def platform_of_url(url):
    """URL → 平台名（未知主机的算 ``web``）。用于给并发闸门挑桶。"""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return "web"
    if host.startswith("www."):
        host = host[4:]
    for hosts, platform in _HOSTS:
        for suffix in hosts:
            if host == suffix or host.endswith("." + suffix):
                return platform
    return "web"
