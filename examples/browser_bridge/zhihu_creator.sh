#!/bin/bash
# AIR Zhihu creator bridge: the *guest-visible* people page in Ego Lite
# (channel `zhihu_creator`, the only channel of `fetch_zhihu_creator`).
# Contract (same as zhihu_guest.sh):
#
#   argv[1]  answers list URL (https://www.zhihu.com/people/<token>/answers) —
#            the ONLY real navigation. The AIR side normalises ids/URLs to it.
#   stdout   one JSON line:
#     {"kind":"creator","token":"..","url":..,
#      "creator":{"name","headline","answer_count","articles_count","follower_count"},
#      "items":[{"kind","id","title","excerpt","url","vote","comment_count","created_at"}],
#      "item_count":N,"total":N,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Why: the answers tab asks www.zhihu.com/api/v4/members/<token>/answers?… and
# renders the result. CDP `Network.enable` is on before navigation, so that
# response is read back with `getResponseBody` (read-only: nothing is modified
# or re-issued); `paging.totals` is the platform's own answer count. Scrolling
# makes the page ask for the next page itself. Zero captured responses with a
# login wall is NEED_CREDENTIAL (zhihu gates some profiles), otherwise
# UPSTREAM_BROKEN — never an empty list dressed up as "this creator wrote
# nothing".
# No login is performed, no cookie value is read, no challenge is solved.
# Scroll rounds (1..4) come from AIR_ZHIHU_CREATOR_PAGES.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
SCROLLS=$(air_clamp_int "$AIR_ZHIHU_CREATOR_PAGES" 2 1 4)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_creator_url"}' || exit 2
case "$URL" in
  https://www.zhihu.com/people/[A-Za-z0-9_-]*|https://zhihu.com/people/[A-Za-z0-9_-]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_creator_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_creator_url"}'
  exit 2
}
air_input_write "$DIR" scrolls "$SCROLLS" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_creator_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const SCROLLS = Number(fs.readFileSync("$DIR/scrolls", "utf8")) || 2;
const task = await taskSpace("air zhihu creator");
const page = await task.newPage();
try {
  const TARGET = /\/api\/v4\/members\/[^\/]+\/answers/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  const seen = new Map();
  const items = new Map();
  let total = null;
  let captured = 0;
  let wall = false;
  const stripTags = (html) => String(html || "")
    .replace(/<br\s*\/?>/gi, " ").replace(/<[^>]+>/g, "");
  const clean = (html) => stripTags(html)
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&#39;/g, String.fromCharCode(39))
    .replace(/[\u200b\u200c\u200d\ufeff]/g, "")
    .replace(/\s+/g, " ").trim();
  const toIso = (value) => {
    const n = Number(value);
    if (!isFinite(n) || n <= 0) return null;
    return new Date(n * 1000).toISOString().replace(".000Z", "Z");
  };
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const u = (p.response && p.response.url) || "";
      const status = (p.response && p.response.status) || 0;
      if (ev.method === "Network.responseReceived" && TARGET.test(u)) {
        seen.set(p.requestId, { u, status });
      } else if (ev.method === "Network.loadingFinished" && seen.has(p.requestId)) {
        const rec = seen.get(p.requestId);
        seen.delete(p.requestId);
        captured += 1;
        if (rec.status === 401 || rec.status === 403) wall = true;
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: p.requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          const payload = JSON.parse(raw);
          if (payload && payload.error && /login|401|403/i.test(JSON.stringify(payload.error))) wall = true;
          const paging = payload.paging || {};
          if (typeof paging.totals === "number") total = paging.totals;
          const rows = Array.isArray(payload.data) ? payload.data : [];
          for (const row of rows) {
            const id = String(row.id || "");
            if (!id || items.has(id)) continue;
            const question = row.question || {};
            const qid = String(question.id || "");
            items.set(id, {
              kind: "answer",
              id: id,
              title: clean(question.title),
              excerpt: clean(row.excerpt),
              url: qid ? "https://www.zhihu.com/question/" + qid + "/answer/" + id
                       : "https://www.zhihu.com/answer/" + id,
              vote: typeof row.voteup_count === "number" ? row.voteup_count : null,
              comment_count: typeof row.comment_count === "number" ? row.comment_count : null,
              created_at: toIso(row.created_time),
            });
          }
        } catch (e) {}
      }
    }
  };
  for (let i = 0; i < 5; i++) {
    await page.waitForTimeout(2500);
    await drain();
    if (captured) break;
  }
  for (let i = 0; i < SCROLLS; i++) {
    await page.evaluate(() => window.scrollBy(0, Math.max(900, window.innerHeight * 2)));
    await page.waitForTimeout(2200);
    await drain();
  }
  await page.waitForTimeout(800);
  await drain();
  try { await page.cdp("Network.disable"); } catch (e) {}
  const dom = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const nameEl = document.querySelector(".ProfileHeader-name");
    const headlineEl = document.querySelector(".ProfileHeader-headline, .ProfileHeader-infoItem");
    const count = (label) => {
      const m = body.match(new RegExp(label + "\\s*([0-9.]+)\\s*(万|亿)?"));
      if (!m) return null;
      const n = Number(m[1]);
      if (!isFinite(n)) return null;
      return Math.round(n * (m[2] === "亿" ? 1e8 : m[2] === "万" ? 1e4 : 1));
    };
    return {
      final_url: location.href,
      name: nameEl ? String(nameEl.textContent || "").trim() : "",
      headline: headlineEl ? String(headlineEl.textContent || "").trim() : "",
      answer_count: count("回答"),
      articles_count: count("文章"),
      follower_count: count("关注者"),
      body_len: body.length,
      login_wall: !nameEl && /登录知乎|扫码登录|账号登录|注册知乎/.test(body + document.title),
      risk: /安全验证|异常流量|captcha/i.test(body + document.title),
    };
  });
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  const rows = [...items.values()];
  const token = ((URL.match(/\/people\/([^\/?#]+)/) || [])[1]) || "";
  if (!rows.length) {
    if (wall || dom.login_wall) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: dom.final_url, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_profile_response_captured",
             final_url: dom.final_url, body_len: dom.body_len, blocked: dom.risk });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "creator_has_no_visible_answers",
             final_url: dom.final_url, captured: captured });
    }
  } else {
    emit({
      kind: "creator",
      token: token,
      url: dom.final_url,
      creator: {
        name: dom.name,
        headline: dom.headline,
        answer_count: dom.answer_count,
        articles_count: dom.articles_count,
        follower_count: dom.follower_count,
      },
      items: rows,
      item_count: rows.length,
      total: total,
      login_required: false, blocked: false,
      truncated: false, complete: true, captured: captured,
    });
  }
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({
    error_class: "UPSTREAM_BROKEN",
    reason: "page_load_failed",
    detail: String((error && error.message) || error).slice(0, 200),
  }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
)
OUT=$(air_extract_json "$RAW")
if [ -z "$OUT" ]; then
  echo '{"error_class":"UPSTREAM_BROKEN","reason":"bridge_output_missing"}'
  exit 2
fi
echo "$OUT"
