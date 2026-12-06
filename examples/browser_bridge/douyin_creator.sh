#!/bin/bash
# AIR Douyin creator bridge: the user home page in the browser
# (channel `douyin_creator`, the only channel of `fetch_douyin_creator`).
#
#   argv[1]  home URL — https://www.douyin.com/user/<sec_uid> (the ONLY real
#            navigation).
#   stdout   one JSON line:
#     {"kind":"creator","sec_uid":"..","url":"<final_url>",
#      "creator":{"name","unique_id","follower_count","following_count",
#                 "aweme_count","signature","avatar"},
#      "videos":[{"aweme_id","desc","create_time","play_count","digg_count",
#                 "comment_count","content_kind","url"}],
#      "total":N,"blocked":bool,"login_required":bool,"captured":N}
#   or     {"error_class":"...","reason":"..."}
#
# Why: the home page itself calls /aweme/v1/web/user/profile/other/ (profile) and
# /aweme/v1/web/aweme/post/ (works list). CDP `Network.enable` is on before
# navigation, so those responses are read back with `Network.getResponseBody` —
# read-only: nothing is re-issued, no a_bogus is forged, no cookie is read, no
# login, no challenge solved. A page that renders the login wall is reported as
# NEED_CREDENTIAL instead of an empty list.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_user_url"}' || exit 2
case "$URL" in
  https://www.douyin.com/user/*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_user_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_user_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air douyin creator");
const page = await task.newPage();
try {
  const POST = "/aweme/v1/web/aweme/post/";
  const PROFILE = "/aweme/v1/web/user/profile/other/";
  const stale = new Set();
  for (const ev of await page.events()) {
    if (ev.params && ev.params.requestId) stale.add(ev.params.requestId);
  }
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  const pending = new Map();
  const done = new Set();
  let posts = [];
  let hasMore = false;
  let profile = null;
  let captured = 0;
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const requestId = p.requestId;
      if (!requestId || stale.has(requestId) || done.has(requestId)) continue;
      if (ev.method === "Network.responseReceived") {
        const u = (p.response && p.response.url) || "";
        if (u.indexOf(POST) !== -1 || u.indexOf(PROFILE) !== -1) pending.set(requestId, u);
      } else if (ev.method === "Network.loadingFinished" && pending.has(requestId)) {
        const u = pending.get(requestId);
        pending.delete(requestId);
        done.add(requestId);
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          const payload = JSON.parse(raw);
          captured += 1;
          if (u.indexOf(PROFILE) !== -1) {
            if (payload.user) profile = payload.user;
          } else {
            const list = Array.isArray(payload.aweme_list) ? payload.aweme_list : [];
            if (list.length) posts = posts.concat(list);
            if (payload.has_more) hasMore = true;
          }
        } catch (e) {}
      }
    }
  };
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(2500);
    await drain();
    if (posts.length) break;
  }
  await page.waitForTimeout(1500);
  await drain();
  try { await page.cdp("Network.disable"); } catch (e) {}
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    return {
      final_url: location.href,
      login_required: /登录后查看|扫码登录|登录抖音|请登录/.test(body),
      blocked: /安全验证|验证码|拖动滑块|captcha/i.test(body),
    };
  });
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  if (!posts.length) {
    if (state.login_required) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: state.final_url, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_post_response_captured",
             final_url: state.final_url, blocked: state.blocked });
    } else if (state.blocked) {
      emit({ error_class: "PLATFORM_BLOCKED", reason: "platform_challenge",
             final_url: state.final_url, blocked: true });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "creator_has_no_visible_videos",
             final_url: state.final_url, captured: captured });
    }
  } else {
    const stats = (item) => (item && item.statistics) || {};
    emit({
      kind: "creator",
      sec_uid: (URL.match(/user\\/([^/?#]+)/) || ["", ""])[1],
      url: state.final_url,
      creator: {
        name: String((profile && profile.nickname) || ""),
        unique_id: String((profile && profile.unique_id) || ""),
        follower_count: profile && typeof profile.follower_count === "number" ? profile.follower_count : null,
        following_count: profile && typeof profile.following_count === "number" ? profile.following_count : null,
        aweme_count: profile && typeof profile.aweme_count === "number" ? profile.aweme_count : null,
        signature: String((profile && profile.signature) || ""),
        avatar: String(((profile && (profile.avatar_larger || profile.avatar_thumb) || {}).url_list || [""])[0] || ""),
      },
      videos: posts.map((item) => ({
        aweme_id: String(item.aweme_id || ""),
        desc: String(item.desc || ""),
        create_time: typeof item.create_time === "number" ? item.create_time : null,
        play_count: typeof stats(item).play_count === "number" ? stats(item).play_count : null,
        digg_count: typeof stats(item).digg_count === "number" ? stats(item).digg_count : null,
        comment_count: typeof stats(item).comment_count === "number" ? stats(item).comment_count : null,
        content_kind: Array.isArray(item.images) && item.images.length ? "note" : "video",
        url: item.aweme_id
          ? "https://www.douyin.com/" + (Array.isArray(item.images) && item.images.length ? "note/" : "video/") + item.aweme_id
          : "",
      })),
      total: profile && typeof profile.aweme_count === "number" ? profile.aweme_count : null,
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
