#!/bin/bash
# AIR Douyin session bridge: network-response interception through the
# logged-in douyin.com tab in Ego Lite (channel `douyin_ego`, first in the
# `search_douyin` chain, ahead of the DOM bridge). Contract:
#
#   argv[1]  search URL (https://www.douyin.com/search/<keyword>) — the ONLY
#            real navigation.
#   stdout   one JSON line, same payload shape as keyword_search.sh:
#     {"results":[{"title","url","author","published_at"}],"final_url":...,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Interception-first (supervisor decision 2026-11-30): CDP `Network.enable`
# is turned on before navigation, so even the page's own document-start search
# requests are seen; `Network.getResponseBody` reads the JSON the page already
# fetched for /aweme/v1/web/general/search/single/ (URL whitelist). The page's
# fetch/XHR are never patched, no request is modified or re-issued, no cookies
# are read, no login is performed, no challenge is solved. Scroll count
# (pagination trigger, 1..3) comes from AIR_DOUYIN_MAX_PAGES. Shadow-DOM
# extraction via keyword_search.sh remains the fallback channel.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
SCROLLS=$(air_clamp_int "$AIR_DOUYIN_MAX_PAGES" 2 1 3)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_session_url"}' || exit 2
case "$URL" in
  https://www.douyin.com/search/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_session_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_session_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air douyin session");
const page = task.page("p1");
try {
  const TARGET = "/aweme/v1/web/general/search/single/";
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 20000 });
  const bodies = new Map();   // requestId -> response url
  const finished = new Set(); // requestIds whose body is fully downloaded
  const drain = async () => {
    for (const ev of await page.events()) {
      const params = ev.params || {};
      if (ev.method === "Network.responseReceived" &&
          ((params.response && params.response.url) || "").includes(TARGET)) {
        bodies.set(params.requestId, params.response.url);
      } else if (ev.method === "Network.loadingFinished") {
        finished.add(params.requestId);
      }
    }
  };
  for (let i = 0; i < $SCROLLS; i++) {
    await page.evaluate(() => window.scrollBy(0, Math.max(1200, window.innerHeight * 3)));
    await page.waitForTimeout(2500);
    await drain();
  }
  await page.waitForTimeout(1500);
  await drain();
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const selfLink = !!document.querySelector('a[href*="/user/self"]');
    return {
      final_url: location.href,
      login_required: !selfLink && /扫码登录|登录抖音|请登录/.test(body),
      risk: /拖动滑块|安全验证|captcha|验证码/i.test(body),
    };
  });
  const rows = [];
  const seen = new Set();
  let captured = 0;
  for (const [requestId, url] of bodies) {
    if (!finished.has(requestId)) continue;
    captured += 1;
    try {
      const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
      const text = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
      const payload = JSON.parse(text);
      const data = Array.isArray(payload && payload.data) ? payload.data : [];
      for (const item of data) {
        const info = item && item.aweme_info;
        if (!info || !info.aweme_id || seen.has(info.aweme_id)) continue;
        seen.add(info.aweme_id);
        const desc = String(info.desc || "");
        let published = null;
        if (info.create_time) {
          try { published = new Date(Number(info.create_time) * 1000).toISOString().replace(".000Z", "Z"); } catch (e) {}
        }
        rows.push({
          title: desc.split("\n")[0].slice(0, 200),
          url: "https://www.douyin.com/video/" + info.aweme_id,
          author: String((info.author && info.author.nickname) || ""),
          published_at: published,
        });
      }
    } catch (e) {}
  }
  try { await page.cdp("Network.disable"); } catch (e) {}
  if (captured === 0) {
    // One zero-response page load is upstream breakage (e.g. a 502 edge
    // page), not a legitimate empty result: report it as such so the chain
    // can fall back. 抓到了但 0 条 aweme_info 才是 EMPTY_RESULT。
    console.log("__AIR_JSON__" + JSON.stringify({
      error_class: "UPSTREAM_BROKEN",
      reason: "no_search_response_captured",
      final_url: state.final_url,
      login_required: state.login_required,
      blocked: state.risk,
    }));
  } else {
    console.log("__AIR_JSON__" + JSON.stringify({
      results: rows, final_url: state.final_url,
      login_required: state.login_required,
      blocked: state.risk && rows.length === 0,
      truncated: false, complete: true, captured: captured,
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
