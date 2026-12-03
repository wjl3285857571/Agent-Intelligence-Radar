#!/bin/bash
# AIR BOSS 直聘 search bridge (channel `boss_search_browser`): read the job list a
# logged-in search page fetches for itself.
#
#   argv[1]  https://www.zhipin.com/web/geek/job?query=<关键词>&city=<城市码>
#   stdout   one JSON line:
#     {"results":[{"title","url","company","salary","location","tags"}...],
#      "final_url","source":"joblist.json|dom","login_required":false,
#      "challenge":false,"blocked":false,"truncated":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 取数方式（interception-first）：先开 CDP Network，再正常导航到搜索页，页面
# 自己发出的 /wapi/zpgeek/search/joblist.json 响应被读回并归一成结果行；读不到
# 响应才退回读渲染后的职位卡 DOM。不修改请求、不重放请求、不读 cookie、不解
# 验证码、不代登。
#
# 2026-12-04 实测（游客态）：搜索页 302 到 /web/user/ 登录页，接口只回
# {"code":37,"message":"您的环境存在异常."} —— 未登录拿不到任何职位。脚本如实
# 报 login_required，由上层判 NEED_CREDENTIAL。
#
# 2026-12-04 登录态实测：air login boss 之后读到 joblist.json（api_code=0），
# 结果行的 url 用 encryptJobId 拼（securityId 拼进详情 URL 会被 302 回首页）。
#
# 薪资只透传接口/页面上原样出现的文本（如 15-25K·13薪）；拿不到就留空，
# 由上层标 salary_available=false —— 绝不推算。
#
# Use as AIR_BROWSER_CMD_BOSS_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_BOSS_SEARCH="bash examples/browser_bridge/boss_search.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}' || exit 2
case "$URL" in
  https://www.zhipin.com/web/geek/job?*|https://zhipin.com/web/geek/job?*) ;;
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
const task = await taskSpace("air boss search");
const page = task.page("p1");
try {
  const API = "/wapi/zpgeek/search/joblist.json";
  const stale = new Set();
  for (const ev of await page.events()) {
    if (ev.params && ev.params.requestId) stale.add(ev.params.requestId);
  }
  await page.cdp("Network.enable");
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 45000 });
  await page.waitForTimeout(9000);
  const pending = new Map();
  const bodies = [];
  for (const ev of await page.events()) {
    const params = ev.params || {};
    const requestId = params.requestId;
    if (!requestId || stale.has(requestId)) continue;
    if (ev.method === "Network.responseReceived") {
      const resp = params.response || {};
      if (String(resp.url || "").indexOf(API) !== -1) {
        pending.set(requestId, { url: resp.url, status: resp.status });
      }
    } else if (ev.method === "Network.loadingFinished" && pending.has(requestId)) {
      const meta = pending.get(requestId);
      pending.delete(requestId);
      try {
        const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
        const text = res.base64Encoded
          ? Buffer.from(res.body, "base64").toString("utf8")
          : res.body;
        bodies.push({ status: meta.status, body: JSON.parse(text) });
      } catch (e) { /* 读不到响应体就当没拦到，走 DOM 兜底 */ }
    }
  }
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const txt = (el) => (el ? norm(el.innerText) : "");
    const body = document.body ? String(document.body.innerText || "") : "";
    const head = body.slice(0, 1200);
    const path = location.pathname || "";
    const rows = [];
    for (const card of document.querySelectorAll(
      ".job-card-wrapper, .job-list-box .job-card-box, li.job-card-wrapper",
    )) {
      const link = card.querySelector('a[href*="/job_detail/"]');
      const href = link ? link.getAttribute("href") : "";
      let url = "";
      if (href) { try { url = new URL(href, location.origin).href; } catch (e) { url = ""; } }
      rows.push({
        title: txt(card.querySelector(".job-name, .job-title, .job-card-left .job-name")),
        url: url,
        company: txt(card.querySelector(".company-name, .company-name a")),
        salary: txt(card.querySelector(".salary, .job-salary")),
        location: txt(card.querySelector(".job-area, .job-area-wrapper")),
        tags: Array.from(card.querySelectorAll(".tag-list li, .job-card-footer .tag-list li"))
          .map((el) => txt(el)).filter(Boolean),
      });
    }
    return {
      dom_rows: rows.filter((row) => row.url),
      final_url: location.href,
      login_required: /^\/web\/user\//.test(path)
        || /微信扫码 安全登录|验证码登录\/注册|扫码登录/.test(head),
      challenge: /\/passport\/zp\/security\.html|_security_check=/.test(location.href)
        || /请稍候|正在加载中|拖动滑块|向右滑动|安全验证|完成验证/.test(document.title + head),
      blocked: /您的环境存在异常|访问受限|操作过于频繁|请求异常/.test(head),
    };
  });

  // joblist.json → 归一结果行（字段名按 Boss 的接口约定取，缺字段留空，
  // 不猜）。code!=0 表示接口拒绝（风控 / 未登录），不算结果。
  // 注意：norm 在 page.evaluate 里是页面上下文，这里要单独定义一份（Node 侧）。
  const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
  const apiRows = [];
  let apiCode = null;
  for (const item of bodies) {
    const payload = item.body || {};
    if (typeof payload.code === "number") apiCode = payload.code;
    if (payload.code !== 0) continue;
    const list = (payload.zpData && payload.zpData.jobList) || [];
    for (const job of list) {
      // URL 里的 id 是 encryptJobId（形如 350c272b89bca8721HJz3Nm1ElFX）；
      // securityId 是更长的接口凭据，拼进 /job_detail/<id>.html 会 302 回首页
      // （2026-12-04 实测），所以优先 encryptJobId。
      const id = job.encryptJobId || job.securityId || "";
      const city = norm(job.cityName);
      const area = [norm(job.areaDistrict), norm(job.businessDistrict)].filter(Boolean).join("");
      apiRows.push({
        title: norm(job.jobName),
        url: id ? "https://www.zhipin.com/job_detail/" + id + ".html" : "",
        company: norm(job.brandName),
        salary: norm(job.salaryDesc),
        location: city + (area ? "·" + area : ""),
        tags: [norm(job.jobExperience), norm(job.jobDegree)].filter(Boolean),
      });
    }
  }
  const results = (apiRows.length ? apiRows : r.dom_rows).filter((row) => row.url);
  console.log("__AIR_JSON__" + JSON.stringify({
    results: results,
    final_url: r.final_url,
    source: apiRows.length ? "joblist.json" : "dom",
    api_code: apiCode,
    login_required: r.login_required,
    challenge: r.challenge,
    blocked: r.blocked,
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
