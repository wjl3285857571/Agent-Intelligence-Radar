#!/bin/bash
# AIR Weibo guest bridge (batch2-1): network-response interception through the
# *guest* m.weibo.cn search page in Ego Lite (channel `weibo_guest`, the only
# channel of `search_weibo`). Contract (same as douyin_session.sh):
#
#   argv[1]  search URL (https://m.weibo.cn/search?containerid=...) — the ONLY
#            real navigation.
#   stdout   one JSON line:
#     {"results":[{"title","url","author","published_at"}],"final_url":...,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Interception-first: CDP `Network.enable` is turned on before navigation, so
# the page's own document-start search requests are seen; `getResponseBody`
# reads the JSON the page already fetched from
# m.weibo.cn/api/container/getIndex (URL whitelist). No request is modified or
# re-issued, no cookies are read, no login is performed, no challenge is
# solved. Scroll count (pagination trigger, 1..3) comes from
# AIR_WEIBO_MAX_PAGES. If interception captures the search JSON but parses no
# mblog card, extraction falls back to the rendered DOM (.weibo-text cards) —
# best effort; if zero search responses were captured at all the page load is
# reported as UPSTREAM_BROKEN so callers can distinguish breakage from an
# empty result page.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
SCROLLS=$(air_clamp_int "$AIR_WEIBO_MAX_PAGES" 2 1 3)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_guest_url"}' || exit 2
case "$URL" in
  https://m.weibo.cn/search\?*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_guest_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_guest_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air weibo guest");
const page = await task.newPage();
try {
  const TARGET = "m.weibo.cn/api/container/getIndex";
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
    return {
      final_url: location.href,
      login_required: /passport\\.weibo\\.com|扫码登录|立即登录|登录微博/.test(location.href + body) &&
        !document.querySelector(".weibo-text"),
      risk: /拖动滑块|安全验证|captcha|验证码/i.test(body) && !document.querySelector(".weibo-text"),
      dom_cards: document.querySelectorAll(".weibo-text").length,
    };
  });
  const stripTags = (html) => String(html || "").replace(/<[^>]+>/g, "");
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
      const cards = [];
      const walk = (node) => {
        if (!node || typeof node !== "object") return;
        if (node.mblog && typeof node.mblog === "object") cards.push(node.mblog);
        for (const value of Object.values(node)) walk(value);
      };
      walk(payload);
      for (const mblog of cards) {
        const id = mblog.id || mblog.bid;
        if (!id || seen.has(id)) continue;
        seen.add(id);
        const fullText = stripTags(mblog.text || "").trim();
        let published = null;
        if (mblog.created_at) {
          try { published = new Date(mblog.created_at).toISOString().replace(".000Z", "Z"); } catch (e) {}
        }
        const row = {
          title: fullText.split("\\n")[0].slice(0, 200),
          url: "https://m.weibo.cn/status/" + id,
          author: String((mblog.user && mblog.user.screen_name) || ""),
          published_at: published,
        };
        // Interaction counts ride along on the row so the Python side can map
        // them into Candidate.metrics. Names match the upstream mblog fields;
        // absent counts stay absent (never faked as 0).
        for (const key of ["reposts_count", "comments_count", "attitudes_count"]) {
          if (typeof mblog[key] === "number") row[key] = mblog[key];
        }
        rows.push(row);
      }
    } catch (e) {}
  }
  if (rows.length === 0) {
    // DOM fallback: interception saw the search JSON but parsed no mblog card.
    const domRows = await page.evaluate(() => {
      const out = [];
      for (const textEl of document.querySelectorAll(".weibo-text")) {
        const card = textEl.closest('[class*="card"]') || textEl.parentElement;
        const link = card ? card.querySelector('a[href*="/status/"]') : null;
        const text = String(textEl.textContent || "").trim();
        if (!text) continue;
        out.push({
          title: text.split("\\n")[0].slice(0, 200),
          url: link ? "https://m.weibo.cn" + link.getAttribute("href") : "",
          author: (function () {
            const nameEl = card && card.querySelector(".m-text-cut, .name");
            return nameEl ? String(nameEl.textContent || "").trim() : "";
          })(),
          published_at: null,
        });
      }
      return out;
    });
    rows.push(...domRows);
  }
  try { await page.cdp("Network.disable"); } catch (e) {}
  if (captured === 0) {
    // One zero-response page load is upstream breakage (e.g. a CDN edge
    // error), not a legitimate empty result: report it as such so the chain
    // can fall back. 拦截到了 JSON 但 0 条可解析卡片才走 DOM/EMPTY。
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
      login_required: state.login_required && rows.length === 0,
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
