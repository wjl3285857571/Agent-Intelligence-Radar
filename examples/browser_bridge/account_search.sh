#!/bin/bash
# AIR 登录态搜索桥（知乎 / 雪球 / Reddit）。
#
# 覆盖三家（与 air/discover/account_search.py 的 SPECS 同序）：
#   zhihu_search   https://www.zhihu.com/search?type=content&q=<kw>
#   xueqiu_search  https://xueqiu.com/k?q=<kw>
#   reddit_search  https://www.reddit.com/search/?q=<kw>
#
# 契约（与 keyword_search.sh 相同，另加 authenticated）：
#   argv[1] 搜索页 URL —— 唯一一次真实导航
#   stdout  一行 JSON：
#     {"results":[{"title","url","author","published_at"}...],
#      "authenticated":bool, "login_required":bool, "blocked":bool,
#      "truncated":false, "complete":true, "final_url":..., "diag":{...}}
#
# authenticated 的语义（AIR 侧据此决定 NEED_CREDENTIAL 还是 EMPTY_RESULT）：
#   只有拿到「已登录」正证据（页面出现退出登录入口，或读到了结果行）才为 true。
#   拿不到正证据时一律 false —— 宁可让 AIR 报缺凭据，也不把登录墙当成空结果。
#
# 边界：不登录、不读任何 cookie 值、不填凭据、不构造/重放请求、不解验证码。
# 登录态由持有会话的浏览器桥进程自己带上；本脚本只读渲染后的页面文本与
# 链接。需要浏览器桥在 PATH 上（见 README.md 的桥协议）。
#
# 未真验的部分（激活时按真实页面校准）：各站登录标记正则与结果链接形态；
# 零结果页也可能被判成未登录（保守方向，见上）。真验之前不要把本脚本当作
# 已验证可用。
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}' || exit 2
case "$URL" in
  https://www.zhihu.com/search*|https://zhihu.com/search*|\
  https://xueqiu.com/k\?*|https://www.xueqiu.com/k\?*|\
  https://www.reddit.com/search*|https://reddit.com/search*|\
  https://www.reddit.com/r/*/search*|https://reddit.com/r/*/search*) ;;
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
const task = await taskSpace("air account search");
const page = task.page("p1");
try {
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(6000);
  const r = await page.evaluate(() => {
    const host = location.hostname;
    const body = document.body ? (document.body.innerText || "") : "";
    const href = location.href;
    const LOGIN = {
      "zhihu.com": [/登录后/, /扫码登录/, /立即登录/, /sign\s?in/i],
      "xueqiu.com": [/登录后即可使用搜索/, /登录后即可/, /立即登录/],
      "reddit.com": [/\blog\s?in\b/i, /\bsign\s?in\b/i],
    };
    const AWAY = /\/signin|\/login|\/authwall|\/account\/unhuman|\/oauth/;
    const RISK = [/验证码/, /拖动滑块/, /安全验证/, /访问过于频繁/, /操作太频繁/,
                  /whoa there/i, /blocked/i, /unusual traffic/i];
    let items = [];
    const addItem = (title, url, author, published_at, metrics) => {
      title = String(title || "").trim().replace(/\s+/g, " ").slice(0, 200);
      if (!title || !url) return;
      if (items.some((item) => item.url === url)) return;
      items.push({ title, url, author: String(author || "").trim().slice(0, 100),
                   published_at: published_at || null, metrics: metrics || null });
    };
    const anchors = (selector) => Array.from(document.querySelectorAll('a[href*="' + selector + '"]'));

    if (host.endsWith("zhihu.com")) {
      // 问题/回答/专栏文章是知乎搜索结果的三类落点；导航链接天然不含这些路径。
      for (const a of anchors("/question/").concat(anchors("/p/"))) {
        addItem(a.innerText || a.getAttribute("aria-label"), a.href, "");
      }
    } else if (host.endsWith("reddit.com")) {
      // 新版 Reddit 搜索结果把每条帖子渲染成 [data-testid=search-post-unit]：
      // 标题链接、作者/版块在 search-telemetry-tracker 的 JSON 里，时间在
      // time[datetime] / faceplate-timeago[ts]，票数和评论数在 faceplate-number。
      // 尽量读真实发布时间与互动；老页面没有这些节点时再退回纯链接扫描。
      const units = Array.from(document.querySelectorAll('[data-testid="search-post-unit"]'));
      for (const unit of units) {
        if (items.length >= 20) break;
        let ctx = {};
        const tracker = unit.querySelector('search-telemetry-tracker[data-faceplate-tracking-context]');
        if (tracker) {
          try { ctx = JSON.parse(tracker.getAttribute('data-faceplate-tracking-context') || '{}'); } catch (e) { ctx = {}; }
        }
        const link = unit.querySelector('a[data-testid="post-title"]') || unit.querySelector('a[href*="/comments/"]');
        if (!link) continue;
        let href = link.getAttribute("href") || "";
        if (!href) continue;
        if (href.charAt(0) === "/") href = "https://www.reddit.com" + href;
        if (/\/comment\//.test(href)) continue;
        const title = (ctx.post && ctx.post.title) || link.getAttribute("aria-label") || link.innerText || "";
        const timeEl = unit.querySelector("time[datetime]");
        const agoEl = unit.querySelector("faceplate-timeago[ts]");
        const published = timeEl ? timeEl.getAttribute("datetime") : (agoEl ? agoEl.getAttribute("ts") : null);
        let score = null;
        let comments = null;
        for (const n of unit.querySelectorAll("faceplate-number")) {
          const val = n.getAttribute("number");
          if (val === null) continue;
          const holder = n.parentElement ? String(n.parentElement.innerText || "") : "";
          if (/评论|comment/i.test(holder)) comments = parseInt(val, 10);
          else if (/票|vote|point|upvote/i.test(holder)) score = parseInt(val, 10);
        }
        const metrics = {};
        if (score !== null && isFinite(score)) metrics.score = score;
        if (comments !== null && isFinite(comments)) metrics.comments = comments;
        const author = (ctx.profile && ctx.profile.name) || "";
        addItem(title, href, author, published, Object.keys(metrics).length ? metrics : null);
        const pushed = items[items.length - 1];
        if (pushed && pushed.url === href) {
          if (ctx.subreddit && ctx.subreddit.name) pushed.subreddit = String(ctx.subreddit.name);
          if (ctx.post && ctx.post.id) pushed.post_id = String(ctx.post.id).replace(/^t3_/, "");
        }
      }
      // 兼容旧版/简化页面：没有 search-post-unit 时退回链接扫描。
      if (items.length === 0) {
      for (const a of anchors("/comments/")) {
        // 搜索结果页也会列出评论永久链接（/comments/<id>/comment/<cid>/），
        // 那不是帖子：只收帖子落点，否则候选里混进「评论」标题。
        const href = a.href || "";
        if (/\/comment\//.test(href)) continue;
        addItem(a.innerText || a.getAttribute("aria-label"), href, "");
      }
      }
    } else {
      // 雪球：帖子落点是 /<uid>/<statusId>，个股落点是 /S/<code>。
      for (const a of Array.from(document.querySelectorAll("a[href]"))) {
        if (/^\/\d{5,}\/\d{5,}/.test(a.getAttribute("href") || "") || /^\/S\/[A-Z0-9]+/.test(a.getAttribute("href") || "")) {
          addItem(a.innerText || a.getAttribute("title"), a.href, "");
        }
      }
    }

    const loginMarkers = (LOGIN[Object.keys(LOGIN).find((key) => host.endsWith(key))] || [])
      .filter((pattern) => pattern.test(body)).map((pattern) => String(pattern));
    const riskMarkers = RISK.filter((pattern) => pattern.test(body)).map((pattern) => String(pattern));
    const signedInMarker = /退出登录|退出|log\s?out|sign\s?out/i.test(body);
    const login_required = items.length === 0 && (AWAY.test(href) || loginMarkers.length > 0);
    const blocked = items.length === 0 && riskMarkers.length > 0;
    return {
      items: items.slice(0, 20),
      final_url: href,
      login_required,
      blocked,
      authenticated: !login_required && !blocked && (items.length > 0 || signedInMarker),
      diag: { login_markers: loginMarkers.slice(0, 5), risk_markers: riskMarkers.slice(0, 5),
              signed_in_marker: signedInMarker, body_len: body.length },
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    results: r.items,
    authenticated: r.authenticated,
    final_url: r.final_url,
    login_required: r.login_required,
    blocked: r.blocked,
    truncated: false,
    complete: true,
    diag: r.diag,
  }));
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({ error_class: "UPSTREAM_BROKEN", reason: "page_load_failed" }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
)
air_extract_json "$RAW"
