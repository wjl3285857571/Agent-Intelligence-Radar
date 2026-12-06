#!/bin/bash
# AIR Xiaohongshu comments bridge: the note page in the logged-in browser
# (channel `xhs_comments`, the only channel of `fetch_xhs_comments`).
#
#   argv[1]  note URL — https://www.xiaohongshu.com/explore/<note_id> or
#            /discovery/item/<note_id>, 查询串（xsec_token）原样保留。
#   stdout   one JSON line:
#     {"kind":"comments","note_id":"..","url":"<final_url>","total":N,
#      "comments":[{"id","content","create_time","like_count","sub_comment_count",
#                   "user_info":{"nickname","user_id"},"ip_location",
#                   "sub_comments":[..]}],
#      "has_more":bool,"blocked":bool,"login_required":bool,"captured":N}
#   or     {"error_class":"...","reason":"..."}
#
# Why: the note page itself calls /api/sns/web/v2/comment/page (root comments)
# and, when the user clicks 「展开N条回复」, /api/sns/web/v2/comment/sub/page
# (二级/楼中楼). CDP `Network.enable` is on before navigation, so those responses
# are read back with `Network.getResponseBody` — read-only: nothing is modified
# or re-issued, no signature is forged, no cookie is read, no login is performed.
# `total` is the note's own commentCount from __INITIAL_STATE__; when the page
# only loaded a part of it the caller reports both numbers instead of calling
# it "no comments". Expand rounds come from AIR_XHS_COMMENT_EXPANDS (1..5).
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
EXPANDS=$(air_clamp_int "$AIR_XHS_COMMENT_EXPANDS" 2 1 5)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_xhs_url"}' || exit 2
case "$URL" in
  https://www.xiaohongshu.com/explore/[0-9a-f]*|https://www.xiaohongshu.com/discovery/item/[0-9a-f]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_xhs_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_xhs_url"}'
  exit 2
}
air_input_write "$DIR" expands "$EXPANDS" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_xhs_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const EXPANDS = Number(fs.readFileSync("$DIR/expands", "utf8")) || 2;
const task = await taskSpace("air xhs comments");
const page = await task.newPage();
try {
  const ROOT = "/api/sns/web/v2/comment/page";
  const SUB = "/api/sns/web/v2/comment/sub/page";
  const stale = new Set();
  for (const ev of await page.events()) {
    if (ev.params && ev.params.requestId) stale.add(ev.params.requestId);
  }
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  const pending = new Map();   // requestId -> url
  const done = new Set();
  const roots = new Map();     // comment id -> row
  const subs = [];             // {root_id, row}
  let hasMore = false;
  let captured = 0;
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const requestId = p.requestId;
      if (!requestId || stale.has(requestId) || done.has(requestId)) continue;
      if (ev.method === "Network.responseReceived") {
        const u = (p.response && p.response.url) || "";
        if (u.indexOf(ROOT) !== -1 || u.indexOf(SUB) !== -1) pending.set(requestId, u);
      } else if (ev.method === "Network.loadingFinished" && pending.has(requestId)) {
        const u = pending.get(requestId);
        pending.delete(requestId);
        done.add(requestId);
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          const payload = JSON.parse(raw);
          captured += 1;
          const data = payload.data || {};
          if (data.has_more) hasMore = true;
          const rows = Array.isArray(data.comments) ? data.comments : [];
          if (u.indexOf(SUB) !== -1) {
            const m = u.match(/[?&]root_comment_id=([0-9a-z]+)/);
            const rootId = m ? m[1] : "";
            for (const row of rows) subs.push({ root_id: rootId, row: row });
          } else {
            for (const row of rows) {
              const copy = Object.assign({}, row);
              // 内联回复（页面自带的一两条）先挂上，二级单独取到的再追加。
              copy.sub_comments = Array.isArray(row.sub_comments) ? row.sub_comments.slice() : [];
              if (row.id) roots.set(String(row.id), copy);
            }
          }
        } catch (e) {}
      }
    }
  };
  // 评论区是懒加载的：等页面自己发出 comment/page。
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(2500);
    await drain();
    if (roots.size) break;
  }
  // 展开二级回复：只点页面自己的按钮，请求由页面发出，桥只读响应。
  for (let round = 0; round < EXPANDS; round++) {
    const clicked = await page.evaluate(() => {
      const nodes = [...document.querySelectorAll("button, span, div")];
      for (const node of nodes) {
        const text = String(node.innerText || node.textContent || "").trim();
        if (/^展开\s*\d*\s*条回复$|^展开更多回复$|^查看\s*\d+\s*条回复$/.test(text)) {
          node.click();
          return text;
        }
      }
      return "";
    });
    if (!clicked) break;
    await page.waitForTimeout(2500);
    await drain();
  }
  await page.waitForTimeout(1500);
  await drain();
  try { await page.cdp("Network.disable"); } catch (e) {}
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const out = {
      final_url: location.href,
      note_id: "",
      total: null,
      login_required: /登录后查看评论|扫码登录|请先登录|请登录/.test(body),
      blocked: /安全验证|验证码|拖动滑块|captcha/i.test(body),
    };
    try {
      const st = window.__INITIAL_STATE__ || {};
      const map = (st.note && st.note.noteDetailMap) || {};
      for (const key of Object.keys(map)) {
        const note = map[key] && map[key].note;
        if (!note) continue;
        out.note_id = String(note.noteId || key || "");
        const it = note.interactInfo || {};
        const n = Number(it.commentCount);
        if (Number.isFinite(n)) out.total = n;
        break;
      }
    } catch (e) {}
    return out;
  });
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  const list = [...roots.values()];
  if (!list.length) {
    if (state.login_required) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: state.final_url, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_comment_response_captured",
             final_url: state.final_url, blocked: state.blocked });
    } else if (state.blocked) {
      emit({ error_class: "PLATFORM_BLOCKED", reason: "platform_challenge",
             final_url: state.final_url, blocked: true });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "no_visible_comments",
             final_url: state.final_url, captured: captured, total: state.total });
    }
  } else {
    const seen = new Set();
    for (const sub of subs) {
      const parent = roots.get(String(sub.root_id));
      if (!parent) continue;
      const key = String(sub.row.id || "");
      if (key && seen.has(parent.id + ":" + key)) continue;
      if (key) seen.add(parent.id + ":" + key);
      parent.sub_comments.push(sub.row);
    }
    emit({
      kind: "comments",
      note_id: state.note_id || (URL.match(/[0-9a-f]{24}/) || [""])[0],
      url: state.final_url,
      total: state.total,
      comments: list,
      has_more: hasMore,
      blocked: false,
      login_required: false,
      captured: captured,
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
