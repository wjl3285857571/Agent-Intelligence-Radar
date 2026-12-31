#!/bin/bash
# AIR X post bridge: read one post (and its author's self-replies) from the
# logged-in x.com tab in Ego Lite. Contract (channel `x_browser`):
#
#   argv[1]  post URL (https://x.com/<user>/status/<id>)
#   stdout   one JSON line:
#     {"text":"<正文，多条自回复用空行分隔>","title":"<首行>","author":"...",
#      "published_at":"<ISO>","final_url":"...","login_required":false,
#      "blocked":false,"truncated":false,"complete":true,"articles_seen":N}
#   or      {"error_class":"...","reason":"..."}
#
# Cookies are attached by the browser itself. This bridge does not read, store
# or print cookies or headers, never logs in, and never solves a challenge.
# Use as AIR_BROWSER_CMD_X_POST (or the shared AIR_BROWSER_CMD):
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_X_POST="bash examples/browser_bridge/x_post.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_post_url"}' || exit 2
case "$URL" in
  https://x.com/*/status/*|https://twitter.com/*/status/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_post_url"}'
    exit 2
    ;;
esac

# The URL reaches the script only through the staged file (see bridge_common.sh).
DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_post_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air x post");
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(5000);
  const r = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const gate = /sign in to x|log in to x|sign up to see|登录以查看|请登录|扫码登录/i.test(body);
    const risk = /验证码|拖动滑块|安全验证|captcha/i.test(body);
    const articles = Array.from(document.querySelectorAll('article[data-testid="tweet"]'));
    const rows = [];
    for (const article of articles) {
      const link = article.querySelector('a[href*="/status/"]');
      if (!link) continue;
      const textEl = article.querySelector('[data-testid="tweetText"]');
      const nameEl = article.querySelector('[data-testid="User-Name"]');
      const timeEl = article.querySelector("time[datetime]");
      const value = String(textEl ? textEl.innerText : "").trim();
      if (!value) continue;
      const href = link.getAttribute("href") || "";
      const handle = href.split("/").filter(Boolean)[0] || "";
      rows.push({
        handle: handle,
        author: nameEl ? String(nameEl.innerText).split("\n")[0].slice(0, 60) : handle,
        text: value,
        created_at: timeEl ? timeEl.getAttribute("datetime") : "",
      });
    }
    const articleView = document.querySelector('[data-testid="twitterArticleReadView"]');
    const articleTitle = document.querySelector('[data-testid="twitter-article-title"]');
    return {
      rows: rows,
      final_url: location.href,
      gate: gate,
      risk: risk,
      article_text: articleView ? String(articleView.innerText || "").trim() : "",
      article_title: articleTitle ? String(articleTitle.innerText || "").trim() : "",
    };
  });
  const focal = r.rows.length ? r.rows[0] : null;
  const parts = [];
  for (const row of r.rows) {
    if (!focal) break;
    if (row.handle && focal.handle && row.handle !== focal.handle) continue;
    parts.push(row.text);
  }
  // 他人回复（只读当前页面已经渲染出的 article）：与主帖/作者串分开放，
  // 不混进正文，也不把页面没加载出的回复当成「没有回复」。
  const seenReplies = new Set();
  const replies = [];
  for (const row of r.rows) {
    if (!focal) break;
    if (!row.text || !row.handle) continue;
    if (focal.handle && row.handle === focal.handle) continue;
    const key = row.href || row.text;
    if (seenReplies.has(key)) continue;
    seenReplies.add(key);
    const href = row.href || "";
    const url = href ? (href.startsWith("http") ? href : "https://x.com" + href) : "";
    replies.push({ handle: row.handle, author: row.author, text: row.text,
                   created_at: row.created_at, url: url });
    if (replies.length >= 20) break;
  }
  const tweetText = parts.join("\n\n");
  // 文章型帖子（Article）没有 tweetText：正文在 twitterArticleReadView 里。
  const text = tweetText || r.article_text;
  const title = r.article_title
    || (focal ? String(focal.text).split("\n")[0].slice(0, 120) : "");
  console.log("__AIR_JSON__" + JSON.stringify({
    text: text,
    title: title,
    author: focal ? focal.author : "",
    published_at: focal ? focal.created_at : "",
    final_url: r.final_url,
    login_required: r.gate && !text,
    blocked: r.risk && !text,
    truncated: false,
    complete: Boolean(text),
    articles_seen: r.rows.length,
    replies: replies,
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
