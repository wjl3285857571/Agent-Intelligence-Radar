#!/bin/bash
# AIR 脉脉（maimai.cn）职言详情桥（通道 `maimai_post_browser`）：登录态读单条
# 职言的正文 / 作者脱敏信息 / 时间 / 圈子可见性。
#
#   argv[1]  https://maimai.cn/web/gossip_detail?gid=<id>&egid=<hash>
#            （页面会 302 到 /community/gossip-detail/<id>?gid=…&egid=…）
#   stdout   one JSON line:
#     {"author","published_at","circle","topics":[...],"body","body_len",
#      "metrics_raw","final_url","login_required","challenge","blocked","complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测（桥 = AIR_BRIDGE_BIN=ego-browser，登录态）：
#   * 详情路由两种写法都在 DOM 上出现：`/web/gossip_detail?gid=&egid=` 与
#     `/community/gossip-detail/<gid>?gid=&egid=`；**只有带 egid 的地址渲染正文**
#     （只带 gid 时 `GossipDetailContent` 不出现，实测）。
#   * 页面带 `data-sentry-component` 稳定锚点：
#     `[data-sentry-component="GossipDetailContent"]`（帖子块）/
#     `"UserHeader"`（作者区）/ `"GossipHeader"`。
#     作者名取 UserHeader 里 `.text-foreground`，时间取 `.text-xs.text-muted-foreground`
#     （页面只给 MM-DD，不补年份）；正文取块内第一个
#     `[class*="line-clamp-none"][class*="whitespace-pre-wrap"]`。
#   * 帖子块首行是圈子可见性说明（如「来自 腾讯同事圈·前同事，作者已设置圈外可见」），
#     话题标签在块内 `[data-sentry-component="Topics"]`。
#   * 互动区那排数字（实测「6 2 32 7」）没有 aria / title 标注，无法可靠映射成
#     赞 / 评论 / 其它，所以只透传 `metrics_raw` 原样文本，不猜。
#   * 未登录 / 滑块 / 风控文案一律如实上报（login_required / challenge / blocked），
#     不尝试绕过。
#
# Use as AIR_BROWSER_CMD_MAIMAI_POST:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_MAIMAI_POST="bash examples/browser_bridge/maimai_post.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_maimai_post_url"}' || exit 2
case "$URL" in
  https://maimai.cn/web/gossip_detail?*|https://www.maimai.cn/web/gossip_detail?*) ;;
  https://maimai.cn/community/gossip-detail/*|https://www.maimai.cn/community/gossip-detail/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_maimai_post_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_maimai_post_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air maimai post");
// 复用固定命名页（桥常驻，newPage 会吃页面预算）。
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 45000 });
  let ready = false;
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(2500);
    ready = await page.evaluate(() =>
      !!document.querySelector('[data-sentry-component="GossipDetailContent"]'));
    if (ready) break;
  }
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const cut = (s, n) => norm(s).slice(0, n);
    const body = document.body ? String(document.body.innerText || "") : "";
    const root = document.querySelector('[data-sentry-component="GossipDetailContent"]');
    const user = document.querySelector('[data-sentry-component="UserHeader"]');
    if (!root) {
      return {
        final_url: location.href,
        found: false,
        body_len: body.length,
        login_required: /\/platform\/login/.test(location.pathname)
          || /扫码登录|获取验证码|登录\/注册/.test(body.slice(0, 600)),
        challenge: /拖动滑块|向右滑动|安全验证|完成验证|请完成下方验证|人机验证/.test(body.slice(0, 1200)),
        blocked: /访问受限|操作过于频繁|请求异常|环境异常/.test(body.slice(0, 1200)),
      };
    }
    const authorEl = user ? user.querySelector('.text-foreground') : null;
    const timeEl = user ? user.querySelector('.text-xs.text-muted-foreground') : null;
    const bodyEl = root.querySelector('[class*="line-clamp-none"][class*="whitespace-pre-wrap"]');
    const circleEl = root.querySelector('.mb-2.rounded-sm.bg-muted');
    const topicEl = root.querySelector('[data-sentry-component="Topics"]');
    const metricsEl = root.querySelector('.flex.items-center.justify-between');
    // 话题标签：Topics 块里每个 TopicItem 的文本。
    const topics = topicEl
      ? Array.from(topicEl.querySelectorAll('[data-sentry-component="TopicItem"]'))
          .map((el) => norm(el.innerText)).filter(Boolean)
      : [];
    const bodyText = bodyEl ? norm(bodyEl.innerText) : "";
    return {
      final_url: location.href,
      found: true,
      author: authorEl ? cut(authorEl.innerText, 80) : "",
      published_at: timeEl ? cut(timeEl.innerText, 40) : "",
      circle: circleEl ? cut(circleEl.innerText, 160) : "",
      topics,
      body: bodyText,
      body_len: bodyText.length,
      metrics_raw: metricsEl ? cut(metricsEl.innerText, 60) : "",
      login_required: false,
      challenge: /拖动滑块|向右滑动|安全验证|完成验证|请完成下方验证|人机验证/.test(body.slice(0, 1200)),
      blocked: /访问受限|操作过于频繁|请求异常|环境异常/.test(body.slice(0, 1200)),
    };
  });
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
