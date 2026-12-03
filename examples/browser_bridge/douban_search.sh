#!/bin/bash
# AIR 豆瓣搜索桥（通道 `douban_search_browser`）：游客态读站内「相关书影音」结果。
#
#   argv[1]  https://www.douban.com/search?q=<关键词>
#   stdout   one JSON line:
#     {"results":[{"type":"[电影]","title","href","rating","rating_count","subtitle"}...],
#      "final_url","body_len","rate_limited":false,"blocked":false,
#      "login_required":false,"truncated":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 为什么不用 search.douban.com：2026-12-04 实测游客态固定返回
# 「搜索访问太频繁。」（限流墙）；movie.douban.com/j/subject_suggest 恒返回 []；
# j/new_search_subjects 的 keyword 被忽略。www.douban.com/search 游客可读，
# 返回带原样评分与评价人数的书影音卡片，是本平台的搜索入口。
#
# 卡片上的 href 是 doubanapp dispatch 形式（?uri=/movie/<id>），条目 ID 与类型
# 都从 uri 里取；取不出来的卡片直接丢弃，绝不拼一个猜的条目地址。
#
# Use as AIR_BROWSER_CMD_DOUBAN_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_DOUBAN_SEARCH="bash examples/browser_bridge/douban_search.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}' || exit 2
case "$URL" in
  https://www.douban.com/search?*|https://douban.com/search?*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}'
    exit 2
    ;;
esac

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
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air douban search");
// 复用固定命名页：桥的浏览器是常驻的，每次 newPage() 都会新增一页，
// 开满预算（实测 8 页）后 Ego 直接拒绝导航（pageBudgetError）。
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 40000 });
  // 结果卡片由页面自己渲染：轮询到有卡片 / 出现限流提示 / 20 秒上限。
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(2500);
    const state = await page.evaluate(() => {
      const body = document.body ? String(document.body.innerText || "") : "";
      return {
        cards: document.querySelectorAll('.DouWeb-SR-subject-card').length,
        limited: /访问太频繁/.test(body),
        subject_links: document.querySelectorAll('a[href*="/subject/"]').length,
      };
    });
    if (state.cards > 0 || state.limited) break;
  }
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const txt = (el) => (el ? norm(el.textContent) : "");
    const body = document.body ? String(document.body.innerText || "") : "";
    const rows = [];
    for (const card of document.querySelectorAll('.DouWeb-SR-subject-card')) {
      const nameEl = card.querySelector('a.DouWeb-SR-subject-info-name');
      rows.push({
        type: txt(card.querySelector('.DouWeb-SR-subject-info-type-name')),
        title: txt(nameEl),
        href: nameEl ? String(nameEl.getAttribute('href') || "") : "",
        rating: txt(card.querySelector('.frc-rating-num')),
        rating_count: txt(card.querySelector('.DouWeb-SR-subject-info-rating-count')),
        subtitle: txt(card.querySelector('.DouWeb-SR-subject-info-subtitle')),
      });
    }
    return {
      results: rows.filter((row) => row.title),
      final_url: location.href,
      body_len: body.length,
      rate_limited: /访问太频繁/.test(body),
      blocked: /安全验证|captcha|异常流量/i.test(body + document.title),
      login_required: false,
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    results: r.results,
    final_url: r.final_url,
    body_len: r.body_len,
    rate_limited: r.rate_limited,
    blocked: r.blocked,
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
