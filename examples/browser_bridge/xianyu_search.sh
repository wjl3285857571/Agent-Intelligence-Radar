#!/bin/bash
# AIR 闲鱼（goofish.com）search bridge (channel `xianyu_search_browser`): read the
# product cards of one search page from a logged-in browser session.
#
#   argv[1]  https://www.goofish.com/search?q=<关键词>
#   stdout   one JSON line:
#     {"results":[{"url","title","price","price_text","wanted","seller","seller_rating"}],
#      "final_url","login_required":false,"challenge":false,"blocked":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测：
#   * 游客态：body 只有筛选条 +「加载中...」，`[class*="feeds-item-wrap"]` 一个都没有
#     —— 结果由登录态下的 XHR 渲染，游客拿不到（卡 3-C 探路记录）。
#   * 登录态（air login xianyu 之后实测）：同一 URL 渲染 30 张商品卡，
#     标题 / 价格 / 想要人数 / 地区 + 信誉标签都在 DOM 里。
# 所以本通道要求登录态；未登录如实报 login_required，上层判 NEED_CREDENTIAL。
# 脚本只做正常导航与 DOM 读取：不解验证码、不读 cookie、不改请求、不代登。
#
# 价格只透传页面上原样出现的文本（sign / number / decimal 三个元素的原样拼接，
# 如「¥1.10」）；页面上没有就回空串，由上层标 price_available=false —— 绝不推算。
#
# Use as AIR_BROWSER_CMD_XIANYU_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_XIANYU_SEARCH="bash examples/browser_bridge/xianyu_search.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_xianyu_url"}' || exit 2
case "$URL" in
  https://www.goofish.com/search?*|https://goofish.com/search?*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_xianyu_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_xianyu_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air xianyu search");
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 45000 });
  // 商品卡由登录态 XHR 渲染：固定等 8 秒，再多给「加载中」一个短补等窗口。
  await page.waitForTimeout(8000);
  try {
    await page.waitForSelector('[class*="feeds-item-wrap"]', { timeout: 4000 });
  } catch (e) {}
  await page.waitForTimeout(500);
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const txt = (el) => (el ? norm(el.innerText) : "");
    const pickIn = (root, sels) => {
      for (const sel of sels) {
        const el = root.querySelector(sel);
        const v = txt(el);
        if (v) return v;
      }
      return "";
    };
    const body = document.body ? String(document.body.innerText || "") : "";
    const head = body.slice(0, 1200);
    const cards = Array.from(document.querySelectorAll('[class*="feeds-item-wrap"]'));
    const results = cards.map((card) => {
      const a = card.matches('a[href*="item?id="]')
        ? card : card.querySelector('a[href*="item?id="]');
      // 价格由 sign / number / decimal 三段渲染（¥ / 1 / .10）。原样拼接，不换算。
      const priceParts = ["sign", "number", "decimal"].map((part) => {
        const el = card.querySelector('[class*="' + part + '"]');
        return el ? norm(el.innerText) : "";
      });
      const priceText = (priceParts[0] + priceParts[1] + priceParts[2]).trim();
      const cardText = txt(card);
      const wantedMatch = cardText.match(/(\d+)\s*人想要/);
      const sellerBlock = pickIn(card, ['[class*="row4-wrap-seller"]', '[class*="seller-text"]']);
      return {
        url: a ? String(a.getAttribute("href") || "") : "",
        title: pickIn(card, ['[class*="main-title"]', '[class*="row1-wrap-title"]']),
        price: priceText,
        // 页面里同块还带「累计降价N%」「N人想要」；原样给出来，由上层各自取用。
        price_block: pickIn(card, ['[class*="row3-wrap-price"]', '[class*="price-wrap"]']),
        wanted: wantedMatch ? wantedMatch[1] : "",
        seller_block: sellerBlock,
      };
    }).filter((row) => row.url || row.title);
    const loginRequired = results.length === 0
      && /加载中|立即登录|登录后可以更懂你|扫码登录/.test(head);
    const challenge = /拖动滑块|向右滑动|安全验证|完成验证|请完成下方验证/.test(head);
    const blocked = /访问受限|操作过于频繁|请求异常|环境异常/.test(head);
    return {
      results, final_url: location.href, card_count: cards.length,
      login_required: loginRequired, challenge, blocked,
    };
  });
  r.truncated = false;
  r.complete = true;
  console.log("__AIR_JSON__" + JSON.stringify(r));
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
