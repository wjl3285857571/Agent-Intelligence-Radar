# 登录态搜索通道 fixture（2026-12-02）

本目录只放「登录态搜索通道」的离线样本，两类，**用途不同，不许混用**：

## 1. 匿名样本 `*_anonymous.json`（captured）

真实抓取，`_source` 里逐条写明 URL、抓取日期（2026-12-02）、HTTP 状态与抓取说明。
它们只证明**未登录时上游返回什么**（登录墙 / 拦截页 / 404），用来给登录态门做离线依据。

| 文件 | 平台 | 抓取结果 |
|------|------|----------|
| `zhihu_anonymous.json` | 知乎搜索 | `GET /api/v4/search_v3?...` → HTTP 403，`{"error":{"need_login":true,"code":40353}}` |
| `xueqiu_anonymous.json` | 雪球 | `GET /k?q=茅台` → HTTP 200，服务端直出的登录墙「登录后即可使用搜索」+ `SNOWMAN_ANTI_CRAWL.search=true` |
| `reddit_anonymous.json` | Reddit | `GET /search.json?...` → HTTP 403 拦截页（非 listing JSON）；`old.reddit.com` 另测为 302 |
| `xiaoyuzhou_anonymous.json` | 小宇宙 | `GET /search?q=` 与 `/search?keyword=` → 均 404（网页端无搜索路由） |

## 2. 契约样本 `*_session.json`（contract）

**不是上游真实响应。** 上游成功响应需要登录态，离线测试未捕获真实响应（见上表的匿名结果）。
这些文件是 AIR 桥契约（`{"results":[...], "authenticated": true, ...}`）的样本，
只用于离线验证通道的契约校验与行映射；标题带「示例」、作者与 ID 都是占位。

判定规则：`_fixture` 字段为 `captured_anonymous` 或 `contract_sample`；后者不允许
在任何报告里被描述成「真实样本」。

## 为什么不给另外五家做 fixture

小宇宙网页端没有搜索路由（404 实测）；LinkedIn / BOSS 直聘 / Facebook / Instagram
这些站点不做匿名出站抓取（风控与条款风险最高）。拿不到可信样本就不编 fixture、不硬写通道，
交付时只交 spike 笔记，不注册通道、不编 fixture。
