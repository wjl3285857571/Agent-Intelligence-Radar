#!/bin/bash
# AIR Weibo comments bridge: the *guest* m.weibo.cn status page in Ego Lite
# (channel `weibo_comments`, the only channel of `fetch_weibo_comments`).
# Contract (same as weibo_detail.sh / weibo_guest.sh):
#
#   argv[1]  status URL (https://m.weibo.cn/status/<id> or /detail/<id>) — the
#            ONLY real navigation.
#   stdout   one JSON line:
#     {"kind":"comments","id":..,"url":..,"total_number":N,
#      "comments":[{"id","author","text","like_count","created_at","reply_count",
#                   "sub_comments":[{"id","author","text","like_count","created_at"}]}],
#      "visible_comment_count":N,"sub_comment_count":M,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Why: the detail page itself loads its comments with
# m.weibo.cn/comments/hotflow?id=<mid>&mid=<mid>. CDP `Network.enable` is on
# before navigation, so those responses are read back with `getResponseBody`
# (read-only: nothing is modified or re-issued). `data.total_number` is the
# platform's own comment count; `data.data[]` are the root comments and each
# row's own `comments[]` array carries the inline 二级回复 (楼中楼). Scrolling
# makes the page ask for the next page itself. Zero captured comment responses
# is reported honestly (login wall → NEED_CREDENTIAL, otherwise
# UPSTREAM_BROKEN) instead of an empty list.
# No login, no cookie access, no signing, no UA change, no challenge solving.
# Scroll rounds (1..4) come from AIR_WEIBO_COMMENT_PAGES.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
SCROLLS=$(air_clamp_int "$AIR_WEIBO_COMMENT_PAGES" 2 1 4)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}' || exit 2
case "$URL" in
  https://m.weibo.cn/status/[0-9]*|https://m.weibo.cn/detail/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}'
  exit 2
}
air_input_write "$DIR" scrolls "$SCROLLS" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const SCROLLS = Number(fs.readFileSync("$DIR/scrolls", "utf8")) || 2;
const task = await taskSpace("air weibo comments");
const page = await task.newPage();
try {
  const TARGET = /\/comments\/(hotflow|buildComments)/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 25000 });
  const seen = new Map();
  const roots = new Map();     // comment id -> root row
  const subs = [];             // 楼中楼 rows from buildComments
  let totalNumber = null;
  let captured = 0;
  const stripTags = (html) => String(html || "").replace(/<[^>]+>/g, "");
  const decode = (text) => String(text || "")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&#39;/g, "'");
  const clean = (html) => decode(stripTags(html)).replace(/\s+/g, " ").trim();
  // m.weibo.cn 的 created_at 是 "Sun Dec 06 07:33:41 +0800 2026"（带偏移）。
  const toIso = (raw) => {
    const text = String(raw || "").trim();
    if (!text) return null;
    const m = text.match(/^[A-Za-z]{3} ([A-Za-z]{3}) (\d{1,2}) (\d{2}:\d{2}:\d{2}) ([+-]\d{4}) (\d{4})$/);
    if (m) {
      const MON = {Jan:0,Feb:1,Mar:2,Apr:3,May:4,Jun:5,Jul:6,Aug:7,Sep:8,Oct:9,Nov:10,Dec:11};
      const month = MON[m[1]];
      if (month !== undefined) {
        const [hh, mm, ss] = m[3].split(":").map(Number);
        const off = m[4];
        const offsetMin = (off[0] === "-" ? -1 : 1) * (Number(off.slice(1,3)) * 60 + Number(off.slice(3,5)));
        const stamp = Date.UTC(Number(m[5]), month, Number(m[2]), hh, mm, ss) - offsetMin * 60000;
        return new Date(stamp).toISOString().replace(".000Z", "Z");
      }
    }
    if (/^\d{4}-\d{2}-\d{2}/.test(text)) {
      try { return new Date(text).toISOString().replace(".000Z", "Z"); } catch (e) {}
    }
    return null;
  };
  const row = (item, parentId) => ({
    id: String(item.id || ""),
    author: String(((item.user || {}).screen_name) || ""),
    text: clean(item.text),
    like_count: typeof item.like_count === "number" ? item.like_count : null,
    created_at: toIso(item.created_at),
    reply_count: typeof item.total_number === "number" ? item.total_number : null,
    parent_id: parentId || "",
    sub_comments: [],
  });
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const u = (p.response && p.response.url) || "";
      if (ev.method === "Network.responseReceived" && TARGET.test(u)) {
        seen.set(p.requestId, u);
      } else if (ev.method === "Network.loadingFinished" && seen.has(p.requestId)) {
        const responseUrl = seen.get(p.requestId);
        seen.delete(p.requestId);
        captured += 1;
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: p.requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          const payload = JSON.parse(raw);
          const data = payload && typeof payload.data === "object" ? payload.data : {};
          if (typeof data.total_number === "number") totalNumber = data.total_number;
          const isBuild = /\/comments\/buildComments/.test(responseUrl);
          const items = Array.isArray(data.data) ? data.data : [];
          if (isBuild) {
            for (const item of items) {
              const parent = String(item.rootid || item.reply_id || "");
              subs.push(row(item, parent));
            }
          } else {
            for (const item of items) {
              const built = row(item, "");
              if (Array.isArray(item.comments)) {
                built.sub_comments = item.comments.map((child) => row(child, built.id));
              }
              if (built.id) roots.set(built.id, built);
            }
          }
        } catch (e) {}
      }
    }
  };
  for (let i = 0; i < 4; i++) {
    await page.waitForTimeout(2200);
    await drain();
    if (captured) break;
  }
  for (let i = 0; i < SCROLLS; i++) {
    await page.evaluate(() => window.scrollBy(0, Math.max(900, window.innerHeight * 2)));
    await page.waitForTimeout(2000);
    await drain();
  }
  // 展开楼中楼：页面自己会请求 buildComments（不重放请求，只点页面自己的按钮）。
  try {
    await page.evaluate(() => {
      const nodes = [...document.querySelectorAll(".more-reply, .comment-reply, a, button")];
      for (const node of nodes) {
        const text = String(node.innerText || node.textContent || "");
        if (/展开回复|查看更多回复|查看\d+条回复/.test(text)) { node.click(); return; }
      }
    });
    await page.waitForTimeout(3000);
    await drain();
    await page.waitForTimeout(2000);
    await drain();
  } catch (e) {}
  try { await page.cdp("Network.disable"); } catch (e) {}
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  const comments = [...roots.values()];
  if (!comments.length && subs.length) {
    // 只有 buildComments 命中（没有根评论响应）：按 parent 归位成根 + 二级。
    for (const sub of subs) {
      if (sub.parent_id && roots.has(sub.parent_id)) roots.get(sub.parent_id).sub_comments.push(sub);
    }
  }
  const dom = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    return {
      final_url: location.href,
      login_wall: /passport\.weibo\.com|扫码登录|立即登录|登录微博/.test(location.href + body),
      risk: /拖动滑块|安全验证|captcha|验证码/i.test(body),
    };
  });
  if (!comments.length) {
    if (dom.login_wall) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: dom.final_url, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_comments_response_captured",
             final_url: dom.final_url, blocked: dom.risk });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "no_visible_comments",
             final_url: dom.final_url, captured: captured });
    }
  } else {
    const subCount = comments.reduce((sum, c) => sum + c.sub_comments.length, 0);
    emit({
      kind: "comments",
      id: (URL.match(/[0-9]+/) || [""])[0],
      url: dom.final_url,
      total_number: totalNumber,
      comments: comments,
      visible_comment_count: comments.length,
      sub_comment_count: subCount,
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
