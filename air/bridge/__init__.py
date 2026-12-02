"""浏览器桥：AIR 自带的适配器 + 共享的 JSON-line 桥骨架。

- :mod:`air.bridge.protocol` —— 通道驱动层用的「跑一次命令、读一行 JSON」骨架
  （``run_bridge`` / ``BridgeResult``，原有 import 路径不变）。
- :mod:`air.bridge.playwright` / :mod:`air.bridge.cdp` —— 两个内置实现，可直接当
  ``AIR_BRIDGE_CMD``：stdin 收 JS、stdout 出单行 ``__AIR_JSON__{...}``、失败非零退出。
- :mod:`air.bridge.cli` —— ``python -m air.bridge run`` 入口。
- :mod:`air.bridge.login` —— ``air login`` 首次引导。
"""

from .protocol import BridgeResult, run_bridge

__all__ = ["BridgeResult", "run_bridge"]
