#!/bin/bash
# AIR BOSS 直聘 job-detail bridge (channel `boss_job_browser`): read one JD from a
# logged-in browser session.
#
#   argv[1]  https://www.zhipin.com/job_detail/<security-id>.html
#   stdout   one JSON line:
#     {"title","company","salary","location","tags":[...],"text","final_url",
#      "login_required":false,"challenge":false,"blocked":false,
#      "truncated":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测（游客态）：JS 挑战页（/web/passport/zp/security.html）能自己过，
# 但过完立刻 302 到 /web/user/ 登录页 —— 详情页对游客是登录墙。脚本只做正常
# 导航与 DOM 读取：不解验证码、不读 cookie、不改请求、不代登。会话由桥自己的
# 浏览器 profile 提供（air login boss）。
#
# 2026-12-04 登录态实测：air login boss 之后同一条命令取到 title/company/salary/
# location/正文。被重定向回首页时（职位下架 / id 不对）报 job_page_not_found，
# 不吐首页卡片上的字段。
#
# 薪资只透传页面上原样出现的文本（如 15-25K·13薪）；页面上没有就回空串，
# 由上层标 salary_available=false —— 绝不推算。
#
# Use as AIR_BROWSER_CMD_BOSS_JOB / AIR_BROWSER_CMD_BOSS_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_BOSS_JOB="bash examples/browser_bridge/boss_job.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_boss_url"}' || exit 2
case "$URL" in
  https://www.zhipin.com/job_detail/*.html|https://zhipin.com/job_detail/*.html) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_boss_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_boss_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air boss job");
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 45000 });
  await page.waitForTimeout(6000);
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const txt = (el) => (el ? norm(el.innerText) : "");
    const pick = (sels) => {
      for (const sel of sels) {
        const el = document.querySelector(sel);
        const v = txt(el);
        if (v) return v;
      }
      return "";
    };
    const body = document.body ? String(document.body.innerText || "") : "";
    const head = body.slice(0, 1200);
    const path = location.pathname || "";
    // 只有真的停在 /job_detail/ 页上才算读到 JD。被 302 回首页时页面里也有
    // 一堆 .salary / .company-name（首页职位卡），不设这道闸会把首页的卡片
    // 当成这条 JD 的字段（2026-12-04 实测踩到）。
    const onJobPage = /^\/job_detail\/[^/]+\.html/.test(path);
    const loginWall = /^\/web\/user\//.test(path)
      || /微信扫码 安全登录|验证码登录\/注册|扫码登录/.test(head);
    const challenge = /\/passport\/zp\/security\.html|_security_check=/.test(location.href)
      || /请稍候|正在加载中|拖动滑块|向右滑动|安全验证|完成验证/.test(document.title + head);
    const blocked = /您的环境存在异常|访问受限|操作过于频繁|请求异常/.test(head);
    const title = pick([
      ".job-banner .info-primary .name h1", ".job-banner .name h1",
      ".job-primary .name", "h1.name", ".name h1",
    ]);
    const salary = pick([
      ".job-banner .info-primary .salary", ".job-banner .salary",
      "span.salary", ".job-primary .salary", ".salary",
    ]);
    // 品牌名在右侧栏 .sider-company 里（第一行是「公司基本信息」标签）。
    let company = "";
    const sider = document.querySelector(".sider-company");
    if (sider) {
      company = String(sider.innerText || "").split("\n")
        .map((line) => norm(line))
        .filter((line) => line && line !== "公司基本信息" && !/^查看全部职位/.test(line))[0] || "";
    }
    if (!company) {
      company = pick([".job-banner .company-info .company-name", "h3.company-name"]);
    }
    const location_ = pick([
      ".job-banner .info-primary .text-city", ".job-primary .text-city",
      ".job-banner .location-address", ".job-banner .info-primary .location",
    ]);
    const tags = Array.from(document.querySelectorAll(
      ".job-keyword-list li, .job-banner .info-primary .tag-list li, " +
      ".job-banner .tag-list li, .job-primary .tag-list li",
    )).map((el) => txt(el)).filter(Boolean);
    const desc = pick([
      ".job-sec-text", ".job-detail-section .job-sec-text",
      ".job-sec .text", ".job-detail .text", ".job-sec",
    ]);
    return {
      title, salary, company, location: location_, tags, text: desc,
      final_url: location.href,
      on_job_page: onJobPage,
      login_required: loginWall,
      challenge: challenge,
      blocked: blocked,
    };
  });
  r.truncated = false;
  r.complete = true;
  if (!r.login_required && !r.challenge && !r.blocked && !r.on_job_page) {
    // 没停在职位详情页（最常见：302 回首页 / 职位下架）—— 报错，不吐半真字段。
    console.log("__AIR_JSON__" + JSON.stringify({
      error_class: "UPSTREAM_BROKEN", reason: "job_page_not_found",
      detail: "navigated to " + r.final_url + " instead of a /job_detail/ page",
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
