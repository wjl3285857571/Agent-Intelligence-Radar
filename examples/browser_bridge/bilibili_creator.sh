#!/bin/bash
# AIR Bilibili creator bridge: the UP 主 space page in the browser
# (channel `bilibili_creator`, the only channel of `fetch_bilibili_creator`).
#
#   argv[1]  space URL — https://space.bilibili.com/<mid>/video (the ONLY real
#            navigation).
#   stdout   one JSON line:
#     {"kind":"creator","mid":"<mid>","url":"<final_url>",
#      "creator":{"name","fans","sign","face"},
#      "videos":[{"bvid","title","created","play","comment","length","url"}],
#      "total":N,"captured":N,"blocked":false,"login_required":false}
#   or     {"error_class":"...","reason":"..."}
#
# Why: the space page itself asks /x/space/wbi/arc/search (the video list) and
# /x/space/wbi/acc/info (profile). CDP `Network.enable` is on before
# navigation, so those responses are read back with `Network.getResponseBody` —
# read-only: nothing is re-issued, no wbi signature is forged here, no cookie is
# read, no login, no challenge solved. When bilibili answers those calls with a
# risk-control HTML page (HTTP 412 / code -352) the bridge reports
# PLATFORM_BLOCKED instead of an empty list.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_space_url"}' || exit 2
case "$URL" in
  https://space.bilibili.com/[0-9]*|https://m.bilibili.com/space/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_space_url"}'
    exit 2
    ;;
esac

DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
trap 'rm -rf -- "$DIR"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_space_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air bilibili creator");
const page = await task.newPage();
try {
  const TARGET = /\/x\/space\/wbi\/(arc\/search|acc\/info)/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  const seen = new Map();     // requestId -> url
  const done = new Set();
  let list = null;            // arc/search data
  let info = null;            // acc/info data
  let riskBody = false;       // 响应体是 HTML（风控页），不是 JSON
  const drain = async () => {
    for (const ev of await page.events()) {
      const p = ev.params || {};
      const requestId = p.requestId;
      if (!requestId || done.has(requestId)) continue;
      if (ev.method === "Network.responseReceived") {
        const u = (p.response && p.response.url) || "";
        if (TARGET.test(u)) seen.set(requestId, u);
      } else if (ev.method === "Network.loadingFinished" && seen.has(requestId)) {
        const u = seen.get(requestId);
        seen.delete(requestId);
        done.add(requestId);
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: requestId });
          const raw = res.base64Encoded ? Buffer.from(res.body, "base64").toString("utf8") : res.body;
          if (/^\s*</.test(raw)) { riskBody = true; continue; }
          const payload = JSON.parse(raw);
          if (payload && payload.code !== 0) continue;
          const data = (payload && payload.data) || {};
          if (/arc\/search/.test(u) && data.list) list = data;
          if (/acc\/info/.test(u) && data.name !== undefined) info = data;
        } catch (e) {}
      }
    }
  };
  for (let i = 0; i < 6; i++) {
    await page.waitForTimeout(2500);
    await drain();
    if (list) break;
  }
  const state = await page.evaluate(() => {
    const body = document.body ? document.body.innerText : "";
    return {
      final_url: location.href,
      login_required: /立即登录|扫码登录|登录后你可以/.test(body),
      blocked: /安全验证|验证码|请在下图依次点击|captcha/i.test(body),
    };
  });
  try { await page.cdp("Network.disable"); } catch (e) {}
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  const vlist = list && list.list && Array.isArray(list.list.vlist) ? list.list.vlist : [];
  if (!vlist.length) {
    if (riskBody || state.blocked) {
      emit({ error_class: "PLATFORM_BLOCKED", reason: "risk_control_page",
             final_url: state.final_url, blocked: true });
    } else if (state.login_required) {
      emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
             final_url: state.final_url });
    } else {
      emit({ error_class: "UPSTREAM_BROKEN", reason: "no_arc_search_response_captured",
             final_url: state.final_url });
    }
  } else {
    const total = list.page && typeof list.page.count === "number" ? list.page.count : null;
    emit({
      kind: "creator",
      mid: String(list.mid || (URL.match(/[0-9]+/) || [""])[0]),
      url: state.final_url,
      creator: {
        name: String((info && info.name) || ""),
        fans: info && typeof info.fans === "number" ? info.fans : null,
        sign: String((info && info.sign) || ""),
        face: String((info && info.face) || ""),
      },
      videos: vlist.map((v) => ({
        bvid: String(v.bvid || ""),
        title: String(v.title || ""),
        created: typeof v.created === "number" ? v.created : null,
        play: typeof v.play === "number" ? v.play : null,
        comment: typeof v.comment === "number" ? v.comment : null,
        length: String(v.length || ""),
        url: v.bvid ? "https://www.bilibili.com/video/" + v.bvid : "",
      })),
      total: total,
      blocked: false,
      login_required: false,
      captured: 1,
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
