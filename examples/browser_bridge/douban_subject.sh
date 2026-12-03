#!/bin/bash
# AIR 豆瓣条目桥（通道 `douban_subject_browser`）：游客态读电影 / 图书 / 音乐条目页。
#
#   argv[1]  https://<movie|book|music>.douban.com/subject/<id>/
#   stdout   one JSON line:
#     {"title","year","rating","rating_count","info","intro","tags":[],
#      "hot_comments":[{"author","text","votes"}],"final_url","body_len",
#      "rate_limited":false,"blocked":false,"login_required":false,
#      "truncated":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测：纯 HTTP 会被 sec.douban.com 的工作量证明挑战页接管（Python
# 侧读不到条目）；浏览器正常导航时该挑战由豆瓣自己的 JS 完成。本脚本只做正常
# 导航 + 读渲染后的 DOM：不读挑战字段、不代填表单、不解验证码、不读 cookie。
#
# 评分只取页面原样文本（如 "8.7"），不四舍五入、不推测；取不到就留空，
# 由上层标 rating_available=false。
#
# Use as AIR_BROWSER_CMD_DOUBAN_SUBJECT:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_DOUBAN_SUBJECT="bash examples/browser_bridge/douban_subject.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_douban_url"}' || exit 2
case "$URL" in
  https://movie.douban.com/subject/[0-9]*|https://book.douban.com/subject/[0-9]*|https://music.douban.com/subject/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_douban_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_douban_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air douban subject");
// 复用固定命名页：桥的浏览器是常驻的，每次 newPage() 都会新增一页，
// 开满预算（实测 8 页）后 Ego 直接拒绝导航（pageBudgetError）。
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 40000 });
  // 挑战页会在 load 后自己 POST 回去并重定向：轮询到「标题带豆瓣且正文够了」
  // 或 25 秒上限。整个等待期间不做任何写入 / 表单提交。
  for (let i = 0; i < 10; i++) {
    await page.waitForTimeout(2500);
    const ready = await page.evaluate(() => {
      const body = document.body ? document.body.innerText : "";
      return document.title.length > 2
        && body.length > 1200
        && !/载入中|正在载入/.test(body);
    });
    if (ready) break;
  }
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const txt = (el) => (el ? norm(el.textContent) : "");
    const body = document.body ? String(document.body.innerText || "") : "";
    // 三种条目页的容器 id 不同：电影 #content，图书 / 音乐 #wrapper。一律按
    // h1 直接找，不把容器 id 写死。
    const titleEl = document.querySelector('h1 span[property="v:itemreviewed"]')
      || document.querySelector('h1 .title span')
      || document.querySelector('h1 span');
    const yearEl = document.querySelector('h1 .year');
    const ratingEl = document.querySelector('strong[property="v:average"]')
      || document.querySelector('strong.rating_num');
    const infoEl = document.querySelector('#info');
    const introEl = document.querySelector('#link-report-intra span[property="v:summary"]')
      || document.querySelector('#link-report span[property="v:summary"]')
      || document.querySelector('#link-report')
      || document.querySelector('.related-info .indent');
    const tags = [];
    for (const el of document.querySelectorAll('.tags-body a, #db-tags-section a')) {
      const value = txt(el);
      if (value) tags.push(value);
    }
    const comments = [];
    const nodes = document.querySelectorAll(
      '#hot-comments .comment-item, #new_score .comment-item, li.comment-item',
    );
    for (const item of nodes) {
      const authorEl = item.querySelector('.comment-info a');
      const shortEl = item.querySelector('.short, .comment-content');
      const voteEl = item.querySelector('.votes.vote-count, .vote-count');
      const text = txt(shortEl);
      if (text) {
        comments.push({ author: txt(authorEl), text: text, votes: txt(voteEl) });
      }
      if (comments.length >= 8) break;
    }
    const ratingCountEl = document.querySelector(
      '.rating_sum .rating_people span, .rating_sum .pl, #interest_sectl .rating_sum a',
    );
    return {
      final_url: location.href,
      page_title: String(document.title || ""),
      title: txt(titleEl),
      year: txt(yearEl),
      rating: txt(ratingEl),
      rating_count: txt(ratingCountEl),
      info: infoEl ? String(infoEl.innerText || "").replace(/\n{2,}/g, "\n").trim() : "",
      intro: introEl ? String(introEl.innerText || "").replace(/\n{2,}/g, "\n").trim() : "",
      tags: tags,
      hot_comments: comments,
      body_len: body.length,
      blocked: /载入中|正在载入|安全验证|captcha|异常流量/i.test(body + document.title),
      rate_limited: /访问太频繁/.test(body),
      login_required: false,
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    title: r.title,
    year: r.year,
    rating: r.rating,
    rating_count: r.rating_count,
    info: r.info,
    intro: r.intro,
    tags: r.tags,
    hot_comments: r.hot_comments,
    final_url: r.final_url,
    page_title: r.page_title,
    body_len: r.body_len,
    blocked: r.blocked,
    rate_limited: r.rate_limited,
    login_required: r.login_required,
    truncated: false,
    complete: true,
  }));
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({
    error_class: "UPSTREAM_BROKEN", reason: "page_load_failed",
    detail: String((error && error.message) || error),
  }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
)

OUT=$(air_extract_json "$RAW")
if [ -z "$OUT" ]; then
  echo '{"error_class":"UPSTREAM_BROKEN","reason":"bridge_no_json"}'
  exit 1
fi
printf '%s\n' "$OUT"
