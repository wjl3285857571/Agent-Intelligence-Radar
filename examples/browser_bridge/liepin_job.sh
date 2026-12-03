#!/bin/bash
# AIR 猎聘职位详情桥（通道 `liepin_job_browser`）：游客态读一条 JD。
#
#   argv[1]  https://www.liepin.com/job/<id>.shtml
#   stdout   one JSON line:
#     {"title","salary","properties","company","company_url","recruiter",
#      "welfare":[],"description","job_status":"open|paused|closed","final_url",
#      "challenge":false,"blocked":false,"login_required":false,
#      "truncated":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测：游客态（不登录）详情页正文 dd[data-selector="job-intro-content"]
# 完整可读；「该职位已暂停招聘」的页面只有推荐职位卡片，没有 JD —— 如实报
# job_status=paused，上层判 EMPTY_RESULT，绝不拿推荐卡冒充正文。
#
# 薪资只透传页面原样文本（如 "13-24k·15薪"）；取不到就留空，上层标
# salary_available=false。不读 cookie、不解验证码、不代登。
#
# Use as AIR_BROWSER_CMD_LIEPIN_JOB:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_LIEPIN_JOB="bash examples/browser_bridge/liepin_job.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_liepin_url"}' || exit 2
case "$URL" in
  https://www.liepin.com/job/[0-9]*.shtml|https://liepin.com/job/[0-9]*.shtml) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_liepin_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_liepin_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const TARGET = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air liepin job");
// 复用固定命名页：桥的浏览器是常驻的，每次 newPage() 都会新增一页，
// 开满预算（实测 8 页）后 Ego 直接拒绝导航（pageBudgetError）。
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 40000 });
  // 等到「JD 正文节点出现」或「页面明说暂停/下线」为止（最多 25 秒）：
  // 标题先渲染、正文后到是常态，只等标题会把「正文还没到」误判成空正文。
  for (let i = 0; i < 10; i++) {
    await page.waitForTimeout(2500);
    const ready = await page.evaluate(() => {
      const body = document.body ? String(document.body.innerText || "") : "";
      return !!document.querySelector('.job-intro-container dd[data-selector="job-intro-content"]')
        || /已暂停招聘|已下线|已停止招聘/.test(body)
        // 登录落地页（wow.liepin.com）不会再有 JD 节点，别白等满 25 秒
        || /^wow\.liepin\.com$/.test(location.hostname);
    });
    if (ready) break;
  }
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const txt = (el) => (el ? norm(el.textContent) : "");
    const body = document.body ? String(document.body.innerText || "") : "";
    const main = document.querySelector('.job-apply-container');
    const recruiterBox = document.querySelector('.recruiter-container');
    const descEl = document.querySelector('.job-intro-container dd[data-selector="job-intro-content"]');
    const companyEl = (recruiterBox || main || document)
      .querySelector('a[href*="/company/"]');
    const recruiterEl = recruiterBox
      ? recruiterBox.querySelector('.name-box .name')
      : document.querySelector('.recruiter-container .name-box .name');
    const welfare = [];
    for (const el of document.querySelectorAll('.job-apply-container-desc .labels span, .job-intro-container + .labels span')) {
      const value = txt(el);
      if (value) welfare.push(value);
    }
    return {
      title: main ? txt(main.querySelector('.name-box .job-title, .name-box .name .job-title')) : "",
      salary: main ? txt(main.querySelector('.name-box .salary')) : "",
      properties: main ? txt(main.querySelector('.job-properties')) : "",
      company: txt(companyEl),
      company_url: companyEl ? String(companyEl.getAttribute('href') || "") : "",
      recruiter: txt(recruiterEl),
      welfare: welfare,
      description: descEl ? String(descEl.innerText || "").replace(/\n{3,}/g, "\n\n").trim() : "",
      final_url: location.href,
      page_title: String(document.title || ""),
      body_len: body.length,
      paused: /已暂停招聘|已下线|已停止招聘/.test(body) && !descEl,
      // 游客配额用完后，职位详情统一重定向到 wow.liepin.com 的 /t<id>/ 登录落地页
      // （2026-12-04 实测）。这不是「空正文」，是登录墙 —— 上层判 NEED_CREDENTIAL。
      login_redirect: /^(wow\.)?liepin\.com$/.test(location.hostname)
        && /^\/t\d+\//.test(location.pathname),
      challenge: /滑动|拖动|安全验证|captcha|人机验证/i.test(body + document.title),
      blocked: /访问受限|操作过于频繁|请求异常/i.test(body),
      login_required: false,
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    title: r.title,
    salary: r.salary,
    properties: r.properties,
    company: r.company,
    company_url: r.company_url,
    recruiter: r.recruiter,
    welfare: r.welfare,
    description: r.description,
    job_status: r.paused ? "paused" : "open",
    login_redirect: r.login_redirect,
    final_url: r.final_url,
    page_title: r.page_title,
    body_len: r.body_len,
    challenge: r.challenge,
    blocked: r.blocked,
    login_required: r.login_required || r.login_redirect,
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
