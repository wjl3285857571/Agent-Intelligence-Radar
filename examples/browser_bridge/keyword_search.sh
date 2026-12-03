#!/bin/bash
# AIR keyword-search browser bridge (Douyin / Xiaohongshu).
#
# Contract (see README.md): the search URL is the final argument, stdout is a
# single JSON line:
#   {"results":[{"title","url","author","published_at"}...], "final_url":...,
#    "login_required":bool, "blocked":bool, "truncated":false, "complete":true}
# The browser CLI may write noise to stderr, so the JS prints one
# __AIR_JSON__-prefixed line and we strip everything else here.
#
# No login actions, no cookie access. Requires a browser bridge on PATH
# (see `bridge_common.sh` / README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}' || exit 2
case "$URL" in
  https://www.douyin.com/search/*|https://www.xiaohongshu.com/search_result*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}'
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
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_search_url"}'
  exit 2
}

RAW=$(air_bridge_run <<EOF 2>&1
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const task = await taskSpace("air site search");
const page = task.page("p1");
try {
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(5000);
  const r = await page.evaluate(() => {
    const body = document.body.innerText || "";
    const gate = /扫码登录|登录抖音|登录小红书|请登录/.test(body);
    const risk = /验证码|拖动滑块|安全验证|访问过于频繁|操作太频繁/.test(body);
    let items = [];
    const addItem = (title, href, author) => {
      title = String(title || "").trim().replace(/\\s+/g, " ").slice(0, 200);
      if (!title || !href) return;
      if (items.some((item) => item.url.endsWith(href))) return;
      items.push({ title, url: new URL(href, location.origin).href, author: String(author || "").trim().slice(0, 100) });
    };
    if (location.hostname.includes("douyin.com")) {
      // 2026-12-03 实测：搜索结果卡不再用 <a href="/video/...">，而是
      // div#waterfall_item_<aweme_id>（class search-result-card），点击由 JS 处理。
      // 卡片文本形如：时长|图文 / 点赞数 / 标题（可多行）/ @作者 / · 日期。
      for (const card of document.querySelectorAll('[id^="waterfall_item_"]')) {
        const id = String(card.id).replace("waterfall_item_", "");
        // 搜索结果里混着「用户卡」（短 id、带粉丝/获赞），只认作品 id（15 位以上）。
        if (!/^[0-9]{15,}$/.test(id)) continue;
        const lines = String(card.innerText || "").split("\n").map((s) => s.trim()).filter(Boolean);
        if (lines.some((line) => line.indexOf("粉丝：") >= 0 || line.indexOf("获赞：") >= 0)) continue;
        let i = 0;
        let isNote = false;
        while (i < lines.length && (/^[0-9]{1,2}:[0-9]{2}$/.test(lines[i]) || lines[i] === "图文" || /^[0-9.]+万?$/.test(lines[i]))) {
          if (lines[i] === "图文") isNote = true;
          i += 1;
        }
        const authorIdx = lines.findIndex((line, idx) => idx >= i && line.charAt(0) === "@");
        const titleEnd = authorIdx >= 0 ? authorIdx : Math.min(lines.length, i + 3);
        const title = lines.slice(i, titleEnd).join(" ").slice(0, 200);
        const author = authorIdx >= 0 ? lines[authorIdx].slice(1).slice(0, 100) : "";
        addItem(title, "https://www.douyin.com/" + (isNote ? "note" : "video") + "/" + id, author);
      }
      // 老页面形态（结果卡里带锚点）仍作为兜底。
      if (!items.length) {
        for (const a of document.querySelectorAll('a[href*="/video/"], a[href*="/note/"]')) {
          addItem(a.getAttribute("title") || a.innerText, a.getAttribute("href"), "");
        }
      }
    } else {
      for (const card of document.querySelectorAll('section.note-item, div.note-item, [class*="note-item"]')) {
        const a = card.querySelector('a[href*="/search_result/"], a[href*="/explore/"], a[href*="/discovery/"], a[href]');
        if (!a) continue;
        const titleEl = card.querySelector('[class*="title"], .title, a');
        const authorEl = card.querySelector('[class*="author"] [class*="name"], [class*="author"], .name');
        addItem(titleEl && (titleEl.getAttribute("title") || titleEl.innerText), a.getAttribute("href"), authorEl && authorEl.innerText);
      }
      if (!items.length) {
        for (const a of document.querySelectorAll('a[href*="/search_result/"], a[href*="/explore/"], a[href*="/discovery/"]')) {
          addItem(a.getAttribute("title") || a.innerText, a.getAttribute("href"), "");
        }
      }
    }
    return {
      items: items.slice(0, 20),
      final_url: location.href,
      login_required: gate && items.length === 0,
      blocked: risk && items.length === 0,
      body_len: body.length,
      diag: {
        gate_markers: gate ? (body.match(/扫码登录|登录抖音|登录小红书|请登录/g) || []).slice(0, 5) : [],
        risk_markers: risk ? (body.match(/验证码|拖动滑块|安全验证|访问过于频繁|操作太频繁/g) || []).slice(0, 5) : [],
        anchor_candidates: document.querySelectorAll('a[href*="/video/"], a[href*="/note/"], a[href*="/search_result/"], a[href*="/explore/"], a[href*="/discovery/"]').length,
        card_candidates: document.querySelectorAll('[id^="waterfall_item_"], [data-e2e="search-video-card"]').length,
        section_candidates: document.querySelectorAll('section.note-item, div.note-item, [class*="note-item"], [data-e2e="search-video-card"], [data-e2e="scroll-list"]').length,
      },
    };
  });
  console.log("__AIR_JSON__" + JSON.stringify({
    results: r.items,
    final_url: r.final_url,
    login_required: r.login_required,
    blocked: r.blocked,
    truncated: false,
    complete: true,
    diag: r.diag,
  }));
} catch (error) {
  console.log("__AIR_JSON__" + JSON.stringify({ error_class: "UPSTREAM_BROKEN", reason: "page_load_failed" }));
}
try { await task.finish({ keep: [] }); } catch (e) {}
EOF
)
air_extract_json "$RAW"