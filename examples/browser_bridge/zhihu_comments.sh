#!/bin/bash
# AIR Zhihu comments bridge: the question page's own comment panel in Ego Lite
# (channel `zhihu_comments`, the only channel of `fetch_zhihu_comments`).
# Contract (same as zhihu_guest.sh):
#
#   argv[1]  question URL (https://www.zhihu.com/question/<id>) or an answer URL
#            (…/question/<qid>/answer/<aid> or …/answer/<aid>) — the ONLY real
#            navigation.
#   stdout   one JSON line:
#     {"kind":"comments","url":..,"question_title":..,"answer_id":..,
#      "comment_count":N,"comments":[{"id","author","content","like_count",
#      "created_at","reply_count","sub_comments":[{...}]}],
#      "visible_comment_count":N,"sub_comment_count":M,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Why: zhihu does not put comments in the question HTML — they arrive only when
# the comment panel is opened. The bridge clicks the page's own 「N 条评论」
# button on the first answer and reads back the panel's own
# /api/v4/comment_v5/answers/<answer_id>/root_comment response with
# `getResponseBody`; clicking the page's own 「展开N条回复」 triggers the
# /child_comment request for the 二级回复. Nothing is modified or re-issued.
# `paging.totals` (falling back to `counts.total`) is the platform's own
# comment count, so "visible < total" can be reported instead of pretending the
# missing ones do not exist.
# No login is performed, no cookie value is read, no challenge is solved. If
# the page/API answers with a login wall, the script reports NEED_CREDENTIAL
# (zhihu does gate comments behind an account) instead of an empty list.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}' || exit 2
case "$URL" in
  https://www.zhihu.com/question/[0-9]*|https://zhihu.com/question/[0-9]*|\
  https://www.zhihu.com/answer/[0-9]*|https://zhihu.com/answer/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air zhihu comments");
const page = await task.newPage();
try {
  const TARGET = /\/api\/v4\/comment_v5\/[^\/]+\/[^\/]+\/(root_comment|child_comment)/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  const seen = new Map();
  const roots = new Map();
  const children = [];
  let answerId = "";
  let total = null;
  let captured = 0;
  let wall = false;
  const stripTags = (html) => String(html || "")
    .replace(/<br\s*\/?>/gi, " ").replace(/<[^>]+>/g, "");
  const clean = (text) => stripTags(text)
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&#39;/g, String.fromCharCode(39))
    .replace(/[\u200b\u200c\u200d\ufeff]/g, "")
    .replace(/\s+/g, " ").trim();
  const toIso = (value) => {
    const n = Number(value);
    if (!isFinite(n) || n <= 0) return null;
    return new Date(n * 1000).toISOString().replace(".000Z", "Z");
  };
  const row = (item, parentId) => ({
    id: String(item.id || ""),
    author: String(((item.author || {}).name) || ""),
    content: clean(item.content),
    like_count: typeof item.like_count === "number" ? item.like_count : null,
    created_at: toIso(item.created_time),
    reply_count: typeof item.child_comment_count === "number" ? item.child_comment_count : null,
    parent_id: parentId || "",
    sub_comments: [],
  });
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
          const rows = Array.isArray(payload.data) ? payload.data : [];
          const isChild = /\/child_comment/.test(rec.u);
          const match = rec.u.match(/comment_v5\/(?:answers|comments)\/([0-9]+)\//);
          if (!isChild && match) answerId = answerId || match[1];
          const paging = payload.paging || {};
          const counts = payload.counts || {};
          if (!isChild) {
            if (typeof paging.totals === "number") total = paging.totals;
            else if (typeof counts.total === "number") total = counts.total;
            for (const item of rows) {
              const built = row(item, "");
              if (Array.isArray(item.child_comments)) {
                built.sub_comments = item.child_comments.map((child) => row(child, built.id));
              }
              if (built.id) roots.set(built.id, built);
            }
          } else {
            for (const item of rows) {
              children.push(row(item, String(item.reply_root_comment_id || item.reply_comment_id || "")));
            }
          }
        } catch (e) {}
      }
    }
  };
  // Hydrate, then open the first answer comment panel (the page own button).
  for (let i = 0; i < 5; i++) {
    await page.waitForTimeout(2500);
    await drain();
    const ready = await page.evaluate(() => document.querySelectorAll(".AnswerItem").length > 0);
    if (ready) break;
  }
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const first = document.querySelector(".AnswerItem");
    const buttons = first ? [...first.querySelectorAll("button")] : [];
    const commentButton = buttons.find((b) => /评论/.test(b.innerText || ""));
    const titleEl = document.querySelector("h1.QuestionHeader-title");
    let clicked = false;
    if (commentButton) { commentButton.click(); clicked = true; }
    return {
      final_url: location.href,
      title: titleEl ? String(titleEl.textContent || "").trim() : "",
      has_comment_button: !!commentButton,
      clicked: clicked,
      answers: document.querySelectorAll(".AnswerItem").length,
      body_len: body.length,
      login_wall: !commentButton && /登录知乎|扫码登录|账号登录|注册知乎/.test(body + document.title),
      risk: /安全验证|异常流量|captcha/i.test(body + document.title),
    };
  });
  for (let i = 0; i < 3; i++) {
    await page.waitForTimeout(2500);
    await drain();
    if (captured) break;
  }
  // 二级回复：点页面自己的「展开N条回复」，让它去请求 child_comment。
  try {
    const expanded = await page.evaluate(() => {
      const nodes = [...document.querySelectorAll("button, .CommentItem-footer a, a")];
      for (const node of nodes) {
        if (/展开\s*\d+\s*条回复|查看\s*\d+\s*条回复|展开更多回复/.test(String(node.innerText || ""))) {
          node.click();
          return true;
        }
      }
      return false;
    });
    if (expanded) {
      await page.waitForTimeout(3500);
      await drain();
      await page.waitForTimeout(2000);
      await drain();
    }
  } catch (e) {}
  try { await page.cdp("Network.disable"); } catch (e) {}
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  for (const child of children) {
    const parent = roots.get(child.parent_id);
    if (parent) parent.sub_comments.push(child);
  }
  const comments = [...roots.values()];
  if (!comments.length) {
    if (wall || state.login_wall) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: state.final_url, captured: captured });
    } else if (!state.has_comment_button) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "comment_entry_missing",
             final_url: state.final_url, answers: state.answers,
             body_len: state.body_len, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_comments_response_captured",
             final_url: state.final_url, answers: state.answers, captured: captured,
             blocked: state.risk });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "no_visible_comments",
             final_url: state.final_url, captured: captured });
    }
  } else {
    const subCount = comments.reduce((sum, c) => sum + c.sub_comments.length, 0);
    emit({
      kind: "comments",
      url: state.final_url,
      question_title: state.title,
      answer_id: answerId,
      comment_count: total,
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
