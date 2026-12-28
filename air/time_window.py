"""One UTC clock per discovery round, with a deterministic, model-free report."""
import html
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from .common import normalize_datetime
from .redact import redact_text


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def make_window(days, query, url):
    if days is None:
        return None
    if type(days) is not int or days <= 0:
        raise ValueError("days must be a positive integer")
    if url or not str(query or "").strip():
        raise ValueError("days requires a query, not a direct URL")
    end = utc_now()
    try:
        start = end - timedelta(days=days)
    except OverflowError as exc:
        raise ValueError("days exceeds supported date range") from exc
    return {"days": days, "start_utc": start.isoformat().replace("+00:00", "Z"),
            "end_utc": end.isoformat().replace("+00:00", "Z"),
            "counts": dict.fromkeys(("published", "indexed", "older", "future", "undated"), 0),
            "undated": []}


def filter_window(candidates, window):
    """Filter *before* cross-platform deduplication. Discovery time is never evidence."""
    start, end = (datetime.fromisoformat(window[key]) for key in ("start_utc", "end_utc"))
    rows = []
    counts = dict.fromkeys(window["counts"], 0)
    for candidate in candidates:
        value = candidate.published_at
        basis = "published"
        if not value and candidate.source_channel == "gdelt_doc":
            value = (candidate.metrics or {}).get("seen_at")
            basis = "indexed"
        try:
            stamp = normalize_datetime(value, "auto")
            date = datetime.fromisoformat(stamp) if stamp else None
        except (OverflowError, ValueError):
            date = None
        if date is None:
            counts["undated"] += 1
            window["undated"].append({"platform": candidate.platform, "title": candidate.title,
                                      "url": candidate.url, "source_channel": candidate.source_channel})
        elif date < start:
            counts["older"] += 1
        elif date > end:
            counts["future"] += 1
        else:
            counts[basis] += 1
            if basis == "published":
                candidate.published_at = stamp
            else:
                candidate.metrics["seen_at"] = stamp
            rows.append(candidate)
    for key, count in counts.items():
        window["counts"][key] += count
    return rows, counts


def _text(value):
    value = html.escape(" ".join(redact_text(str(value)).split()), quote=False)
    return re.sub(r"([\\\[\]()*|`])", r"\\\1", value)


def _link(row):
    title, url = _text(row["title"]), row["url"]
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("https", "http") or not parts.hostname
                or parts.username is not None or redact_text(url) != url):
            return title
    except ValueError:
        return title
    return f"[{title}]({quote(url, safe=':/?&=%#,+@;')})"


def _stamp(row):
    return row.get("published_at") or row.get("seen_at")


def render_report(report):
    window = report["time_window"]
    counts = window["counts"]
    rows = report["selected_candidates"]
    fetched = {item["url"]: item for item in report["fetches"]}
    excerpts = {item["url"] for item in report.get("auto_pick", {}).get("excerpt_fallbacks", [])}
    dates = Counter(_stamp(row)[:10] for row in rows)
    lines = [
        f"# {_text(report['query'])} · 近 {window['days']} 天检索报告", "",
        f"UTC {window['start_utc']} 至 {window['end_utc']}，含两端。", "",
        f"窗内去重后 {len(rows)} 条，覆盖 {len(dates)} 个日期，已抓取 {len(fetched)} 条。"
        f"各源返回的候选中，窗口前 {counts['older']} 条，未来 {counts['future']} 条，"
        f"日期待核 {counts['undated']} 条。",
        "", "## 来源与覆盖", "",
        "| 来源 | 返回 | 窗内 | 保留 | 通道或状态 |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for name, info in report["platforms"].items():
        stats = info.get("time_filter", {})
        count = stats.get("published", 0) + stats.get("indexed", 0)
        channel = info.get("discovered_channel") or info.get("skipped")
        failed = info.get("diagnostics", {}).get("fallback", [])
        if failed:
            channel += "（回退前 " + ", ".join(f"{f['channel']} {f['error_class']}" for f in failed) + "）"
        lines.append(f"| {_text(name)} | {info.get('discovered', 0)} | {count} | "
                     f"{info.get('kept', 0)} | {_text(channel)} |")
    for err in report["errors"]:
        lines.append(f"| {_text(err['platform'])} | — | — | — | {_text(err['error_class'])} |")
    lines.extend(["", "时间按各源提供的发布时间或更新时间筛选。GDELT 收录时间只代表索引记录。"
                  "结果限本轮各源返回的候选，未抓取的链接只作线索。", "", "## 窗内时间线", ""])
    if not rows:
        if report["errors"]:
            lines.append("有来源检索失败。本次未取得窗内候选，不能据此判定没有报道。")
        else:
            lines.append("窗内无可用候选。")
    previous = None
    for row in sorted(rows, key=lambda r: datetime.fromisoformat(_stamp(r)), reverse=True):
        stamp = _stamp(row)
        if stamp[:10] != previous:
            if previous:
                lines.append("")
            previous = stamp[:10]
            lines.extend([f"### {previous} · {dates[previous]} 条", ""])
        fetched_row = fetched.get(row["url"])
        if fetched_row:
            status = "已取全文" if fetched_row["complete"] else "已取部分正文"
            if row["platform"] == "hackernews":
                status = "已取帖子，未另抓外链正文"
        elif row.get("excerpt_only") or row["url"] in excerpts:
            status = "仅标题或摘要"
        else:
            status = "未抓正文"
        basis = "GDELT 收录" if not row.get("published_at") else _text(row["platform"])
        if row.get("score") is not None:
            status += f" · 候选分 {row['score']:.1f}"
        lines.append(f"- {stamp[11:16]} · {basis} · {_link(row)} · {status}")
    if window["undated"]:
        lines.extend(["", "## 日期待核（未计入、未自动抓取）", ""])
        lines.extend(f"- {_text(row['platform'])} · {_link(row)}" for row in window["undated"])
    lines.extend(["", "[查看检索记录](manifest.json)", ""])
    return "\n".join(lines)


def write_window_report(run_dir, report, discovered):
    if "time_window" in discovered:
        report["time_window"] = discovered["time_window"]
        path = Path(run_dir) / "report.md"
        path.write_text(render_report(report), encoding="utf-8")
        report["report_path"] = str(path)
