#!/bin/bash
# AIR 脉脉（maimai.cn）职言搜索桥（通道 `maimai_search_browser`）：登录态读
# 「职言交流」搜索结果（薪资爆料 / 员工评价类帖子）。
#
#   argv[1]  https://maimai.cn/web/search_center?type=gossip&query=<关键词>&highlight=true
#   stdout   one JSON line:
#     {"results":[{"url","author","preview","likes","comments"}...],
#      "final_url","item_count","login_required","challenge","blocked","complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测（桥 = AIR_BRIDGE_BIN=ego-browser，登录态）：
#   * 站点自己的搜索标签页跳转给出唯一可用的结果路由：
#     `/web/search_center?type=gossip&query=<kw>&highlight=true`（职言交流）；同一
#     路由的 `type=status` / `type=company` / `type=job` 都渲染不出结果列表
#     （body 只有导航），`type=contact` 出的是人脉卡（未实现，不当结果用）。
#   * 结果条目是 `<li class="list-group-item cursor-pointer">`，**没有 href**：点整行
#     由页面自己的 handler 调 `window.open("/web/gossip_detail?gid=…&egid=…")`。
#     所以本脚本不拼 post 地址，而是 instrumentation 一层：临时接管 `window.open`
#     只记录参数（不真开窗，避免把浏览器的页面预算打满），再用真实鼠标坐标点击
#     前 N 条，把「页面自己算出来的详情地址」读回来。取不到地址的条目直接丢弃。
#     这是读页面自身的跳转结果，不改站点请求、不伪造 URL、不绕过任何验证。
#   * N 由 `AIR_MAIMAI_CLICK_LIMIT` 控制（默认 6，限 1..15）：每点一次都是一次
#     页面交互，保守取小。
#   * 未登录：任何 web 页面 302 到 `/platform/login`，脚本如实报 login_required；
#     滑块 / 人机验证报 challenge；风控文案报 blocked，均不尝试绕过。
#
# Use as AIR_BROWSER_CMD_MAIMAI_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_MAIMAI_SEARCH="bash examples/browser_bridge/maimai_search.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_maimai_search_url"}' || exit 2
case "$URL" in
  https://maimai.cn/web/search_center?*|https://www.maimai.cn/web/search_center?*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_maimai_search_url"}'
    exit 2
    ;;
esac

CLICK_LIMIT=$(air_clamp_int "${AIR_MAIMAI_CLICK_LIMIT:-6}" 6 1 15)

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_maimai_search_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const CLICK_LIMIT = $CLICK_LIMIT;
const task = await taskSpace("air maimai search");
// 复用固定命名页：桥的浏览器是常驻的，每次 newPage() 都会新增一页，开满预算后
// Ego 直接拒绝导航（pageBudgetError）。
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 45000 });
  // 结果由页面自己的 XHR 渲染：轮询到有条目 / 出现登录页 / 风控文案 / 20 秒上限。
  let state = { items: 0, login: false, challenge: false, blocked: false };
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(2500);
    state = await page.evaluate(() => {
      const body = document.body ? String(document.body.innerText || "") : "";
      return {
        items: document.querySelectorAll(".list-group-item").length,
        login: /\/platform\/login/.test(location.pathname)
          || /扫码登录|获取验证码|登录\/注册/.test(body.slice(0, 600)),
        challenge: /拖动滑块|向右滑动|安全验证|完成验证|请完成下方验证|人机验证/.test(body.slice(0, 1200)),
        blocked: /访问受限|操作过于频繁|请求异常|环境异常/.test(body.slice(0, 1200)),
      };
    });
    if (state.items > 0 || state.login || state.challenge || state.blocked) break;
  }
  // 接管 window.open：只记录页面自己算出的详情地址，不真开窗。
  await page.evaluate(() => {
    window.__airHops = [];
    window.open = function (u) { window.__airHops.push(String(u || "")); return null; };
  });
  const items = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    return Array.from(document.querySelectorAll(".list-group-item")).map((it) => {
      const authorEl = it.querySelector('.media-body .text-muted span');
      const previewEl = it.querySelector('.m-b-5.font-15 span');
      const countsEl = it.querySelector('.pull-right.text-muted.small');
      const author = norm(authorEl ? authorEl.innerText : "").replace(/^发布者[:：]\s*/, "");
      const counts = norm(countsEl ? countsEl.innerText : "");
      const m = counts.match(/(\d+)\s*赞\s*(\d+)\s*评论/);
      return {
        author,
        preview: norm(previewEl ? previewEl.innerText : ""),
        likes: m ? m[1] : "",
        comments: m ? m[2] : "",
        counts_raw: counts,
      };
    });
  });
  const results = [];
  const total = Math.min(items.length, CLICK_LIMIT);
  for (let i = 0; i < total; i++) {
    const box = await page.evaluate((idx) => {
      const it = document.querySelectorAll(".list-group-item")[idx];
      if (!it) return null;
      it.scrollIntoView({ block: "center" });
      const r = it.getBoundingClientRect();
      if (!r || r.width === 0 || r.height === 0) return null;
      return { x: r.left + r.width / 2, y: r.top + Math.min(r.height / 2, 20) };
    }, i);
    if (!box) continue;
    await page.cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: box.x, y: box.y, button: "left", clickCount: 1 });
    await page.cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: box.x, y: box.y, button: "left", clickCount: 1 });
    await page.waitForTimeout(600);
    const hops = await page.evaluate(() => {
      const v = window.__airHops.slice();
      window.__airHops.length = 0;
      return v;
    });
    const url = hops.find((u) => /gossip_detail|gossip-detail/.test(u)) || "";
    if (!url) continue;  // 拿不到页面给的真实地址：丢弃，不拼路径
    results.push(Object.assign({ url }, items[i]));
  }
  const r = await page.evaluate(() => {
    const body = document.body ? String(document.body.innerText || "") : "";
    return { final_url: location.href, body_len: body.length };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    results,
    final_url: r.final_url,
    body_len: r.body_len,
    item_count: items.length,
    login_required: !!state.login,
    challenge: !!state.challenge,
    blocked: !!state.blocked,
    truncated: items.length > total,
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
