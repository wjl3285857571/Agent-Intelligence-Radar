#!/bin/bash
# AIR Kuaishou bridge (channels search_kuaishou / fetch_kuaishou_detail /
# fetch_kuaishou_comments / fetch_kuaishou_creator / search_kuaishou_hot).
#
#   argv[1]  the target URL — the ONLY real navigation:
#              search    https://www.kuaishou.com/search/video?searchKey=<kw>
#              detail    https://www.kuaishou.com/short-video/<photo_id>
#              comments  https://www.kuaishou.com/short-video/<photo_id>
#              creator   https://www.kuaishou.com/profile/<user_id>
#              hot       https://www.kuaishou.com/brilliant
#   env      AIR_KUAISHOU_MODE = search | detail | comments | creator | hot
#   stdout   one JSON line, shape per mode (see the payload builders below)
#            or {"error_class":"...","reason":"..."}
#
# Guest-first, interception-first: CDP `Network.enable` is turned on BEFORE
# navigation so the page's own /graphql requests are seen; `Network.getResponseBody`
# reads only those responses (URL whitelist). No request is patched, re-issued
# or signed, no cookie is read, no login is performed, no challenge is solved.
# Measured 2026-12-06 with a guest (not logged in) Ego Lite session:
#   /search/video  → login wall, 0 result payloads      → login_required=true
#   /short-video/  → visionCommentList + DOM + <video>   → ok
#   /profile/      → header only, works list walled      → login_required=true
#   /brilliant     → brilliantTypeData, 20 feeds          → ok
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
MODE="${AIR_KUAISHOU_MODE:-detail}"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_kuaishou_url"}' || exit 2
case "$MODE" in
  search|detail|comments|creator|hot) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_kuaishou_mode"}'
    exit 2
    ;;
esac

# The URL reaches the script only through the staged file; see
# bridge_common.sh for why env/argv/stdin cannot carry it.
DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_kuaishou_url"}'
  exit 2
}
air_input_write "$DIR" mode "$MODE" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_kuaishou_mode"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const MODE = fs.readFileSync("$DIR/mode", "utf8");
const task = await taskSpace("air kuaishou " + MODE);
const page = task.page("p1");

const emit = (obj) => console.log("__AIR_JSON__" + JSON.stringify(obj));
const str = (v) => (v === null || v === undefined ? "" : String(v));
const num = (v) => {
  if (typeof v === "number") return v;
  const s = str(v).trim();
  if (!s) return null;
  if (/^\d+(\.\d+)?万$/.test(s)) return Math.round(parseFloat(s) * 10000);
  if (/^\d+(\.\d+)?亿$/.test(s)) return Math.round(parseFloat(s) * 100000000);
  const n = Number(s.replace(/[^\d.]/g, ""));
  return Number.isFinite(n) ? n : null;
};

try {
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(MODE === "hot" ? 9000 : 7000);

  // --- capture the page-issued /graphql bodies (whitelist: /graphql only) ----
  const seen = new Set();
  const captured = [];
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      if (ev.method !== "Network.responseReceived") continue;
      const u = (p.response && p.response.url) || "";
      if (u.indexOf("/graphql") === -1) continue;
      if (!p.requestId || seen.has(p.requestId)) continue;
      seen.add(p.requestId);
      try {
        const res = await page.cdp("Network.getResponseBody", { requestId: p.requestId });
        const text = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
        const parsed = JSON.parse(text);
        if (parsed && parsed.data && typeof parsed.data === "object") captured.push(parsed.data);
      } catch (e) {}
    }
  };
  await drain();
  if (MODE === "hot") {
    await page.evaluate(() => window.scrollBy(0, 1500));
    await page.waitForTimeout(4000);
    await drain();
  }
  const dataOf = (key) => {
    for (const d of captured) if (d[key]) return d[key];
    return null;
  };

  // --- page state (login / risk judgement reads rendered text only) ---------
  const readState = () => page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const pick = (sel) => {
      const el = document.querySelector(sel);
      return el ? String(el.innerText || el.textContent || "").trim() : "";
    };
    const v = document.querySelector("video");
    return {
      final_url: location.href,
      body_len: body.length,
      head: body.slice(0, 300),
      login_wall: /登录即可享受|立即登录|扫码登录/.test(body),
      risk: /拖动滑块|安全验证|captcha|验证码|操作过于频繁/i.test(body),
      title: pick(".video-info-title") || pick('[class*="desc"]'),
      // .profile-user-name 的 innerText 是「昵称\n相对时间」，只取第一行。
      author: (pick(".profile-user-name") || pick('[class*="profile-user-name"]')).split("\n")[0],
      user_info: pick(".user-info"),
      kuaishou_id: pick('[class*="user-id"], [class*="profile-user-id"]'),
      bio: pick('[class*="user-desc"], [class*="profile-user-desc"]'),
      video_src: v ? String(v.currentSrc || v.src || "") : "",
      poster: v ? String(v.poster || "") : "",
      likes: pick(".like-item .item-count") || pick('[class*="like-item"]'),
    };
  });
  const state = await readState();

  // --- one feed → one row ---------------------------------------------------
  const feedRow = (feed) => {
    const photo = (feed && feed.photo) || {};
    const author = (feed && feed.author) || {};
    const id = str(photo.id);
    return {
      title: str(photo.caption || photo.originCaption).split("\n")[0].slice(0, 200),
      url: id ? "https://www.kuaishou.com/short-video/" + id : "",
      author: str(author.name),
      author_id: str(author.id),
      photo_id: id,
      cover: str(photo.coverUrl),
      like_count: num(photo.likeCount),
      view_count: num(photo.viewCount),
      duration_ms: photo.duration || null,
      published_at: photo.timestamp ? new Date(Number(photo.timestamp)).toISOString() : null,
    };
  };
  const feedsOf = (obj) => (obj && Array.isArray(obj.feeds) ? obj.feeds : []);

  // --- per-mode payloads ----------------------------------------------------
  let payload;
  if (MODE === "search") {
    const feedData = dataOf("visionSearchPhoto") || dataOf("visionSearchPhotoV2");
    const rows = feedsOf(feedData).map(feedRow).filter((r) => r.url);
    payload = {
      results: rows, captured: captured.length,
      // 搜索页对游客是登录墙：没有搜索 payload + 页面有登录文案 = NEED_CREDENTIAL，
      // 而不是「搜不到」。抓到了 payload 但 0 行才是真空结果。
      login_required: !feedData && state.login_wall,
      blocked: state.risk && rows.length === 0,
      complete: true, truncated: false, final_url: state.final_url,
    };
  } else if (MODE === "hot") {
    const rows = [];
    const seenIds = new Set();
    for (const d of captured) {
      for (const key of Object.keys(d)) {
        const v = d[key];
        if (!v || typeof v !== "object") continue;
        for (const feed of feedsOf(v)) {
          const row = feedRow(feed);
          if (!row.url || seenIds.has(row.photo_id)) continue;
          seenIds.add(row.photo_id);
          rows.push(row);
        }
      }
    }
    payload = {
      results: rows, captured: captured.length,
      login_required: false, blocked: state.risk && rows.length === 0,
      complete: true, truncated: false, final_url: state.final_url,
    };
  } else if (MODE === "detail") {
    const reco = dataOf("visionShortVideoReco");
    const wanted = (URL.match(/short-video\/([^/?#]+)/) || [])[1] || "";
    let row = feedsOf(reco).map(feedRow).find((r) => r.photo_id === wanted) || null;
    // 详情页对当前视频不发 graphql（页面直接 SSR + <video>），推荐流里也通常
    // 不含自己；所以正文与媒体以 DOM 为准，统计数字能拿到才给。
    const text = state.title || "";
    payload = {
      text: text,
      title: text.split("\n")[0].slice(0, 200),
      author: state.author,
      photo_id: wanted,
      media: { video_urls: state.video_src ? [state.video_src] : [], cover_urls: state.poster ? [state.poster] : [] },
      statistics: row ? { like_count: row.like_count, view_count: row.view_count } : { like_count: num(state.likes) },
      login_required: !text && state.login_wall,
      blocked: state.risk && !text,
      complete: true, truncated: false, captured: captured.length,
      final_url: state.final_url,
    };
  } else if (MODE === "comments") {
    // 展开回复：游客点击「查看更多回复」后页面不再发请求（实测），
    // 所以二级评论只取页面已经在 root 条目里给出的部分。
    try {
      await page.evaluate(() => {
        let n = 0;
        for (const el of document.querySelectorAll("div,span,a")) {
          const t = (el.textContent || "").trim();
          if (t === "查看更多回复" || /^展开\d+条回复$/.test(t)) {
            try { el.click(); n += 1; } catch (e) {}
          }
          if (n >= 3) break;
        }
      });
      await page.waitForTimeout(4000);
      await drain();
    } catch (e) {}
    const list = dataOf("visionCommentList") || {};
    const roots = Array.isArray(list.rootCommentsV2) ? list.rootCommentsV2
                : (Array.isArray(list.rootComments) ? list.rootComments : []);
    const subOf = (c) => {
      const subs = c.subComments || c.subCommentList || [];
      return (Array.isArray(subs) ? subs : []).map((s) => ({
        comment_id: str(s.commentId), author_id: str(s.authorId),
        author: str(s.authorName), content: str(s.content),
        timestamp: s.timestamp || null, like_count: num(s.likedCount),
      }));
    };
    const comments = roots.map((c) => ({
      comment_id: str(c.commentId), author_id: str(c.authorId),
      author: str(c.authorName), content: str(c.content),
      timestamp: c.timestamp || null, like_count: num(c.likedCount),
      has_sub_comments: !!c.hasSubComments,
      sub_comments: subOf(c),
    }));
    payload = {
      comments: comments,
      comment_count: (num(list.commentCountV2) !== null ? num(list.commentCountV2) : num(list.commentCount)),
      sub_comment_count: comments.reduce((n, c) => n + c.sub_comments.length, 0),
      // 页面给 root 评论但一条二级都没有时，二级评论是登录后才展开的能力：
      // 如实标出来，不要把它当成「这条视频没有回复」。
      sub_comments_available: comments.some((c) => c.sub_comments.length > 0),
      login_required: comments.length === 0 && state.login_wall,
      blocked: state.risk && comments.length === 0,
      complete: true, truncated: false, captured: captured.length,
      final_url: state.final_url,
    };
  } else { // creator
    const profile = dataOf("visionProfilePhotoList") || dataOf("visionProfile") || {};
    const rows = feedsOf(profile).map(feedRow).filter((r) => r.url);
    const user = profile.userProfile || profile.user || {};
    // 游客态 profile 页只有头部（.user-info）：昵称 / 快手号 / 简介 / 粉丝数。
    // 结构化字段在 Python 侧解析（air/fetch/kuaishou.py），桥只给原文，
    // 免得解析规则散在 JS 里没法测。
    const infoLines = str(state.user_info).split("\n").map((x) => x.trim()).filter(Boolean);
    const creator = {
      id: str(user.id) || ((URL.match(/profile\/([^/?#]+)/) || [])[1] || ""),
      name: str(user.name) || infoLines[0] || "",
      kuaishou_id: str(user.kwaiId || user.eid || ""),
      bio: str(user.userText || user.bio || ""),
      avatar: str(user.headerUrl || ""),
      fan_count: num(user.fanCount),
      photo_count: num(user.photoCount),
      user_info_text: str(state.user_info),
    };
    payload = {
      creator: creator, results: rows, captured: captured.length,
      // 游客态 profile 页只渲染头部，作品列表要登录才发请求。
      login_required: rows.length === 0 && (state.login_wall || !!creator.name),
      blocked: state.risk && rows.length === 0,
      complete: true, truncated: false, final_url: state.final_url,
    };
  }
  try { await page.cdp("Network.disable"); } catch (e) {}
  emit(payload);
} catch (error) {
  emit({ error_class: "UPSTREAM_BROKEN", reason: "page_load_failed",
         detail: String((error && error.message) || error).slice(0, 200) });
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
