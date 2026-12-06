#!/bin/bash
# AIR Weibo creator (profile) bridge: the *guest* m.weibo.cn profile page in
# Ego Lite (channel `weibo_creator`, the only channel of `fetch_weibo_creator`).
# Contract (same as weibo_detail.sh / weibo_comments.sh):
#
#   argv[1]  profile URL (https://m.weibo.cn/u/<uid>) — the ONLY real
#            navigation. The AIR side normalises ids/other hosts to this form.
#   stdout   one JSON line:
#     {"kind":"creator","uid":"..","url":..,
#      "creator":{"name","followers","following","verified","description","avatar"},
#      "posts":[{"id","text","created_at","likes","comments","reposts","url"}],
#      "post_count":N,"total":N,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Why: the profile page itself asks m.weibo.cn/api/container/getIndex twice —
# `containerid=100505<uid>` (user card: screen_name / followers / verified) and
# `containerid=107603<uid>` (the weibo timeline cards). CDP `Network.enable` is
# on before navigation, so both are read back with `getResponseBody`
# (read-only: nothing is modified or re-issued). Scrolling makes the page ask
# for the next timeline page itself. Zero captured responses with a login wall
# is NEED_CREDENTIAL; zero captured without one is UPSTREAM_BROKEN — never an
# empty post list dressed up as "this creator posted nothing".
# No login, no cookie access, no signing, no UA change, no challenge solving.
# Scroll rounds (1..4) come from AIR_WEIBO_CREATOR_PAGES.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
SCROLLS=$(air_clamp_int "$AIR_WEIBO_CREATOR_PAGES" 2 1 4)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_creator_url"}' || exit 2
case "$URL" in
  https://m.weibo.cn/u/[0-9]*|https://m.weibo.cn/profile/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_creator_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_creator_url"}'
  exit 2
}
air_input_write "$DIR" scrolls "$SCROLLS" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_weibo_creator_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const SCROLLS = Number(fs.readFileSync("$DIR/scrolls", "utf8")) || 2;
const task = await taskSpace("air weibo creator");
const page = await task.newPage();
try {
  const TARGET = /m\.weibo\.cn\/api\/container\/getIndex/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 25000 });
  const seen = new Map();
  const posts = new Map();
  let creator = {};
  let total = null;
  let captured = 0;
  const stripTags = (html) => String(html || "").replace(/<[^>]+>/g, "");
  const decode = (text) => String(text || "")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&#39;/g, "'");
  const clean = (html) => decode(stripTags(html)).replace(/\s+/g, " ").trim();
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
  const collect = (data) => {
    const userInfo = data.userInfo || {};
    if (!creator.name && userInfo.screen_name) {
      creator = {
        name: String(userInfo.screen_name || ""),
        followers: typeof userInfo.followers_count === "number" ? userInfo.followers_count : null,
        following: typeof userInfo.follow_count === "number" ? userInfo.follow_count : null,
        verified: String(userInfo.verified_reason || ""),
        description: String(userInfo.description || ""),
        avatar: String(userInfo.profile_image_url || ""),
      };
    }
    if (typeof data.total === "number") total = data.total;
    const cards = Array.isArray(data.cards) ? data.cards : [];
    const mblogs = [];
    for (const card of cards) {
      if (card && card.mblog) mblogs.push(card.mblog);
      if (card && Array.isArray(card.card_group)) {
        for (const group of card.card_group) if (group && group.mblog) mblogs.push(group.mblog);
      }
    }
    for (const mblog of mblogs) {
      const id = String(mblog.id || "");
      if (!id || posts.has(id)) continue;
      posts.set(id, {
        id: id,
        text: clean(mblog.text),
        created_at: toIso(mblog.created_at),
        likes: typeof mblog.attitudes_count === "number" ? mblog.attitudes_count : null,
        comments: typeof mblog.comments_count === "number" ? mblog.comments_count : null,
        reposts: typeof mblog.reposts_count === "number" ? mblog.reposts_count : null,
        url: "https://m.weibo.cn/status/" + id,
      });
    }
  };
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const u = (p.response && p.response.url) || "";
      if (ev.method === "Network.responseReceived" && TARGET.test(u)) {
        seen.set(p.requestId, u);
      } else if (ev.method === "Network.loadingFinished" && seen.has(p.requestId)) {
        seen.delete(p.requestId);
        captured += 1;
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: p.requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          const payload = JSON.parse(raw);
          const data = payload && typeof payload.data === "object" ? payload.data : {};
          if (payload.ok) collect(data);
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
  await page.waitForTimeout(800);
  await drain();
  try { await page.cdp("Network.disable"); } catch (e) {}
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  const rows = [...posts.values()];
  const dom = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    const nameEl = document.querySelector(".m-text-cut, .profile-name, .name");
    const stat = body.match(/粉丝\s*([0-9.]+)\s*(万|亿)?/);
    const follow = body.match(/关注\s*([0-9.]+)\s*(万|亿)?/);
    const scale = (raw, unit) => {
      const n = Number(raw);
      if (!isFinite(n)) return null;
      return Math.round(n * (unit === "亿" ? 1e8 : unit === "万" ? 1e4 : 1));
    };
    return {
      final_url: location.href,
      name: nameEl ? String(nameEl.textContent || "").trim() : "",
      followers: stat ? scale(stat[1], stat[2]) : null,
      following: follow ? scale(follow[1], follow[2]) : null,
      login_wall: /passport\.weibo\.com|扫码登录|立即登录|登录微博/.test(location.href + body) && !nameEl,
      risk: /拖动滑块|安全验证|captcha|验证码/i.test(body),
    };
  });
  if (!creator.name && dom.name) creator = { name: dom.name };
  // userInfo 卡不一定带粉丝数，页头文本（「粉丝1.58亿」）是同一页面的真实渲染，
  // 只在接口没给时才用它补，绝不凭估算填数。
  if (creator.followers == null && dom.followers != null) creator.followers = dom.followers;
  if (creator.following == null && dom.following != null) creator.following = dom.following;
  if (!rows.length) {
    if (dom.login_wall) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: dom.final_url, captured: captured });
    } else if (captured === 0) {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_profile_response_captured",
             final_url: dom.final_url, blocked: dom.risk });
    } else {
      emit({ error_class: "EMPTY_RESULT", reason: "creator_has_no_visible_posts",
             final_url: dom.final_url, captured: captured });
    }
  } else {
    emit({
      kind: "creator",
      uid: (URL.match(/[0-9]+/) || [""])[0],
      url: dom.final_url,
      creator: creator,
      posts: rows,
      post_count: rows.length,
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
