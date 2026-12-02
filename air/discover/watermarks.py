"""Persistent watch cursors, stored outside the repository."""

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


class WatermarkCorrupted(ValueError):
    """水位文件不是合法 JSON。

    报错停下，**不动原件**：水位只是「看到哪儿了」的游标，用户手改或挪走
    就能恢复；静默重置会让下一轮把历史条目全部当成新条目重发。
    ``error_class`` 走 INPUT_ERROR —— 这是本地状态输入坏了，不是通道的锅，
    因此也不该把通道打进熔断。
    """

    error_class = "INPUT_ERROR"

    def __init__(self, path, detail):
        self.path = Path(path)
        self.detail = detail
        super().__init__(
            f"watermark file is not valid JSON: {self.path} ({detail}); "
            "the file was left untouched — repair the JSON by hand, or move it "
            "aside so the next run recreates an empty one"
        )


class WatermarkStore:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("AIR_WATERMARKS_PATH", "~/.cache/air/watermarks.json")).expanduser()

    def read(self):
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise WatermarkCorrupted(self.path, f"line {exc.lineno} column {exc.colno}: {exc.msg}") from exc
        return data if isinstance(data, dict) else {}

    def filter_new(self, source_id, candidates):
        state = self.read().get(source_id, {})
        last_id = state.get("last_seen_id")
        last_at = state.get("last_seen_at")
        if not last_id and not last_at:
            return list(candidates)
        fresh = []
        for candidate in candidates:
            if candidate.canonical_url == last_id or candidate.url == last_id:
                break
            if last_at and candidate.published_at and candidate.published_at <= last_at:
                continue
            fresh.append(candidate)
        return fresh

    def update(self, source_id, candidate):
        # 损坏时 read() 会抛错，这里因此不会写回任何东西 —— 原件保持不变。
        data = self.read()
        data[source_id] = {
            "last_seen_id": candidate.canonical_url or candidate.url,
            "last_seen_at": candidate.published_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # mkstemp + os.replace：并发跑两次也不会互相截断，读者永远看到
        # 完整的旧文件或完整的新文件。
        fd, name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
