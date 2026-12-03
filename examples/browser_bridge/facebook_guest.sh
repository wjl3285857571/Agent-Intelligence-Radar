#!/bin/bash
# AIR Facebook public-page bridge: read a public page/post or the public people
# directory as a guest (no login, no cookie access, no challenge solving).
#
# Contract (channels `facebook_page_browser` / `facebook_search_browser`):
#
#   argv[1]  facebook.com URL
#            * https://www.facebook.com/public/<keyword>  → 公开目录搜索
#            * 其它公开主页 / 帖子 URL                    → 读页面正文
#   stdout   one JSON line:
#     读页面: {"text":"...","title":"...","final_url":"...","login_required":false,
#              "blocked":false,"truncated":false,"complete":true}
#     搜索:   {"results":[{"title","url","author"}...],"final_url":"...",
#              "login_required":false,"blocked":false,"truncated":false,"complete":true}
#   or      {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测：公开主页对游客返回正文（role=main 可见）；/public/<词> 返回
# 公开用户/主页目录；单条帖子链接（/xxx/posts/<id>）对游客报「内容暂时无法显示」，
# 这种页面 login_required=true，由上层判成 NEED_CREDENTIAL。
#
# Use as AIR_BROWSER_CMD_FACEBOOK_PAGE / AIR_BROWSER_CMD_FACEBOOK_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_FACEBOOK_PAGE="bash examples/browser_bridge/facebook_guest.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_facebook_url"}' || exit 2
case "$URL" in
  https://www.facebook.com/*|https://facebook.com/*|https://web.facebook.com/*|https://m.facebook.com/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_facebook_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_facebook_url"}'
  exit 2
}

air_bridge_run > "$DIR/out" 2>&1 <<EOF
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air facebook guest");
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(4000);
  const r = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const main = document.querySelector('[role="main"]');
    const mainText = main ? String(main.innerText || "") : "";
    const gate = /登录或注册|登录 Facebook|Log in or sign up|Log in to Facebook/i.test(body);
    const risk = /验证码|安全验证|操作过于频繁|temporarily blocked|请稍后再试/i.test(body);
    const searchMode = /^\/public\//.test(location.pathname);
    const items = [];
    if (searchMode) {
      const blockedPath = /^\/(login|reg|recover|help|privacy|policies|photo|photos|watch|reel|reels|groups|events|marketplace|gaming|fundraisers|settings|notifications|messages|friends|bookmarks|saved|memories|places|jobs|ads|business|developers|careers|terms|about|legal)/i;
      const seen = new Set();
      for (const a of document.querySelectorAll('a[href]')) {
        const raw = a.getAttribute("href") || "";
        if (!/facebook\.com\//.test(raw) && raw.charAt(0) !== "/") continue;
        let href;
        try { href = new URL(raw, location.origin).href; } catch (e) { continue; }
        if (!/^https:\/\/[^/]*facebook\.com\//.test(href)) continue;
        const path = new URL(href).pathname;
        if (path === "/" || blockedPath.test(path)) continue;
        if (/\/photos\/?$/.test(path) || /[?&]sk=photos/.test(href)) continue;
        const title = String(a.innerText || "").trim().replace(/\s+/g, " ");
        if (!title || title.length < 2) continue;
        const key = path.replace(/\/+$/, "");
        if (seen.has(key)) continue;
        seen.add(key);
        items.push({title: title.slice(0, 200), url: href, author: ""});
        if (items.length >= 25) break;
      }
    }
    return {
      search_mode: searchMode,
      items: items,
      title: document.title || "",
      main_text: mainText || body,
      final_url: location.href,
      gate: gate,
      risk: risk,
      body_len: body.length,
    };
  });
  if (r.search_mode) {
    console.log("__AIR_JSON__" + JSON.stringify({
      results: r.items,
      final_url: r.final_url,
      login_required: r.gate && r.items.length === 0,
      blocked: r.risk && r.items.length === 0,
      truncated: false,
      complete: true,
      body_len: r.body_len,
    }));
  } else {
    const text = String(r.main_text || "").trim();
    const walled = /内容暂时无法显示|Content isn't available|此内容目前不可用/i.test(text);
    console.log("__AIR_JSON__" + JSON.stringify({
      text: text,
      title: r.title,
      final_url: r.final_url,
      login_required: (r.gate && text.length < 200) || walled,
      blocked: r.risk && text.length < 200,
      truncated: false,
      complete: text.length > 0,
      body_len: r.body_len,
    }));
  }
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({ error_class: "UPSTREAM_BROKEN", reason: "page_load_failed" }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
RAW=$(cat "$DIR/out")
RESULT=$(air_extract_json "$RAW")
if [ -z "$RESULT" ]; then
  RESULT='{"error_class":"UPSTREAM_BROKEN","reason":"bridge_output_missing"}'
fi
echo "$RESULT"
