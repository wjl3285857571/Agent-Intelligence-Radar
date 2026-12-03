"""平台适配：登录页、检测页与「已登录」判据。

判据的取法（2026-12-03 在本机 Ego Lite 会话上实测校准）：**只认登录后才渲染的元素**。

- X：``SideNav_AccountSwitcher_Button``（左下角账号切换）与发帖按钮，登录后才出现；
  未登录访问 ``/home`` 会被送到登录页（``input[name="text"]``）。
- 小红书：导航里的「发布 / 我」与 ``a[href*="/user/profile/"]``，登录后才有。
- 抖音：``a[href*="/user/self"]``（我的面板）与 ``[data-e2e="im-entry"]``（消息入口），
  登录后才有；未登录只有「登录」按钮。

判据不读 cookie、不碰账号设置、不提交任何表单 —— 只读渲染后的 DOM 标记。
"""

from dataclasses import dataclass

# 平台名归一：别名 → 规范名。规范名同时是 profile 目录名。
_ALIASES = {
    "x": "x",
    "twitter": "x",
    "xiaohongshu": "xiaohongshu",
    "xhs": "xiaohongshu",
    "douyin": "douyin",
    "linkedin": "linkedin",
    "facebook": "facebook",
    "fb": "facebook",
    "instagram": "instagram",
    "ig": "instagram",
    "boss": "boss",
    "zhipin": "boss",
    "bosszhipin": "boss",
    "liepin": "liepin",
    "xianyu": "xianyu",
    "goofish": "xianyu",
    "maimai": "maimai",
}

# 猎聘：2026-12-04 校准的是**游客侧**——游客能读前几条 JD，配额用完后职位详情页
# 统一重定向到 ``wow.liepin.com`` 的登录落地页（搜索页不受影响）。正信号
# （user_avatar / resume_entry）按「登录后才有账号区与我的简历入口」写，
# **没有**在登录态实测校准过；判据失效时的表现是「检测不出已登录」，
# 不会误判成已登录。


@dataclass(frozen=True)
class PlatformSpec:
    """一个平台的登录检测判据。"""

    name: str
    login_url: str
    check_url: str
    #: 在页面里执行的 JS 函数体：返回 ``{final_url, signals:{...}}``。
    detect_js: str
    #: 哪些 signal 为真就判定「已登录」。
    login_signals: tuple


_X_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      account_switcher: has('[data-testid="SideNav_AccountSwitcher_Button"]'),
      compose: has('[data-testid="SideNav_NewTweet_Button"], a[href="/compose/post"]'),
      login_form: has('input[name="text"]') || /sign in to x|log in to x|sign up to see/i.test(body),
    },
  };
"""

_XHS_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  const nav = document.querySelector("#global-nav, .side-bar, nav");
  const navText = nav ? String(nav.innerText || "").slice(0, 300) : "";
  return {
    final_url: location.href,
    signals: {
      profile_link: has('a[href*="/user/profile/"]'),
      publish_nav: /发布/.test(navText),
      login_form: /登录后查看|扫码登录|登录即代表/.test(body.slice(0, 800)),
    },
  };
"""

_DOUYIN_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      self_link: has('a[href*="/user/self"]'),
      im_entry: has('[data-e2e="im-entry"]'),
      login_form: /登录后查看|扫码登录/.test(body.slice(0, 400)),
    },
  };
"""

# LinkedIn / Facebook / Instagram 的判据按**登录后才渲染的元素**写：三家在
# 游客态都会渲染登录表单或注册墙，只有带会话时才出现「我的 / 发帖 / 消息」这类
# 入口。2026-12-04 只校准了游客侧（登录表单存在、正文/目录可读），正信号
# （global_nav_me / account_menu / home_icon）**没有**在登录态实测校准过——
# 本机没有这三个平台的登录态。判据失效时的表现是「检测不出已登录」，
# 不会误判成已登录，所以不影响取数通道。
_LINKEDIN_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      global_nav_me: has('img.global-nav__me-photo, button.global-nav__primary-btn[aria-label*="我"]'),
      feed_composer: has('[data-test-id="share-box"], .share-box-feed-entry__trigger'),
      login_form: has('input[name="session_key"]') || /登录领英|Sign in to LinkedIn|Join LinkedIn/i.test(body.slice(0, 600)),
    },
  };
"""

_FACEBOOK_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      account_menu: has('[aria-label="你的个人主页"], [aria-label="Your profile"]'),
      create_post: has('[aria-label="创建帖子"], [aria-label="Create a post"]'),
      login_form: has('input[name="email"], input[name="pass"]') || /登录 Facebook|Log in to Facebook|Log into Facebook/i.test(body.slice(0, 600)),
    },
  };
"""

_INSTAGRAM_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      home_icon: has('svg[aria-label="Home"], a[href="/direct/inbox/"]'),
      edit_profile: has('a[href*="/accounts/edit/"]'),
      login_form: has('input[name="username"], input[name="password"]') || /注册 Instagram|Log in|Sign up/i.test(body.slice(0, 400)),
    },
  };
"""

# BOSS 直聘：2026-12-04 只校准了游客侧（职位详情页 / 搜索页都 302 到
# /web/user/ 登录页，页面文案「微信扫码 安全登录」「验证码登录/注册」）。正信号
# （user_nav / avatar）按登录后才有顶部导航与账号头像写的，**没有**在登录态实测
# 校准过 —— 本机没有 boss 登录态。判据失效时的表现是「检测不出已登录」，不会
# 误判成已登录。
_BOSS_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      user_nav: has('a[href*="/web/geek/chat"], a[href*="/web/geek/recommend"]'),
      avatar: has('.nav-figure, .user-nav, [class*="user-nav"]'),
      login_form: /^\/web\/user\//.test(location.pathname)
        || /微信扫码 安全登录|验证码登录\/注册|扫码登录/.test(body.slice(0, 800)),
    },
  };
"""

_LIEPIN_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      user_avatar: has('.user-avatar, [class*="user-info"], a[href*="/user/center"]'),
      resume_entry: /我的简历|简历刷新|谁看过我/.test(body.slice(0, 1500)),
      login_form: /^(wow\.)?liepin\.com$/.test(location.hostname) && /\/t\d+\//.test(location.pathname)
        || /登录\/注册|扫码登录|获取验证码/.test(body.slice(0, 800)),
    },
  };
"""

# 闲鱼（goofish.com）：2026-12-04 校准了**两侧**。
#
# * 游客态：首页「猜你喜欢」能渲染，但搜索页不渲染结果（只剩筛选条 + 「加载中...」），
#   商品详情页 XHR 直接失败（页面显示「网络不见了」）。`user_entry` / `my_page` 都
#   不成立，`login_form` 命中（顶栏 a[href*="/login"] + 「立即登录 / 登录后可以更懂你」）。
# * 登录态（`air login xianyu` 后实测）：`a[href*="/personal"]` 出现
#   → `user_entry=true`；**但 `login_form` 仍然命中**（页面里还留着一个 SEO 用的
#   「登录」链接），所以负信号不能单独当「未登录」判据 —— 只用正信号，且它们
#   只在未登录时为假（失效表现为「检测不出已登录」，不会误判成已登录）。
_XIANYU_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      user_entry: has('a[href*="/personal"], a[href*="/my"], [class*="user-info"], [class*="userInfo"]'),
      my_page: /我的闲鱼|我的订单|个人中心/.test(body.slice(0, 1500)),
      login_form: has('a[href*="/login"]')
        || /立即登录|扫码登录|登录后可以更懂你/.test(body.slice(0, 1200)),
    },
  };
"""

# 脉脉（maimai.cn）：2026-12-04 两态实测校准。
# * 游客态：任何 web 页面（包括 ``/web/search_center``）都 302 到
#   ``/platform/login``（页面文案「扫码登录更便捷 / 获取验证码 / 登录/注册」）。
# * 登录态（本机 ego 会话，实测）：``https://maimai.cn/`` 是营销首页，登录后顶部
#   导航仍会出现账号名 ``span[class*="viewerName"]``（外层
#   ``div[class*="viewer"]`` / ``div[class*="headerActions"]``，类名带 hashed
#   前缀如 ``WebsiteLayout-module-scss-module__SYvN2G__viewerName``）；app 页面
#   （``/community/home/*``）顶部则是「打开用户菜单」＋「发动态」。
# 所以正信号取 viewerName（登录后才有）+ 这些既有别名；app 页面另加 compose。
# 判据失效时的表现是「检测不出已登录」，不会误判成已登录。
_MAIMAI_DETECT = r"""
  const body = document.body ? document.body.innerText : "";
  const has = (sel) => !!document.querySelector(sel);
  return {
    final_url: location.href,
    signals: {
      user_menu: has('[class*="viewerName"], [class*="user-name"], [class*="userName"], [class*="my-center"], [class*="myCenter"]'),
      feed_nav: /职言|找人|公司点评|同事圈/.test(body.slice(0, 2000)),
      compose: /打开用户菜单|发动态/.test(body.slice(0, 1200)),
      login_form: /\/platform\/login/.test(location.pathname)
        || /扫码登录|获取验证码|登录\/注册/.test(body.slice(0, 600)),
    },
  };
"""

PLATFORMS = {
    "x": PlatformSpec(
        name="x",
        login_url="https://x.com/login",
        check_url="https://x.com/home",
        detect_js=_X_DETECT,
        login_signals=("account_switcher", "compose"),
    ),
    "xiaohongshu": PlatformSpec(
        name="xiaohongshu",
        login_url="https://www.xiaohongshu.com/",
        check_url="https://www.xiaohongshu.com/explore",
        detect_js=_XHS_DETECT,
        login_signals=("profile_link", "publish_nav"),
    ),
    "douyin": PlatformSpec(
        name="douyin",
        login_url="https://www.douyin.com/",
        check_url="https://www.douyin.com/jingxuan",
        detect_js=_DOUYIN_DETECT,
        login_signals=("self_link", "im_entry"),
    ),
    "linkedin": PlatformSpec(
        name="linkedin",
        login_url="https://www.linkedin.com/login",
        check_url="https://www.linkedin.com/feed/",
        detect_js=_LINKEDIN_DETECT,
        login_signals=("global_nav_me", "feed_composer"),
    ),
    "facebook": PlatformSpec(
        name="facebook",
        login_url="https://www.facebook.com/login",
        check_url="https://www.facebook.com/",
        detect_js=_FACEBOOK_DETECT,
        login_signals=("account_menu", "create_post"),
    ),
    "instagram": PlatformSpec(
        name="instagram",
        login_url="https://www.instagram.com/accounts/login/",
        check_url="https://www.instagram.com/",
        detect_js=_INSTAGRAM_DETECT,
        login_signals=("home_icon", "edit_profile"),
    ),
    "boss": PlatformSpec(
        name="boss",
        login_url="https://www.zhipin.com/web/user/?ka=header-login",
        check_url="https://www.zhipin.com/web/geek/job?query=python&city=100010000",
        detect_js=_BOSS_DETECT,
        login_signals=("user_nav", "avatar"),
    ),
    "liepin": PlatformSpec(
        name="liepin",
        login_url="https://www.liepin.com/",
        check_url="https://www.liepin.com/zhaopin/?key=python",
        detect_js=_LIEPIN_DETECT,
        login_signals=("user_avatar", "resume_entry"),
    ),
    "xianyu": PlatformSpec(
        name="xianyu",
        login_url="https://www.goofish.com/login",
        check_url="https://www.goofish.com/",
        detect_js=_XIANYU_DETECT,
        login_signals=("user_entry", "my_page"),
    ),
    "maimai": PlatformSpec(
        name="maimai",
        login_url="https://maimai.cn/platform/login",
        check_url="https://maimai.cn/",
        detect_js=_MAIMAI_DETECT,
        login_signals=("user_menu", "compose"),
    ),
}


def normalize_platform(value):
    """平台名归一；不是已知平台返回 ``None``（可能是 URL 或别的平台名）。"""
    key = (value or "").strip().lower()
    return _ALIASES.get(key)


def platform_spec(platform):
    """取平台判据；没有检测适配器就抛 ``KeyError``（调用方决定怎么报）。"""
    normalized = normalize_platform(platform)
    if normalized is None or normalized not in PLATFORMS:
        raise KeyError(platform)
    return PLATFORMS[normalized]


def has_login_adapter(platform):
    return normalize_platform(platform) in PLATFORMS


def confirm_only_platforms():
    """有登录页 URL、但没有登录检测判据的平台（走「打开页面 + 等用户确认」模式）。

    这些平台的 ``air login`` 只打开登录页让用户自己登、自己关窗口确认，**不自动
    判断「是否已登录」**——与 x / xiaohongshu / douyin 的自动检测判据不同。
    """
    from ..bridge.login import PLATFORM_URLS

    return tuple(sorted(name for name in PLATFORM_URLS
                        if normalize_platform(name) is None))


def login_url(platform):
    """登录页 URL：检测适配器里有就用它，否则沿用 ``air.bridge.login`` 的表。"""
    normalized = normalize_platform(platform)
    if normalized in PLATFORMS:
        return PLATFORMS[normalized].login_url
    from ..bridge.login import login_target

    return login_target(platform)
