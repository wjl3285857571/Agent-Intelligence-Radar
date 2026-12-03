#!/bin/bash
# AIR 猎聘搜索桥（通道 `liepin_search_browser`）：游客态读职位列表。
#
#   argv[1]  https://www.liepin.com/zhaopin/?key=<关键词>[&city=<城市>]
#   stdout   one JSON line:
#     {"results":[{"title","url","salary","location","experience","education",
#      "company","tags":[]}...],"final_url","body_len","challenge":false,
#     "blocked":false,"login_required":false,"truncated":false,"complete":true}
#   or       {"error_class":"...","reason":"..."}
#
# 2026-12-04 实测：纯 HTTP 拿到的只是 JS 外壳（0 条职位）；页面自己的搜索接口
# 对无会话请求回 400 + WAF 页。浏览器游客态正常渲染职位卡（实测 21 条），
# 本脚本只读渲染后的 DOM，不重放接口、不读 cookie、不解验证码、不代登。
#
# 职位卡标题/城市/薪资/经验/学历都从卡片自身的文本里取：薪资用原样匹配
# （如 13-24k·15薪），取不到留空，由上层标 salary_available=false。
#
# Use as AIR_BROWSER_CMD_LIEPIN_SEARCH:
#   export AIR_BRIDGE_BIN=ego-browser
#   export AIR_BROWSER_CMD_LIEPIN_SEARCH="bash examples/browser_bridge/liepin_search.sh"
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}' || exit 2
case "$URL" in
  https://www.liepin.com/zhaopin/?*|https://liepin.com/zhaopin/?*) ;;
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
const task = await taskSpace("air liepin search");
// 复用固定命名页：桥的浏览器是常驻的，每次 newPage() 都会新增一页，
// 开满预算（实测 8 页）后 Ego 直接拒绝导航（pageBudgetError）。
const page = task.page("p1");
try {
  await page.goto(TARGET, { waitUntil: "domcontentloaded", timeout: 40000 });
  for (let i = 0; i < 10; i++) {
    await page.waitForTimeout(2500);
    const count = await page.evaluate(
      () => document.querySelectorAll('a[data-nick="job-detail-job-info"]').length,
    );
    if (count >= 3) break;
  }
  // 再滚两屏：懒加载的卡片才进来（每张卡的数据都在页面自己的 DOM 里）。
  for (let i = 0; i < 2; i++) {
    await page.evaluate(
      () => window.scrollBy(0, Math.max(900, window.innerHeight * 2)),
    );
    await page.waitForTimeout(1800);
  }
  const r = await page.evaluate(() => {
    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const SALARY = /\d+(?:\.\d+)?-\d+(?:\.\d+)?\s*[kK万](?:·\d+薪)?/;
    const EXP = /(应届生|在校生|经验不限|\d+年以下|\d+-\d+年|\d+年以上|\d+年)/;
    const EDU = /(博士后|博士|硕士|统招本科|本科|大专|中专|高中|学历不限)/;
    const rows = [];
    const seen = new Set();
    for (const card of document.querySelectorAll('.jobCardPcContainer')) {
      const link = card.querySelector('a[data-nick="job-detail-job-info"]');
      if (!link) continue;
      const href = String(link.getAttribute('href') || "");
      if (!href || seen.has(href)) continue;
      seen.add(href);
      const text = norm(card.innerText);
      const bracket = text.match(/【\s*([^】]+?)\s*】/);
      // 卡片的 title 属性带了「招聘」前缀（如 title="招聘会计8K双休"），正文是干净的；
      // 优先取正文文本，没有正文才退回属性值。
      const titleNode = link.querySelector('[title]');
      const titleText = norm(titleNode ? titleNode.textContent : '');
      const salary = text.match(SALARY);
      const exp = text.match(EXP);
      const edu = text.match(EDU);
      const companyEl = card.querySelector('.companyName, [data-nick="job-detail-company-info"] span');
      const tags = [];
      for (const el of card.querySelectorAll('[data-nick="job-detail-company-info"] span')) {
        const value = norm(el.textContent);
        if (value && value !== norm(companyEl && companyEl.textContent)) tags.push(value);
      }
      rows.push({
        title: titleText || norm(titleNode ? titleNode.getAttribute('title') : ''),
        url: href,
        salary: salary ? salary[0].replace(/\s+/g, '') : '',
        location: bracket ? bracket[1] : '',
        experience: exp ? exp[1] : '',
        education: edu ? edu[1] : '',
        company: norm(companyEl && companyEl.textContent),
        tags: tags.slice(0, 4),
      });
      if (rows.length >= 40) break;
    }
    const body = document.body ? String(document.body.innerText || "") : "";
    return {
      results: rows.filter((row) => row.title && row.url),
      final_url: location.href,
      body_len: body.length,
      challenge: /滑动|拖动|安全验证|captcha|人机验证/i.test(body + document.title),
      blocked: /访问受限|操作过于频繁|请求异常|环境存在异常/i.test(body),
      login_redirect: /^(wow\.)?liepin\.com$/.test(location.hostname)
        && /^\/t\d+\//.test(location.pathname),
      login_required: false,
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    results: r.results,
    final_url: r.final_url,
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
