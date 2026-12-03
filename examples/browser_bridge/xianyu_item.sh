#!/bin/bash
# AIR 闲鱼（goofish.com）item-detail bridge (channel `xianyu_item_browser`): read one
# product page (title / price / description / seller) from a logged-in browser session.
#
#   argv[1]  https://www.goofish.com/item?id=<id>
#   stdout   one JSON line:
#     {"item_id","title","price","price_text","direct_buy_text","description",
#      "seller":{"nick","labels":[...]},"wanted","views","services":[...],
#      "final_url","login_required":false,"challenge":false,"blocked":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测：
#   * 游客态：从首页取真实 id 打开详情页 →「网络不见了 >ω<」（body 713 字），
#     详情 XHR 在无登录态下失败；顶栏有登录入口（卡 3-C 探路记录）。
#   * 登录态（air login xianyu 之后）：`[class*="item-main-info"]` / `span[class*="desc--"]`
#     / `[class*="item-user-info-nick"]` 全部渲染，价格 `[class*="price--"]` = "0.10"，
#     正文里还有「直接买 ￥1.00」「686人想要」「7949浏览」。
# 脚本只做正常导航与 DOM 读取：不解验证码、不读 cookie、不改请求、不代登。
#
# 价格只透传原样文本：`price` 是价格元素原文（如 "0.10"），`price_text` 是同一信息块里
# 原样出现的「¥ 0.10」，`direct_buy_text` 是「直接买 ￥1.00」原文。拿不到就留空串，
# 由上层标 price_available=false —— 绝不推算、不补区间。
#
# Use as AIR_BROWSER_CMD_XIANYU_ITEM:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_XIANYU_ITEM="bash examples/browser_bridge/xianyu_item.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_xianyu_url"}' || exit 2
case "$URL" in
  https://www.goofish.com/item?*|https://goofish.com/item?*) ;;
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
const task = await taskSpace("air xianyu item");
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 45000 });
  await page.waitForTimeout(7000);
  try {
    await page.waitForSelector('[class*="item-main-info"]', { timeout: 4000 });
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
    const all = (root, sel) => Array.from(root.querySelectorAll(sel))
      .map((el) => txt(el)).filter(Boolean);
    const body = document.body ? String(document.body.innerText || "") : "";
    const head = body.slice(0, 1200);
    const main = document.querySelector('[class*="item-main-info"]');
    const mainText = main ? norm(main.innerText) : "";
    const descEl = document.querySelector('span[class*="desc--"]')
      || document.querySelector('[class*="desc--"]');
    const description = txt(descEl);
    // 标题：<title> 形如「<商品标题>_闲鱼」，去掉站点后缀才是商品标题本身。
    const title = norm(document.title || "").replace(/_闲鱼\$/, "");
    const price = pickIn(document, ['[class*="price--"]']);
    const priceMatch = mainText.match(/¥\s*[\d.,]+/);
    const directMatch = mainText.match(/直接买\s*￥\s*[\d.,]+/);
    const wantedMatch = mainText.match(/(\d+)\s*人想要/);
    const viewsMatch = mainText.match(/(\d+)\s*浏览/);
    const nick = pickIn(document, ['[class*="item-user-info-nick"]']);
    // 卖家信息里的小标签：地区 / 最近来过 / 店龄 / 卖出件数 / 好评率（顺序与页面一致）。
    const labels = all(document, '[class*="item-user-info-label"]');
    // 「服务:包更新 包售后 …」这类承诺在正文里逐行列出；只收「服务:」行的原文。
    const services = body.split("\n").map((line) => norm(line))
      .filter((line) => /^服务[:：]/.test(line));
    const onItemPage = !!main && !!description;
    const loginWall = /\/login\b/.test(location.pathname)
      || /扫码登录|登录后可以更懂你|立即登录/.test(head);
    const challenge = /拖动滑块|向右滑动|安全验证|请完成下方验证/.test(head);
    const blocked = /访问受限|操作过于频繁|请求异常|环境异常|访问被拒绝/.test(head);
    // 游客态实测表现为「网络不见了」错误页（不是登录表单跳转）；已登录态不会出现。
    const networkGone = /网络不见了/.test(head);
    return {
      title, price, price_text: priceMatch ? priceMatch[0] : "",
      direct_buy_text: directMatch ? directMatch[0] : "",
      description,
      seller: { nick, labels },
      wanted: wantedMatch ? wantedMatch[1] : "",
      views: viewsMatch ? viewsMatch[1] : "",
      services,
      final_url: location.href, on_item_page: onItemPage,
      login_required: !!loginWall && !onItemPage,
      network_gone: networkGone,
      challenge, blocked,
    };
  });
  r.truncated = false;
  r.complete = true;
  if (!r.login_required && !r.challenge && !r.blocked && !r.on_item_page) {
    // 没读到商品主体：最常见是未登录（详情 XHR 失败）或商品下架。
    console.log("__AIR_JSON__" + JSON.stringify({
      error_class: "UPSTREAM_BROKEN", reason: "item_page_not_rendered",
      detail: "navigated to " + r.final_url + " without item-main-info/desc",
      network_gone: r.network_gone,
    }));
  } else {
    console.log("__AIR_JSON__" + JSON.stringify(r));
  }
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
