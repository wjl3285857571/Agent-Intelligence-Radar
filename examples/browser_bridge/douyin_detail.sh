#!/bin/bash
# AIR Douyin detail bridge: network-response interception through
# the logged-in douyin.com tab in Ego Lite (channel `douyin_detail`).
#
#   argv[1]  item URL — https://www.douyin.com/video/<aweme_id> (video) or
#            https://www.douyin.com/note/<aweme_id> (image album); the ONLY
#            real navigation.
#   stdout   one JSON line:
#     {"text":"<描述正文>","title":"...","author":"...","duration_ms":...,
#      "content_kind":"video|note","statistics":{...},
#      "media":{"video_urls":[...],"music_urls":[...],"images":[...]},
#      "aweme_id":"...","final_url":"...","login_required":false,
#      "blocked":false,"truncated":false,"complete":true,"captured":N}
#   or     {"error_class":"...","reason":"..."}
#
# Interception-first: CDP `Network.enable` is turned on
# BEFORE navigation, so the page's own detail request is seen;
# `Network.getResponseBody` reads the JSON the page already fetched for
# /aweme/v1/web/aweme/detail/ (URL whitelist — nothing else is read). The page's
# fetch/XHR are never patched, no request is modified or re-issued, no cookies
# are read, no response headers are read, no login is performed and no challenge
# is solved.
#
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_detail_url"}' || exit 2
case "$URL" in
  https://www.douyin.com/video/*|https://www.douyin.com/note/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_detail_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_detail_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air douyin detail");
const page = task.page("p1");
try {
  const TARGET = "/aweme/v1/web/aweme/detail/";
  // page.events() is cumulative for the tab, so request ids recorded before
  // this navigation belong to an earlier run and must not be captured again.
  const stale = new Set();
  for (const ev of await page.events()) {
    if (ev.params && ev.params.requestId) stale.add(ev.params.requestId);
  }
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 25000 });
  await page.waitForTimeout(6000);
  const pending = new Map();   // requestId -> {url, status}
  const pushed = new Set();    // requestIds whose body was already captured
  let detail = null;
  const readBody = async (requestId) => {
    let body = null;
    try {
      const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
      const text = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
      body = JSON.parse(text);
    } catch (e) { body = null; }
    pushed.add(requestId);
    return body;
  };
  const drain = async () => {
    for (const ev of await page.events()) {
      const params = ev.params || {};
      const requestId = params.requestId;
      if (!requestId || stale.has(requestId) || pushed.has(requestId)) continue;
      if (ev.method === "Network.responseReceived") {
        const resp = params.response || {};
        const u = resp.url || "";
        if (u.indexOf(TARGET) !== -1) pending.set(requestId, { url: u, status: resp.status });
      } else if (ev.method === "Network.loadingFinished") {
        const meta = pending.get(requestId);
        if (!meta) continue;
        pending.delete(requestId);
        if (detail) continue;
        const body = await readBody(requestId);
        if (body && body.aweme_detail) detail = body;
      }
    }
  };
  await drain();
  await page.waitForTimeout(2000);
  await drain();
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const h1 = document.querySelector("h1");
    const meta = document.querySelector('meta[name="description"]');
    return {
      final_url: location.href,
      login_required: /扫码登录|登录抖音|请登录/.test(body),
      blocked: /拖动滑块|安全验证|captcha|验证码/i.test(body),
      dom_h1: h1 ? String(h1.innerText || h1.textContent || "").trim() : "",
      dom_meta: meta ? String(meta.content || "") : "",
    };
  });
  try { await page.cdp("Network.disable"); } catch (e) {}
  const info = detail && detail.aweme_detail ? detail.aweme_detail : null;
  if (!info) {
    console.log("__AIR_JSON__" + JSON.stringify({
      error_class: "UPSTREAM_BROKEN",
      reason: "no_detail_response_captured",
      final_url: state.final_url,
      login_required: state.login_required,
      blocked: state.blocked,
      dom_h1_len: state.dom_h1.length,
    }));
  } else {
    const desc = String(info.desc || info.title || "");
    const video = info.video || {};
    const play = video.play_addr || video.playAddr || video.download_addr || {};
    const music = info.music || {};
    // 图文帖（image album）：images[] 每项带 url_list；视频帖这个数组为空。
    // 每张图只取第一个可下载 URL，顺序即页面里的图片顺序。
    const images = (Array.isArray(info.images) ? info.images : [])
      .map((im) => {
        const list = (im && (im.url_list || im.urlList)) || [];
        return list.find((u) => typeof u === "string" && /^https?:\/\//.test(u)) || "";
      })
      .filter(Boolean);
    console.log("__AIR_JSON__" + JSON.stringify({
      text: desc,
      title: String(info.desc || info.title || "").split("\\n")[0].slice(0, 200),
      author: String((info.author && info.author.nickname) || ""),
      aweme_id: String(info.aweme_id || ""),
      content_kind: images.length ? "note" : "video",
      duration_ms: video.duration || null,
      statistics: info.statistics || null,
      media: {
        video_urls: (play.url_list || []).slice(0, 3),
        music_urls: (music.play_url && music.play_url.url_list || []).slice(0, 2),
        images: images,
      },
      final_url: state.final_url,
      login_required: state.login_required,
      blocked: state.blocked,
      truncated: false,
      complete: true,
      captured: 1,
      dom_h1_len: state.dom_h1.length,
    }));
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
