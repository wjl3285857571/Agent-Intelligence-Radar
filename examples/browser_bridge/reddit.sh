#!/bin/bash
# AIR Reddit bridge (channels fetch_reddit_post / fetch_reddit_comments).
#
#   argv[1]  the target URL — the ONLY real navigation:
#              https://www.reddit.com/r/<sub>/comments/<id>[/<slug>/]
#   env      AIR_REDDIT_MODE = post | comments
#   stdout   one JSON line:
#              {"post":{...} | null, "comments":[...], "state":{...},
#               "complete":true,"truncated":false,"login_required":false,"blocked":false}
#            or {"error_class":"...","reason":"..."}
#
# Guest-first, DOM-only: the script navigates once and reads the rendered
# shreddit-* custom elements (light DOM — no shadow-root digging needed).
# It never builds, signs, patches or replays a request, never reads a cookie,
# never logs in and never solves a challenge. Scrolling / "more replies"
# clicks only make the page issue its own requests.
#
# Measured 2026-12-06 (guest Ego Lite session), post r/AI_Agents/1ybrgnz:
#   plain HTTP on *.json → HTTP 403 (IP-blocked, HTML block page);
#   guest browser page renders shreddit-post (post-title / author / score /
#   comment-count=195 / created-timestamp / post-type) with the self text in
#   [slot="text-body"], and ~100 shreddit-comment elements carrying
#   thingid / author / score / depth / permalink / created + [slot="comment"]
#   body text. Guests therefore see a subset of a busy thread; the Python
#   layer reports login_limited instead of pretending the thread ends there.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
MODE="${AIR_REDDIT_MODE:-post}"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_reddit_url"}' || exit 2
case "$MODE" in
  post|comments) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_reddit_mode"}'
    exit 2
    ;;
esac
case "$URL" in
  https://www.reddit.com/r/*/comments/*|https://reddit.com/r/*/comments/*|https://old.reddit.com/r/*/comments/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_reddit_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_reddit_url"}'
  exit 2
}
air_input_write "$DIR" mode "$MODE" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_reddit_mode"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const MODE = fs.readFileSync("$DIR/mode", "utf8").trim();
const task = await taskSpace("air reddit " + MODE);
const page = task.page("p1");

const emit = (obj) => console.log("__AIR_JSON__" + JSON.stringify(obj));

try {
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 40000 });
  await page.waitForTimeout(6000);

  if (MODE === "comments") {
    // 滚动只让页面自己发它本来就要发的请求；页面不发就到此为止，不造请求。
    for (let i = 0; i < 4; i++) {
      await page.evaluate(() => window.scrollBy(0, 3000));
      await page.waitForTimeout(2000);
    }
    // 「N more replies」这类展开按钮：点开同样由页面自己发请求。
    try {
      await page.evaluate(() => {
        let n = 0;
        for (const el of document.querySelectorAll("button, a")) {
          const t = (el.textContent || "").trim();
          if (/more repl|more comment|view more/i.test(t)) {
            try { el.click(); n += 1; } catch (e) {}
          }
          if (n >= 5) break;
        }
      });
      await page.waitForTimeout(3000);
    } catch (e) {}
  }

  // MODE 是 Node 侧变量，页面上下文里看不到，必须当参数传进去。
  const data = await page.evaluate((mode) => {
    const text = (el) => el ? String(el.innerText || el.textContent || "").replace(/\u00a0/g, " ").trim() : "";
    const attr = (el, name) => el ? String(el.getAttribute(name) || "") : "";
    const num = (el, name) => {
      const raw = attr(el, name);
      if (!raw) return null;
      const n = Number(raw);
      return isFinite(n) ? n : null;
    };
    const strip = (value) => String(value || "").replace(/^t[0-9]_/, "");

    const postEl = document.querySelector("shreddit-post");
    let post = null;
    if (postEl) {
      const media = [];
      const push = (src) => { if (src && media.indexOf(src) === -1) media.push(src); };
      for (const img of postEl.querySelectorAll('img[src*="preview.redd.it"], img[src*="i.redd.it"]')) {
        push(img.getAttribute("src"));
      }
      for (const a of postEl.querySelectorAll('a[href*="i.redd.it"], a[href*="preview.redd.it"]')) {
        push(a.getAttribute("href"));
      }
      const h1 = document.querySelector("h1");
      post = {
        id: strip(attr(postEl, "id")),
        title: attr(postEl, "post-title") || text(h1),
        author: attr(postEl, "author"),
        subreddit: attr(postEl, "subreddit-prefixed-name") || attr(postEl, "subreddit-name"),
        score: num(postEl, "score"),
        upvote_ratio: num(postEl, "upvote-ratio"),
        comment_count: num(postEl, "comment-count"),
        created_at: attr(postEl, "created-timestamp"),
        permalink: attr(postEl, "permalink"),
        post_type: attr(postEl, "post-type"),
        body: text(postEl.querySelector('[slot="text-body"]')),
        media: media.slice(0, 10),
      };
    }

    const comments = [];
    if (mode === "comments") {
      for (const el of document.querySelectorAll("shreddit-comment")) {
        const content = text(el.querySelector('[slot="comment"]'));
        const parentEl = el.parentElement ? el.parentElement.closest("shreddit-comment") : null;
        comments.push({
          id: strip(attr(el, "thingid")),
          author: attr(el, "author"),
          score: num(el, "score"),
          depth: num(el, "depth"),
          parent_id: parentEl ? strip(attr(parentEl, "thingid")) : "",
          permalink: attr(el, "permalink"),
          created_at: attr(el, "created"),
          content: content,
          deleted: content === "" || /^\[(deleted|removed)\]$/i.test(content),
        });
      }
    }

    const body = document.body ? (document.body.innerText || "") : "";
    const loginLink = document.querySelector('a[href*="/login"], a[href*="/register"]');
    const loggedIn = !loginLink && /log out|退出登录/i.test(body);
    return {
      post: post,
      comments: comments,
      state: {
        final_url: location.href,
        doc_title: document.title,
        body_len: body.length,
        user_logged_in: loggedIn,
        // 游客态才会出现登录入口；登录后页头换成用户菜单。
        login_wall: !!loginLink && /log in to continue|登录后查看/i.test(body),
        risk: /whoa there|blocked by network security|unusual traffic|访问过于频繁|已被阻止/i.test(body),
      },
    };
  }, MODE);

  const post = data.post;
  const complete = !!post;
  emit({
    post: post,
    comments: data.comments,
    state: data.state,
    // 一页都没读到：风控页才是 PLATFORM_BLOCKED，否则是页面结构变了。
    blocked: !complete && data.state.risk,
    login_required: !complete && !data.state.risk && data.state.login_wall,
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
