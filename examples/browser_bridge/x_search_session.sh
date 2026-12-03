#!/bin/bash
# AIR X topic-search bridge (第三部分-B): network-response interception through
# the logged-in x.com tab in Ego Lite (channel `x_topic_ego`).
#
#   argv[1]  search URL (https://x.com/search?q=<keyword>&f=live) — the ONLY
#            real navigation.
#   stdout   one JSON line:
#     {"captured":N,
#      "pages":[{"url":"...","status":200,"body":{...GraphQL payload...}}],
#      "bundle_pairs":["queryId:\"...\",operationName:\"...\""],
#      "login_wall":false,"challenge":false,"rate_limited":false,
#      "final_url":"...","truncated":false,"complete":true}
#   or     {"error_class":"...","reason":"..."}
#
# Interception-first (尖峰第三部分-A 实测结论): CDP `Network.enable` is turned on
# BEFORE navigation, so the page's own SearchTimeline request is seen;
# `Network.getResponseBody` reads the JSON the page already fetched for
# /i/api/graphql/<queryId>/SearchTimeline (URL whitelist — nothing else is
# read). The page's fetch/XHR are never patched, no request is modified or
# re-issued, no cookies are read, no response headers are read, no login is
# performed and no challenge is solved.
#
# Pagination is scroll-triggered (no extra navigation): the page issues the
# follow-up request itself (with the cursor in its variables) and this bridge
# intercepts that response too. The page count comes from AIR_X_MAX_PAGES
# (1..3, default 1).
#
# `login_wall` / `challenge` are raw page-text signals; the caller combines
# them with the row count, so a tweet that merely mentions 验证码 cannot fake
# a challenge page.
#
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
PAGES=$(air_clamp_int "$AIR_X_MAX_PAGES" 1 1 3)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}' || exit 2
case "$URL" in
  https://x.com/search?*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air x search session");
const page = task.page("p1");
try {
  const GRAPHQL = "/i/api/graphql/";
  const OP = "/SearchTimeline";
  // page.events() is cumulative for the tab, so request ids recorded before
  // this navigation belong to an earlier run and must not be captured again.
  const stale = new Set();
  for (const ev of await page.events()) {
    if (ev.params && ev.params.requestId) stale.add(ev.params.requestId);
  }
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(8000);
  const pending = new Map();  // requestId -> {url, status}
  const pushed = new Set();  // requestIds whose body was already captured
  const pages = [];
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
        if (u.indexOf(GRAPHQL) !== -1 && u.indexOf(OP) !== -1) {
          pending.set(requestId, { url: u, status: resp.status });
        }
      } else if (ev.method === "Network.loadingFinished") {
        const meta = pending.get(requestId);
        if (!meta) continue;
        pending.delete(requestId);
        pages.push({ url: meta.url, status: meta.status, body: await readBody(requestId) });
      }
    }
  };
  await drain();
  // 翻页 = 让页面自己继续滚到底并发出下一条 SearchTimeline（游标在页面自己的
  // 请求里，桥只读回响应）。每次追加页最多试 2 次滚动：滚到底 + 3.5s；仍没有
  // 新响应就停，不无限重试（串行、不轮询）。页尾标记则直接停。
  let endOfResults = false;
  for (let i = 1; i < $PAGES; i++) {
    if (endOfResults) break;
    const before = pages.length;
    for (let attempt = 0; attempt < 2; attempt++) {
      await page.evaluate(() => window.scrollTo(0, document.body ? document.body.scrollHeight : 0));
      await page.waitForTimeout(3500);
      await drain();
      if (pages.length > before) break;
    }
    endOfResults = await page.evaluate(() =>
      /reached the end|no more results|没有更多|到底了|已加载全部/i
        .test(document.body ? document.body.innerText : ""));
  }
  await page.waitForTimeout(1200);
  await drain();
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    return {
      final_url: location.href,
      login_wall: /sign in to x|log in to x|登录以查看|请登录|扫码登录|立即登录/i.test(body),
      challenge: /验证码|拖动滑块|安全验证|captcha/i.test(body),
      rate_limited: /rate limit exceeded|too many requests|速率限制|请求过于频繁/i.test(body),
    };
  });
  // Bundle scan (queryId fallback path): the client-web bundles of the SPA
  // carry the operation -> queryId table. Only the matched pair texts are
  // returned; nothing else from the bundle is kept.
  let bundle_pairs = [];
  const hasQueryId = pages.some((p) => /\/i\/api\/graphql\/[^/]+\/[A-Za-z0-9_]+/.test(p.url));
  if (!hasQueryId) {
    bundle_pairs = await page.evaluate(async () => {
      const found = [];
      const srcs = [...document.querySelectorAll("script[src]")].map((s) => s.src)
        .filter((s) => s.indexOf("/client-web/") !== -1).slice(0, 12);
      for (const src of srcs) {
        try {
          const text = await (await fetch(src)).text();
          for (const m of text.matchAll(/queryId:"[^"]+",operationName:"[^"]+"/g)) found.push(m[0]);
          for (const m of text.matchAll(/operationName:"[^"]+",queryId:"[^"]+"/g)) found.push(m[0]);
          if (found.length > 200) break;
        } catch (e) {}
      }
      return found;
    });
  }
  try { await page.cdp("Network.disable"); } catch (e) {}
  console.log("__AIR_JSON__" + JSON.stringify({
    captured: pages.length,
    pages: pages,
    bundle_pairs: bundle_pairs,
    login_wall: state.login_wall,
    challenge: state.challenge,
    rate_limited: state.rate_limited || pages.some((p) => p.status === 429),
    final_url: state.final_url,
    end_of_results: endOfResults,
    truncated: false,
    complete: true,
  }));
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
