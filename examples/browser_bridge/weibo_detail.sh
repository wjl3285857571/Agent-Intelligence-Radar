#!/bin/bash
# AIR Weibo status (detail) bridge: the *guest* m.weibo.cn detail
# page in Ego Lite (channel `weibo_detail`, first channel of `fetch_weibo`).
# Contract (same as weibo_guest.sh / zhihu_guest.sh):
#
#   argv[1]  status URL (https://m.weibo.cn/status/<id> or /detail/<id>) — the
#            ONLY real navigation.
#   stdout   one JSON line:
#     {"kind":"status","id":..,"url":..,"title":..,"author":..,"text":..,
#      "text_source":"detail_response"|"dom","published_at":..,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Why a detail channel exists: the search list JSON truncates long posts
# (`isLongText` + "…全文"). The detail page itself asks m.weibo.cn for
# /statuses/show?id=<id> and, for long posts, /statuses/extend?id=<id>; the
# latter carries `data.longTextContent`. CDP `Network.enable` is turned on
# before navigation and both responses are read back with `getResponseBody`
# (read-only: nothing is modified or re-issued). The longest text wins, while
# author / id / created_at are merged from whichever response carries them
# (the extend response has only the long text). `text_source` says where the
# body came from: `detail_response` (the detail API) or `dom` (rendered
# fallback). Zero captured responses with no DOM text is UPSTREAM_BROKEN so
# callers can tell breakage from an empty post.
# No login, no cookie access, no signing, no UA change, no challenge solving.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}' || exit 2
case "$URL" in
  https://m.weibo.cn/status/[0-9]*|https://m.weibo.cn/detail/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}'
    exit 2
    ;;
esac

# The URL reaches the script only through the staged file; see
# bridge_common.sh for why env/argv/stdin cannot carry it.
DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air weibo detail");
const page = await task.newPage();
try {
  const TARGET = /\/statuses\/(show|extend)/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 20000 });
  const bodies = new Map();   // requestId -> response url
  const finished = new Set();
  const drain = async () => {
    for (const ev of await page.events()) {
      const params = ev.params || {};
      const responseUrl = (params.response && params.response.url) || "";
      if (ev.method === "Network.responseReceived" && TARGET.test(responseUrl)) {
        bodies.set(params.requestId, responseUrl);
      } else if (ev.method === "Network.loadingFinished") {
        finished.add(params.requestId);
      }
    }
  };
  // The detail page fires show/extend right after hydration; poll up to ~12s.
  for (let i = 0; i < 6; i++) {
    await page.waitForTimeout(2000);
    await drain();
    if (bodies.size > 0) break;
  }
  await page.evaluate(() => window.scrollBy(0, Math.max(800, window.innerHeight * 2)));
  await page.waitForTimeout(1500);
  await drain();
  await page.waitForTimeout(800);
  await drain();
  const stripTags = (html) => String(html || "").replace(/<[^>]+>/g, "");
  const decode = (text) => String(text || "")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&#39;/g, "'");
  let best = { text: "", author: "", created_at: "", id: "" };
  let textSource = "";
  let captured = 0;
  for (const [requestId, responseUrl] of bodies) {
    if (!finished.has(requestId)) continue;
    captured += 1;
    try {
      const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
      const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
      const payload = JSON.parse(raw);
      const data = payload && typeof payload.data === "object" ? payload.data : {};
      const user = data.user && typeof data.user === "object" ? data.user : {};
      // show 响应带 user/created_at/id，extend 响应只有长篇正文：字段分别合并，
      // 正文取最长那份（extend 的 longTextContent 才是全文）。
      if (!best.id && data.id) best.id = String(data.id);
      if (!best.author && user.screen_name) best.author = String(user.screen_name);
      if (!best.created_at && data.created_at) best.created_at = String(data.created_at);
      const sources = [];
      if (data.longText && data.longText.longTextContent) sources.push(data.longText.longTextContent);
      if (data.longTextContent) sources.push(data.longTextContent);
      if (data.text) sources.push(data.text);
      for (const source of sources) {
        const text = decode(stripTags(source)).trim();
        if (text.length > best.text.length) {
          best.text = text;
          textSource = "detail_response";
        }
      }
    } catch (e) {}
  }
  const dom = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const nodes = document.querySelectorAll(".weibo-text");
    let text = "";
    for (const node of nodes) {
      const value = String(node.innerText || node.textContent || "").trim();
      if (value.length > text.length) text = value;
    }
    const nameEl = document.querySelector(".m-text-cut, .name");
    const timeEl = document.querySelector(".time");
    return {
      text: text,
      author: nameEl ? String(nameEl.textContent || "").trim() : "",
      time: timeEl ? String(timeEl.textContent || "").trim() : "",
      final_url: location.href,
      login_required: /passport\.weibo\.com|扫码登录|立即登录|登录微博/.test(location.href + body) && !nodes.length,
      risk: /拖动滑块|安全验证|captcha|验证码/i.test(body) && !nodes.length,
    };
  });
  if (dom.text.length > best.text.length) {
    best.text = dom.text;
    textSource = "dom";
  }
  if (!best.author && dom.author) best.author = dom.author;
  try { await page.cdp("Network.disable"); } catch (e) {}
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  if (!best.text && captured === 0) {
    emit({ error_class: "UPSTREAM_BROKEN", reason: "no_detail_response_captured",
           final_url: dom.final_url, login_required: dom.login_required, blocked: dom.risk });
  } else if (!best.text) {
    emit({ error_class: "EMPTY_RESULT", reason: "detail_page_has_no_text",
           final_url: dom.final_url, login_required: dom.login_required && !best.text,
           blocked: dom.risk && !best.text, captured: captured });
  } else {
    // created_at（show 响应）优先；没有就用页面上的 .time 文本。两者都不带时区：
    // m.weibo.cn 的 .time 是北京时间（UTC+8），按 +08:00 显式解释，不依赖机器时区。
    const beijingToIso = (raw) => {
      const m = String(raw || "").match(/([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})(?:[ T]+([0-9]{1,2}):([0-9]{2}))?/);
      if (!m) return null;
      const stamp = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
                             Number(m[4] || 0) - 8, Number(m[5] || 0));
      return new Date(stamp).toISOString().replace(".000Z", "Z");
    };
    let published = null;
    if (best.created_at) {
      try { published = new Date(best.created_at).toISOString().replace(".000Z", "Z"); } catch (e) {}
    }
    if (!published) published = beijingToIso(dom.time);
    emit({
      kind: "status",
      id: best.id || ((URL.match(/[0-9]+/) || [""])[0]),
      url: dom.final_url,
      title: best.text.split("\n")[0].slice(0, 200),
      author: best.author,
      text: best.text,
      text_source: textSource || "dom",
      published_at: published,
      login_required: false, blocked: false,
      truncated: false, complete: true, captured: captured,
    });
  }
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({
    error_class: "UPSTREAM_BROKEN",
    reason: "page_load_failed",
    detail: String((error && error.message) || error).slice(0, 200),
  }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
)
OUT=$(air_extract_json "$RAW")
if [ -z "$OUT" ]; then
  echo '{"error_class":"UPSTREAM_BROKEN","reason":"bridge_output_missing"}'
  exit 2
fi
echo "$OUT"
