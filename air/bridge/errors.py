"""桥层的结构化错误：错误类 + 机器可读 reason + 人话 detail，三者分开。"""

from ..common import PlatformError


class BridgeError(PlatformError):
    """一次桥运行失败。

    ``error_class`` 是 AIR 的 8 个稳定类之一（NEED_CONFIG / UPSTREAM_BROKEN / …）；
    ``reason`` 是给机器看的短码；``detail`` 是给人看的修复指引，**不含**任何密钥。
    """

    def __init__(self, error_class, reason, detail=""):
        self.error_class = str(error_class)
        self.reason = reason
        self.detail = detail
        super().__init__(detail or reason)
