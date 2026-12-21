#!/bin/bash
# AIR Zhihu guest bridge (batch2-2): guest-mode zhihu question page fetch through
# Ego Lite (channel `zhihu_guest`, the only channel of `fetch_zhihu`). Contract
# (same as weibo_guest.sh / douyin_session.sh):
#
#   argv[1]  question URL (https://www.zhihu.com/question/<id>) — the ONLY
#            real navigation.
#   stdout   one JSON line:
#     {"question":{"title","description"},"answers":[{"author","content",
#      "vote","answered_at","truncated"}],"answer_count":N,"final_url":...,
#      "login_required":bool,"blocked":bool,"truncated":false,"complete":true,
#      "captured":N}
#
# Guest-only: no login, no cookie access, no request signing, no UA change, no
# challenge solving. CDP `Network.enable` is turned on before navigation so the
# page's own /api/v4/... responses are counted as a load probe (getResponseBody
# reads them without modifying or re-issuing anything). The answers themselves
# arrive in the page's own hydrated DOM (2026-11-30 spike: the guest question
# page does NOT request a feeds API), so DOM extraction is the data source.
# A page shell that never hydrates (tiny body, no question title) is reported
# UPSTREAM_BROKEN; a rendered question with zero answers is a legitimate empty
# result. Answer cap (1..10) comes from AIR_ZHIHU_MAX_ANSWERS.
# Requires a browser bridge on PATH: override with `AIR_BRIDGE_CMD` /
# `AIR_BRIDGE_BIN` if you do not use the reference implementation (see README.md).
here=$(dirname -- "$0")
. "$here/bridge_common.sh"
URL="$1"
MAX_ANSWERS=$(air_clamp_int "$AIR_ZHIHU_MAX_ANSWERS" 10 1 10)

air_guard_url "$URL" \
  '{"error_class":"INPUT_ERROR","reason":"missing_url"}' \
  '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}' || exit 2
case "$URL" in
  https://www.zhihu.com/question/[0-9]*|https://zhihu.com/question/[0-9]*|https://zhuanlan.zhihu.com/p/[0-9]*) ;;
  *)
    echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}'
    exit 2
    ;;
esac

# The URL and the answer cap reach the script only through staged files.
# The quoted heredoc the sed pipeline used to need is gone: nothing in the JS
# source is substituted any more, and the cap is handed to page.evaluate as an
# argument instead of a placeholder token.
DIR=$(air_input_dir) || {
  echo '{"error_class":"INPUT_ERROR","reason":"bridge_input_stage_failed"}'
  exit 2
}
TMP_OUT=$(mktemp /tmp/zhihu_guest.XXXXXX)
trap 'rm -rf -- "$DIR"; rm -f -- "$TMP_OUT"' EXIT
air_input_write "$DIR" url "$URL" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}'
  exit 2
}
air_input_write "$DIR" max "$MAX_ANSWERS" || {
  echo '{"error_class":"INPUT_ERROR","reason":"unsupported_zhihu_url"}'
  exit 2
}

air_bridge_run >"$TMP_OUT" 2>&1 <<EOF
const fs = await import("node:fs");
const URL = fs.readFileSync("$DIR/url", "utf8");
const MAX_ANSWERS = Number(fs.readFileSync("$DIR/max", "utf8")) || 10;
const task = await taskSpace("air zhihu guest");
const page = await task.newPage();
try {
  const TARGET_MATCH = /\/api\/v4\/(questions|answers)/;
  await page.cdp("Network.enable");
  await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 25000 });
  let captured = 0;
  const drain = async () => {
    for (const ev of await page.events()) {
      const params = ev.params || {};
      if (ev.method === "Network.responseReceived" &&
          TARGET_MATCH.test((params.response && params.response.url) || "")) {
        captured += 1;
      }
    }
  };
  // Poll until the SPA hydrates (body text grows past 4000 chars) or 24s cap.
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(3000);
    await drain();
    const probe = await page.evaluate(() => (document.body ? document.body.innerText.length : 0));
    if (probe > 4000) break;
  }
  for (let i = 0; i < 2; i++) {
    await page.evaluate(() => window.scrollBy(0, Math.max(1200, window.innerHeight * 3)));
    await page.waitForTimeout(2200);
    await drain();
  }
  await page.waitForTimeout(1000);
  await drain();
  const clean = (text) => String(text || "")
    .replace(/[\u200b\u200c\u200d\ufeff]/g, "")
    .replace(/\s*\u2026?\s*(显示全部|阅读全文)\s*$/g, "")
    .trim();
  const state = await page.evaluate((maxAnswers) => {
    const body = document.body ? document.body.innerText : "";
    const titleEl = document.querySelector("h1.QuestionHeader-title") ||
      document.querySelector("h1.Post-Title");
    const descEl = document.querySelector(".QuestionRichText");
    const answers = [];
    for (const item of document.querySelectorAll(".AnswerItem")) {
      const authorEl = item.querySelector(".AuthorInfo-name");
      const contentEl = item.querySelector(".RichContent-inner");
      const voteEl = item.querySelector(".VoteButton--up") ||
        item.querySelector("[class*='VoteButton']");
      const timeEl = item.querySelector(".ContentItem-time");
      const moreBtn = item.querySelector(".ContentItem-moreButton");
      answers.push({
        author: String((authorEl && authorEl.textContent) || "").trim(),
        content: String((contentEl && contentEl.innerText) || "").trim(),
        vote: String((voteEl && voteEl.textContent) || "").trim(),
        answered_at: String((timeEl && timeEl.textContent) || "").trim(),
        truncated: !!moreBtn,
      });
      if (answers.length >= maxAnswers) break;
    }
    if (!answers.length) {
      const articleEl = document.querySelector(".Post-RichText") ||
        document.querySelector("article .RichText");
      if (articleEl) {
        const authorEl = document.querySelector(".AuthorInfo-name");
        const voteEl = document.querySelector(".VoteButton--up") ||
          document.querySelector("[class*='VoteButton']");
        const timeEl = document.querySelector(".ContentItem-time");
        answers.push({
          author: String((authorEl && authorEl.textContent) || "").trim(),
          content: String(articleEl.innerText || "").trim(),
          vote: String((voteEl && voteEl.textContent) || "").trim(),
          answered_at: String((timeEl && timeEl.textContent) || "").trim(),
          truncated: false,
        });
      }
    }
    return {
      final_url: location.href,
      title: String((titleEl && titleEl.textContent) || "").trim(),
      description: String((descEl && descEl.textContent) || "").trim(),
      page_title: String(document.title || ""),
      body_len: body.length,
      answers: answers,
      login_wall: !titleEl && /登录知乎|扫码登录|账号登录|注册知乎/.test(body + document.title),
      risk: /安全验证|异常流量|captcha/i.test(body + document.title),
    };
  }, MAX_ANSWERS);
  try { await page.cdp("Network.disable"); } catch (e) {}
  // Zero-width chars and zhihu's trailing "…显示全部"/"阅读全文" tokens are
  // page chrome, stripped in node scope (clean() is not visible inside
  // page.evaluate's browser context).
  const answers = state.answers.map((a) => ({
    author: clean(a.author),
    content: clean(a.content),
    vote: clean(a.vote),
    answered_at: clean(a.answered_at),
    truncated: a.truncated,
  }));
  const emit = (payload) => console.log("__AIR_JSON__" + JSON.stringify(payload));
  if (state.login_wall) {
    emit({ error_class: "NEED_CREDENTIAL", reason: "login_wall",
           final_url: state.final_url, page_title: state.page_title });
  } else if (state.risk && !state.title) {
    emit({ error_class: "PLATFORM_BLOCKED", reason: "risk_control_page",
           final_url: state.final_url, page_title: state.page_title });
  } else if (!state.title) {
    // No question title rendered: the SPA shell never hydrated (spike nav #1
    // showed exactly this signature: tab title set, 961-char body, 0 answers).
    emit({ error_class: "UPSTREAM_BROKEN", reason: "page_shell_not_rendered",
           final_url: state.final_url, page_title: state.page_title,
           body_len: state.body_len, captured: captured });
  } else {
    emit({
      question: { title: clean(state.title), description: clean(state.description) },
      answers: answers,
      answer_count: answers.length,
      final_url: state.final_url,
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
RAW=$(cat "$TMP_OUT")
rm -f "$TMP_OUT"
OUT=$(air_extract_json "$RAW")
if [ -z "$OUT" ]; then
  echo '{"error_class":"UPSTREAM_BROKEN","reason":"bridge_output_missing"}'
  exit 2
fi
echo "$OUT"
