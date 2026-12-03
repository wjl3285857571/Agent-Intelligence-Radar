#!/bin/bash
# AIR X timeline DOM bridge: scrape the rendered profile timeline from the
# logged-in x.com tab in Ego Lite. Contract (channel x_timeline_browser):
#
#   argv[1]  profile URL (https://x.com/<account>)
#   stdout   one JSON line:
#     {"complete":true,"login_required":false,"truncated":false,
#      "tweets":[{"rest_id":"...","legacy":{"full_text":"...","created_at":"ISO"},
#                 "core":{"user_results":{"result":{"legacy":{"screen_name":"...","name":"..."}}}}}]}
#
# Cookies are attached by the browser itself. This bridge does not read,
# store, or print cookies or headers, and never logs in or solves challenges.
# Use as AIR_BROWSER_BRIDGE behind examples/browser_bridge/ego.mjs:
#   export AIR_BROWSER_BRIDGE="bash examples/browser_bridge/x_timeline.sh"
#   export AIR_BROWSER_CMD="node examples/browser_bridge/ego.mjs"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_timeline_url"}' || exit 2
case "$URL" in
  https://x.com/*|https://twitter.com/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_timeline_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_timeline_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air x timeline");
const page = task.page("p1");
try {
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(6000);
  const r = await page.evaluate(() => {
    const body = document.body.innerText || "";
    const gate = /sign in to x|log in to x|sign up to see|登录以查看|请登录|扫码登录/i.test(body);
    const risk = /验证码|拖动滑块|安全验证|captcha|challenge/i.test(body);
    const tweets = [];
    for (const article of document.querySelectorAll('article[data-testid="tweet"]')) {
      const link = article.querySelector('a[href*="/status/"]');
      if (!link) continue;
      const path = new URL(link.href, location.origin).pathname.split("/").filter(Boolean);
      if (path.length < 3 || path[1] !== "status") continue;
      const textEl = article.querySelector('[data-testid="tweetText"]');
      const timeEl = article.querySelector("time[datetime]");
      const nameEl = article.querySelector('[data-testid="User-Name"]');
      const fullText = String(textEl ? textEl.innerText : "").replace(/\\s+/g, " ").trim().slice(0, 500);
      if (!fullText) continue;
      tweets.push({
        rest_id: path[2],
        legacy: { full_text: fullText, created_at: timeEl ? timeEl.getAttribute("datetime") : "" },
        core: { user_results: { result: { legacy: {
          screen_name: path[0],
          name: nameEl ? String(nameEl.innerText).split("\\n")[0].trim().slice(0, 100) : path[0],
        } } } },
      });
      if (tweets.length >= 20) break;
    }
    return {
      tweets: tweets,
      final_url: location.href,
      login_required: gate && tweets.length === 0,
      blocked: risk && tweets.length === 0,
      articles_seen: document.querySelectorAll('article[data-testid="tweet"]').length,
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    complete: true, truncated: false,
    login_required: r.login_required, blocked: r.blocked,
    final_url: r.final_url, articles_seen: r.articles_seen,
    tweets: r.tweets,
  }));
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({ error_class: "UPSTREAM_BROKEN", reason: "page_load_failed" }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
)
RESULT=$(air_extract_json "$RAW")
if [ -z "$RESULT" ]; then
  RESULT='{"error_class":"UPSTREAM_BROKEN","reason":"bridge_output_missing"}'
fi
echo "$RESULT"
