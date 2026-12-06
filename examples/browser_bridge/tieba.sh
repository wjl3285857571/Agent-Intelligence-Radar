#!/bin/bash
# AIR Tieba bridge (channels fetch_tieba_post / fetch_tieba_comments).
#
#   argv[1]  the target URL — the ONLY real navigation:
#              https://tieba.baidu.com/p/<tid>
#   env      AIR_TIEBA_MODE = post | comments
#   stdout   one JSON line:
#              {"pages":[{...page_pc payload...}], "captured":n, "state":{...},
#               "complete":true,"truncated":false,"login_required":false,"blocked":false}
#            or {"error_class":"...","reason":"..."}
#
# Guest-first, interception-first: CDP `Network.enable` is turned on BEFORE
# navigation, and the script only *reads* the response body of the page's own
# `/c/f/pb/page_pc` call (URL whitelist). No request is built, signed, patched,
# re-issued or replayed; no cookie is read, no login is performed, no challenge
# is solved.
#
# Measured 2026-12-06 (guest Ego Lite session):
#   https://tieba.baidu.com/p/<tid>  → HTTP 403 + 百度安全验证 over plain HTTP,
#   but a real browser renders the thread and the page itself issues
#   `/c/f/pb/page_pc` (82KB JSON): thread title / first_floor content /
#   post_list floors / sub_post_list (楼中楼) / user_list.
#   Guest still sees only part of a busy thread (DOM: 「登录后查看全部评论内容」),
#   which the Python layer reports as login_limited instead of pretending the
#   thread has that many replies.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
MODE="${AIR_TIEBA_MODE:-post}"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_tieba_url"}' || exit 2
case "$MODE" in
  post|comments) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_tieba_mode"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_tieba_url"}'
  exit 2
}
air_input_write "$DIR" mode "$MODE" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_tieba_mode"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const MODE = fs.readFileSync("$DIR/mode", "utf8");
const task = await taskSpace("air tieba " + MODE);
const page = task.page("p1");

const emit = (obj) => console.log("__AIR_JSON__" + JSON.stringify(obj));

try {
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 40000 });
  await page.waitForTimeout(6000);

  // --- capture the page-issued thread payload (whitelist: /c/f/pb/page*) ----
  const seen = new Set();
  const pages = [];
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      if (ev.method !== "Network.responseReceived") continue;
      const u = (p.response && p.response.url) || "";
      if (u.indexOf("tieba.baidu.com/c/f/pb/page") === -1) continue;
      if (!p.requestId || seen.has(p.requestId)) continue;
      seen.add(p.requestId);
      try {
        const res = await page.cdp("Network.getResponseBody", { requestId: p.requestId });
        const text = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
        const parsed = JSON.parse(text);
        if (parsed && typeof parsed === "object" && Array.isArray(parsed.post_list)) pages.push(parsed);
      } catch (e) {}
    }
  };
  await drain();

  // 楼层与楼中楼都在首屏 payload 里；评论模式下再滚几次，让页面自己把
  // 「查看更多回复」这类折叠区发出来（页面不发就到此为止，不造请求）。
  for (let i = 0; i < 3; i++) {
    await page.evaluate(() => window.scrollBy(0, 2400));
    await page.waitForTimeout(2500);
    await drain();
  }
  if (MODE === "comments") {
    try {
      await page.evaluate(() => {
        let n = 0;
        for (const el of document.querySelectorAll("div,span,a")) {
          const t = (el.textContent || "").trim();
          if (t === "查看更多回复" || /^展开\\d+条回复$/.test(t) || t === "查看更多") {
            try { el.click(); n += 1; } catch (e) {}
          }
          if (n >= 3) break;
        }
      });
      await page.waitForTimeout(3000);
      await drain();
    } catch (e) {}
  }

  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    return {
      final_url: location.href,
      doc_title: document.title,
      body_len: body.length,
      // 游客态帖子页的折叠提示：读到它说明「还有一部分要登录才展开」。
      // 不把通用的「立即登录」按钮文案算进来 —— 每个页面都有，拿它当判据
      // 等于恒为真（Python 侧以 reply_num 与楼层数比较为主判据）。
      login_wall: /登录后查看全部评论内容|登录探索更多内容/.test(body),
      risk: /百度安全验证|拖动滑块|验证码|操作过于频繁/i.test(body),
    };
  });

  const complete = pages.length > 0;
  emit({
    pages: pages,
    captured: seen.size,
    state: state,
    // 一页 payload 都没读到：页面被风控挡了才是 PLATFORM_BLOCKED，
    // 否则是页面结构变了（UPSTREAM_BROKEN），两者不混。
    blocked: !complete && state.risk,
    login_required: !complete && !state.risk && state.login_wall,
    complete: complete,
    truncated: false,
  });
} catch (error) {
  emit({ error_class: "UPSTREAM_BROKEN", reason: "page_load_failed",
         detail: String((error && error.message) || error).slice(0, 200) });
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
