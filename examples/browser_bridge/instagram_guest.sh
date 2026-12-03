#!/bin/bash
# AIR Instagram public-page bridge: read a public post or profile as a guest
# (no login, no cookie access, no challenge solving).
#
# Contract (channel `instagram_page_browser`):
#
#   argv[1]  instagram.com URL（/p/<code>/、/reel/<code>/ 或 /<用户名>/）
#   stdout   one JSON line:
#     {"kind":"post"|"profile","text":"...","title":"...","description":"...",
#      "final_url":"...","login_required":false,"blocked":false,
#      "truncated":false,"complete":true}
#   or      {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测（游客态）：公开帖子页可读（正文 + 评论在 role=main 里，
# og:description 带点赞/评论数与正文开头）；公开主页可读（简介 + 粉丝数）。
# 搜索没有公开入口：/explore/tags/<tag>/ 直接 ERR_HTTP_RESPONSE_CODE_FAILURE，
# /web/search/topsearch/ 与 /api/v1/web/search/topsearch/ 都是 404 —— 所以
# Instagram 只注册读取通道，搜索在 docs/channel-status.md 里记 upstream_broken。
#
# Use as AIR_BROWSER_CMD_INSTAGRAM_PAGE:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_INSTAGRAM_PAGE="bash examples/browser_bridge/instagram_guest.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_instagram_url"}' || exit 2
case "$URL" in
  https://www.instagram.com/*|https://instagram.com/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_instagram_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_instagram_url"}'
  exit 2
}

air_bridge_run > "$DIR/out" 2>&1 <<EOF
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air instagram guest");
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(4000);
  const r = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const main = document.querySelector('[role="main"]');
    const mainText = main ? String(main.innerText || "") : "";
    const meta = (key) => {
      const el = document.querySelector('meta[property="' + key + '"]')
        || document.querySelector('meta[name="' + key + '"]');
      return el ? String(el.getAttribute("content") || "") : "";
    };
    const path = location.pathname;
    const kind = /\/(p|reel|tv)\//.test(path) ? "post" : "profile";
    // 「Post无法访问」= 帖子已删除 / 非公开，不等于登录墙（公开帖子游客本来就能读）；
    // 登录墙的特征是登录表单在场且没有正文。
    const unavailable = /Post无法访问|Sorry, this page isn't available/i.test(body);
    const walled = /注册 Instagram|Log in|登录/.test(body) && (mainText || "").length < 100;
    return {
      kind: kind,
      title: document.title || "",
      description: meta("og:description") || meta("description"),
      text: mainText || body,
      final_url: location.href,
      gate: /注册 Instagram|Log in|登录/.test(body),
      walled: walled,
      body_len: body.length,
    };
  });
  const text = String(r.text || "").trim();
  console.log("__AIR_JSON__" + JSON.stringify({
    kind: r.kind,
    text: text,
    title: r.title,
    description: r.description,
    final_url: r.final_url,
    login_required: r.walled,
    unavailable: r.unavailable,
    blocked: false,
    truncated: false,
    complete: text.length > 0 && !r.walled && !r.unavailable,
    body_len: r.body_len,
  }));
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
