#!/bin/bash
# AIR Xiaohongshu creator bridge: the profile page in the logged-in browser
# (channel `xhs_creator`, the only channel of `fetch_xhs_creator`).
#
#   argv[1]  profile URL — https://www.xiaohongshu.com/user/profile/<user_id>
#   stdout   one JSON line:
#     {"kind":"creator","user_id":"..","url":"<final_url>",
#      "creator":{"name","red_id","desc","ip_location","follows","fans","interaction"},
#      "notes":[{"id","title","type","liked_count","time","url"}],
#      "has_more":bool,"blocked":bool,"login_required":bool,"captured":N}
#   or     {"error_class":"...","reason":"..."}
#
# Why: the profile page itself calls /api/sns/web/v1/user_posted (作品列表, cursor
# 翻页) and carries 昵称 / 小红书号 / 简介 / 关注 / 粉丝 / 获赞与收藏 in
# __INITIAL_STATE__.user.userPageData. CDP `Network.enable` is on before
# navigation, so the page's own responses are read back with
# `Network.getResponseBody` — read-only: nothing is modified or re-issued, no
# signature is forged, no cookie is read, no login is performed. 滚动轮数来自
# AIR_XHS_CREATOR_SCROLLS（0..8，默认 3；每轮大约再翻 30 条）。
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
SCROLLS=$(air_clamp_int "$AIR_XHS_CREATOR_SCROLLS" 3 0 8)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_xhs_url"}' || exit 2
case "$URL" in
  https://www.xiaohongshu.com/user/profile/[0-9a-f]*) ;;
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
air_input_write "$DIR" scrolls "$SCROLLS" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_xhs_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const SCROLLS = Number(fs.readFileSync("$DIR/scrolls", "utf8")) || 0;
const task = await taskSpace("air xhs creator");
const page = await task.newPage();
try {
  const POSTED = "/api/sns/web/v1/user_posted";
  const stale = new Set();
  for (const ev of await page.events()) {
    if (ev.params && ev.params.requestId) stale.add(ev.params.requestId);
  }
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  const pending = new Map();
  const done = new Set();
  const notes = new Map();   // note_id -> row
  let hasMore = false;
  let captured = 0;
  const addNote = (row) => {
    const id = String(row.note_id || row.id || "");
    if (!id) return;
    if (!notes.has(id)) notes.set(id, row);
  };
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const requestId = p.requestId;
      if (!requestId || stale.has(requestId) || done.has(requestId)) continue;
      if (ev.method === "Network.responseReceived") {
        const u = (p.response && p.response.url) || "";
        if (u.indexOf(POSTED) !== -1) pending.set(requestId, u);
      } else if (ev.method === "Network.loadingFinished" && pending.has(requestId)) {
        pending.delete(requestId);
        done.add(requestId);
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          const payload = JSON.parse(raw);
          captured += 1;
          const data = payload.data || {};
          // 分页按顺序回来：以最后一页的 has_more 为准（还有没有下一批）。
          hasMore = !!data.has_more;
          for (const row of (Array.isArray(data.notes) ? data.notes : [])) addNote(row);
        } catch (e) {}
      }
    }
  };
  // 首屏作品：页面自己发 user_posted；没有时退回 SSR 里的 notes。
  for (let i = 0; i < 6; i++) {
    await page.waitForTimeout(2000);
    await drain();
    if (captured) break;
  }
  // 继续翻页：滚动由页面自己触发请求，桥只读响应。
  for (let i = 0; i < SCROLLS; i++) {
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(2200);
    await drain();
  }
  await page.waitForTimeout(1200);
  await drain();
  // SSR 里的首屏作品补齐（user_posted 没触发时仍然拿得到）。
  const ssr = await page.evaluate(() => {
    const out = [];
    try {
      const st = window.__INITIAL_STATE__ || {};
      const groups = (st.user && st.user.notes && st.user.notes.value) || [];
      for (const g of groups) {
        const arr = Array.isArray(g) ? g : [g];
        for (const n of arr) {
          const card = n.noteCard || {};
          const inter = card.interactInfo || {};
          out.push({
            note_id: String(n.id || card.noteId || ""),
            display_title: card.displayTitle || "",
            type: card.type || "",
            time: card.time || null,
            xsec_token: n.xsecToken || card.xsecToken || "",
            interact_info: { liked_count: inter.likedCount },
          });
        }
      }
    } catch (e) {}
    return out;
  });
  for (const row of ssr) addNote(row);
  try { await page.cdp("Network.disable"); } catch (e) {}
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const out = {
      final_url: location.href,
      user_id: "",
      creator: {},
      login_required: /登录后查看|扫码登录|请先登录|请登录/.test(body),
      blocked: /安全验证|验证码|拖动滑块|captcha/i.test(body),
    };
    try {
      const st = window.__INITIAL_STATE__ || {};
      const pageData = (st.user && st.user.userPageData && st.user.userPageData.value) || {};
      const basic = pageData.basicInfo || {};
      out.user_id = String((st.user && st.user.userInfo && st.user.userInfo.userId) || "");
      const creator = {
        name: basic.nickname || "",
        red_id: basic.redId || "",
        desc: basic.desc || "",
        ip_location: basic.ipLocation || "",
        follows: null, fans: null, interaction: null,
      };
      for (const item of (pageData.interactions || [])) {
        const n = Number(item.count);
        if (!Number.isFinite(n)) continue;
        if (item.type === "follows") creator.follows = n;
        else if (item.type === "fans") creator.fans = n;
        else if (item.type === "interaction") creator.interaction = n;
      }
      out.creator = creator;
    } catch (e) {}
    return out;
  });
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  const list = [];
  for (const row of notes.values()) {
    const inter = row.interact_info || {};
    const token = String(row.xsec_token || "");
    const id = String(row.note_id || row.id || "");
    let url = "https://www.xiaohongshu.com/explore/" + id;
    if (token) url += "?xsec_token=" + encodeURIComponent(token) + "&xsec_source=pc_user";
    list.push({
      id: id,
      title: String(row.display_title || row.title || ""),
      type: String(row.type || ""),
      liked_count: inter.liked_count,
      time: row.time || null,
      url: url,
    });
  }
  if (!list.length) {
    if (state.login_required) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: state.final_url, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_user_posted_response_captured",
             final_url: state.final_url, blocked: state.blocked });
    } else if (state.blocked) {
      emit({ error_class: "PLATFORM_BLOCKED", reason: "platform_challenge",
             final_url: state.final_url, blocked: true });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "creator_has_no_visible_notes",
             final_url: state.final_url, captured: captured });
    }
  } else {
    emit({
      kind: "creator",
      user_id: state.user_id || (URL.match(/([0-9a-f]{24})/) || [""])[0],
      url: state.final_url,
      creator: state.creator,
      notes: list,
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
