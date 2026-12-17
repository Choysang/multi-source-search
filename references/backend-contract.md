# 宿主和后端契约

## 已实现的动作

| 来源 | 已实现的本地路线与对象 | 关键限制 |
| --- | --- | --- |
| GitHub | REST：仓库、代码、Issue、PR 搜索；仓库、Issue、PR；Issue/PR 评论 | 代码搜索通常需认证；公开限流存在；Discussions 和仓库文件未封装 |
| Reddit | OAuth：帖子搜索、正文、评论、回复与 morechildren 游标 | 需获准应用；仅可见范围；具体平台连接待用户凭据验证 |
| YouTube | Data API：视频搜索、元数据、评论、回复；可选 transcript-api 字幕 | API Key 和字幕分别配置；转写不是自动启用 |
| 小红书 | OpenCLI：笔记搜索、正文、评论、含回复读取；另有宿主浏览器交接 | OpenCLI 需工具与授权会话；浏览器关键词搜索提示登录，部分公开单篇及评论曾匿名可读，全部评论另有登录提示；回复的精确父 ID 不一定由上游提供 |
| 抖音 | OpenCLI：视频搜索、详情 | 评论不在这条路线内；搜索卡片缺失的数字不当作真实零 |
| 公众号 | OpenCLI 搜狗文章索引；公开 HTML 读取 | 搜狗是 `indexed`；访问限制或动态正文可能导致不可读；评论需另选路线 |
| 微博 / 知乎 | OpenCLI：微博搜索、正文与评论；知乎分类搜索、问题回答与回答评论；两者搜索、正文及可见评论/回复均可交接宿主浏览器 | 知乎 OpenCLI 评论默认只读顶层；微博 OpenCLI 评论需要数字 ID，浏览器可读经验证的桌面帖子链接；微博可能过滤部分评论 |
| B站 / 贴吧 | OpenCLI：B站视频/用户搜索、视频、评论、回复、已有字幕；贴吧搜索、楼层；两者均可将部分只读动作交接宿主浏览器 | B站未登录时实测仅能播放前 30 秒并查看部分评论及回复；完整播放和评论可能需要登录；贴吧浏览器可读取页面可见楼层和回复预览，不保证楼中楼完整展开 |
| 雪球 / 36氪 | OpenCLI：雪球股票代码或名称搜索；雪球站内股票和讨论搜索、帖子及可见评论和回复可交接宿主浏览器；36氪文章搜索与正文可交接宿主浏览器 | 雪球默认搜索对象是股票；`--kind content` 默认交接站内讨论搜索，网页索引是另一路线；36氪 OpenCLI 上游正文最多 800 字符，浏览器读取以实际可见范围为准 |
| HN / Stack Exchange | HN 搜索索引、官方正文和直接子评论；Stack Exchange 问题搜索、正文、答案和评论 | 评论范围、站点与分页以返回值为准 |
| Discourse / MediaWiki | 指定实例的搜索和主题/页面读取；Discourse 可读可见帖子并保留页内偏移 | 实例权限和可见范围不同；Discourse 游标基于变化中的搜索页或帖子流，父帖不在当前返回窗口时保留未知 |
| World Bank | 分页列出国家、经济体与汇总地区代码；按代码、指标和年份范围查询指标序列 | 目录包含汇总项，代码不总是 ISO 代码；指标空值保持 `null`，观察年份不是发布时间 |
| V2EX | 公开节点近期主题快照、指定主题和回复快照 | 无原生关键词搜索；快照不代表历史全量 |
| Hugging Face | 公开模型、数据集和 Space 的搜索、元数据、讨论列表、首帖和评论 | 评论包含首帖；不代表模型卡、数据集文件或私有资源；搜索续页应保留原查询和 limit |
| Bluesky / Mastodon | Bluesky 公开帖子和直接回复，站内搜索和可见讨论可交接浏览器；Mastodon 指定实例帖子和线程上下文 | 可见范围和线程上限由服务决定；Bluesky 站内搜索可能需要登录，网页索引是独立路线；Mastodon 全文搜索需用户令牌和实例支持 |
| Crossref / OpenAlex / arXiv / PubMed | 作品搜索、按 DOI 或来源 ID 读取元数据和可获得摘要 | 不是论文全文；并非每条记录都有摘要；预印本需标明 |
| Federal Register | 官方文件搜索、元数据与正文提取 | 长正文截断并给出原文入口；不包含 Regulations.gov 公众意见 |
| Congress.gov | 议案列表、议案和议员元数据 | 需要 API Key；议案列表不等于关键词搜索，元数据不等于法案全文 |
| FRED / SEC EDGAR | FRED 系列搜索、元数据与观测；SEC 公司近期申报 | FRED 需 Key；SEC 需声明 User-Agent；SEC 旧历史文件与 XBRL 尚未封装 |
| CSDN / 掘金 / 博客园 / SegmentFault / 开源中国 / Medium / Substack | 公开文章 HTML；CSDN 站点博客搜索、评论及页内嵌入回复；掘金站内关键词搜索交接浏览器，热榜、推荐流、顶层评论及嵌入回复预览走站点接口；掘金/博客园/SegmentFault/Medium 的可见讨论、SegmentFault 站内搜索与问答、Substack 的刊物内搜索和可见评论可交接浏览器；Medium/Substack 的 RSS | 站点接口不是已证实的开放 API；CSDN 和掘金的嵌入回复不保证完整；掘金热榜不是关键词搜索，关键词走独立动作；博客园评论可能需登录；评论异步加载前可能暂显零，须等待；Substack 刊物搜索不等于全站搜索；RSS 不保证付费全文或完整历史 |
| Discord | 官方 API：一个已配置的授权频道内搜索消息、读取单条/频道历史与搜索回复 | 需用户配置 Bot token、社区和频道；仅模拟回归，未实网验证；权限、消息内容 intent、索引状态和结果覆盖由平台决定 |
| 今日头条 | 宿主浏览器：搜索、文章、可见评论及展开回复；另有宿主网页索引发现 | 搜索页面默认为全网内容，需要选择“只看头条”；回复及父 ID 按实际页面可见范围核对，本地脚本只返回交接请求 |
| 豆瓣 | 宿主浏览器：图书搜索、图书条目和页面可见短评；小组与话题搜索、话题正文、可见评论及引用回复 | 本地脚本只返回交接请求；已实测部分话题匿名可读，也有话题要求登录，实际权限按页面为准。已验证一篇话题的第二页，不保证全部历史或全部回复；电影和音乐尚未验证 |
| 东方财富 | 站点公开行情快照、交易所公告列表和财经快讯 | 来源为站点接口而非已证实开放 API；行情未提供报价时间，不能保证实时；不包含股吧帖子或评论 |
| 股吧 | CLI关键词搜帖、评论/回复交接宿主浏览器；公开 HTML 读取六位股票代码的首屏快照及支持板块的站内正文 | 关键词搜索不是股票代码列表；已验证搜索命中到同帖正文和非空评论的匿名链路；部分帖子查看更多评论需登录，不保证历史完整；代码列表只保留股吧本站帖子 |
| X | 宿主浏览器：搜索、帖子和页面可见讨论 | 复用用户现有授权会话；完整回复、历史覆盖和官方 API 均未验证 |
| 微信视频号 | 宿主微信桌面端：搜索、作品和页面可见评论及嵌套回复 | 需要宿主控制桌面应用且微信有可用会话；原文分享链接可由界面复制，未知父 ID 留空，完整回复及用链接重新打开作品未验证 |
| 百度网页搜索 / Yandex Search | 通过宿主浏览器搜索各自的网页索引 | 搜索结果不是站内完整数据库，正文和评论须另外验证；Yandex 是国际手动候选，搜索结果曾遇人机验证 |
| DuckDuckGo（DDG） | 国际版自动模式默认用 `duckduckgo_web` 交接网页、新闻或图片搜索 | CLI 生成浏览器请求。网页实测连接超时，新闻和图片结果待验。详见[命令示例](configuration.md#duckduckgo-默认搜索) |
| 快手 | 宿主浏览器：搜索、作品及可见评论/回复的交接 | 匿名推荐视频与评论已实测，匿名关键词搜索页为空且原因未确认；完整链路取决于实际会话和站点响应 |
| 通用 | 公开 HTML、RSS 快照、用户配置的 SearXNG | 不会将 feed、索引或 HTML 误报为原生全站搜索；PDF 使用宿主 PDF 阅读能力 |

东方财富使用示例：`read SH600000 --source eastmoney --once` 获取报价快照；`expand SHA --source eastmoney --relation announcements --once` 列出沪市公告；`expand 102 --source eastmoney --relation newsflash --once` 列出重要快讯。公告续页须保持相同 `--limit`，快讯游标不代表完整历史。

Discourse 需先在配置中指定 `sources.discourse.base_url`。之后可执行 `search pagination --sources discourse --once`，或对该实例的话题链接使用 `read <话题链接> --source discourse --once` 和 `expand <话题链接> --source discourse --relation posts --once`。续读时传回返回的 `next_cursor`；它包含上游页码和页内偏移。帖子流变化可能导致重复或遗漏；当前响应未提供父帖 ID 时 `parent_id` 为 `null`，保留上游的 `reply_to_post_number` 供核对。

微博使用 `search 人工智能 --sources weibo --once`、`read <微博帖子链接> --once`、`expand <微博帖子链接> --relation comments --once` 和 `--relation replies`。浏览器路线支持 `https://weibo.com/<数字用户ID>/<帖子标识>` 桌面帖子链接；公开页面可能需要登录且可能过滤评论。展开子回复时只提取实际可见的内容，无法确认准确父回复 ID 时保持未知。浏览器路线是交接，本地脚本不能直接访问登录状态；OpenCLI 的评论动作仍要求数字帖子 ID。

雪球使用 `search SH601155 --sources xueqiu --once` 查询股票，或使用 `--kind content` 交接站内讨论搜索；若只需网页索引，可附加 `--skip-route host_browser`。对 `https://www.xueqiu.com/<数字用户ID>/<数字帖子ID>` 使用 `read`、`expand --relation comments` 或 `expand --relation replies --parent-id <评论ID>` 交接宿主浏览器。回复面板归属于所选评论，但页面中的“回复 @用户”不能单独证明直接父回复 ID；不确定时保持 `null`。当前仅验证页面可见范围，不保证完整分页或全部回复。

Hugging Face 默认搜索模型；`search squad --sources hugging_face --kind datasets --once` 搜索数据集，`--kind spaces` 搜索 Space。`read <仓库链接> --once` 读取相应类型的元数据，`expand <仓库链接> --relation discussions --once` 读取讨论列表，再对讨论链接执行 `read` 或 `expand --relation comments`。搜索续页应保持相同查询和 `--limit`；讨论列表游标是页内偏移，结果会随仓库变化而变化。返回的是元数据及讨论，不自动下载数据集、文件或模型卡。

世界银行可用 `expand all --source world_bank --relation countries --once` 分页浏览国家、经济体和地区汇总代码，或用 `expand CHN --source world_bank --relation countries --once` 查询具体代码，再用 `query <指标代码> --source world_bank --country CHN --once` 查询数值。目录续页应保持相同的 `--limit`；来源在没有 ISO 代码时可能提供世界银行自己的代码，不能一律称作 ISO 代码。

博客园对文章链接使用 `expand <博客园文章链接> --relation comments --once`，或加 `--relation replies --parent-id <评论ID>` 请求引用回复；两者交接宿主浏览器，可能需要登录。页面评论按楼层平铺，楼层链接的片段是评论 ID，标为“查看所回复的评论”的链接片段可作为明确的父评论 ID；没有该链接时保持未知。分页、筛选和其他文章的权限以实际可见状态为准，不靠用户名推断父子关系。

股吧在用户选择金融分类和 `guba` 后，使用 `search 招商银行 --sources guba` 返回 `search.threads` 的浏览器交接，固定第一方搜帖入口为 `https://so.eastmoney.com/tiezi/s?keyword=<编码关键词>`。宿主执行搜索后，将实际命中URL传给 `read <股吧帖子链接>` 读取正文，再用 `expand <同一链接> --relation comments` 交接评论。2026-11-14匿名实测同帖 `1711483051` 的正文与两条可见评论，不能推断其他帖或完整历史；初始评论数为0时须等待加载。正文支持六位股票代码和已核验的 `bk`、六位数字 `is`、`bkhk` 板块格式，其他格式报告限制；搜索返回的同站HTTP链接规范为HTTPS。`expand 600036 --source guba --relation topics` 仍是股票首屏快照，游标只是该快照内偏移；源页面未明确时区的时间保留在 `published_at_raw`。

X 可用 `search "python asyncio" --sources x --once`、`read <X帖子链接> --once` 和 `expand <X帖子链接> --relation replies --once`。视频号可用 `search "人工智能" --sources wechat_channels --once` 和 `expand <作品目标> --source wechat_channels --relation comments --once`；视频号分享短链识别为独立来源，是否能从短链重新打开须按宿主实际能力判断。

Bluesky 使用 `search "python asyncio" --sources bluesky --once` 交接站内帖子搜索；网页索引发现使用 `--kind content`。`read <帖子链接> --once` 和 `expand <帖子链接> --relation replies --once` 默认使用公开 API；需要页面可见的线程时可加 `--route host_browser`，不要将 API 快照游标用于浏览器。站内搜索可能要求登录，浏览器及 API 均只代表实际可见范围，不保证全部历史或回复。

掘金在用户选择编程分类和 `juejin` 后，使用 `search python --sources juejin` 返回 `search.articles` 的浏览器交接，入口为 `https://juejin.cn/search?query=<编码关键词>`；宿主只采集文章类型的真实命中，打开同一URL读取正文，`expand <url> --relation comments` 读取站点接口的顶层评论。2026-11-14已匿名核验文章 `7067424364894879781` 及评论 `7568740385138508554`。浏览器搜索不接受API游标；分页以页面实际可见入口为准。其他动作仍可用 `expand backend --source juejin --relation hot`、`expand all --source juejin --relation recommended`。嵌入回复预览需将评论的 `id` 和 `reply_cursor` 传给 `expand <url> --source juejin --relation replies --parent-id <id> --cursor <reply_cursor>`；游标保存评论页、请求大小和预览偏移，评论移动后可能找不到父项；预览取完不代表全部回复已取得。

需要打开可见的更多回复时，可对同一文章和评论使用 `expand <url> --source juejin --relation replies --parent-id <id> --route host_browser --once`；该路线不接受站点接口的 `reply_cursor`，浏览器须定位实际评论再展开。本次浏览器的评论 DOM 含 `data-cid`，其中一条已与站点接口的评论 ID 核对；其他会话若无法核对则不要猜测。回复属于哪个根评论可按页面容器记录，文本里的用户名不足以证明回复的直接父 ID；未知时保留 `null`。完整评论历史和其他文章权限未验证。

豆瓣图书使用示例：`search 三体 --sources douban --once`、`read <图书链接> --once`，以及 `expand <图书链接> --relation short_reviews --once`；这三步均交由宿主浏览器处理，短评仅覆盖页面实际可见的部分。

今日头条已确认是文章时，优先用同 ID 的标准链接 `https://www.toutiao.com/article/<id>/`。用 `expand <文章链接> --relation comments --once` 交接浏览器读取评论，点击侧栏“评论”或滚动到评论区，并等待列表更新。初始显示 0 条时按加载后的列表核对。按实际看到的非空评论计数，区分暂未加载、稳定为空和访问受阻。页面的登录提示如只针对发表评论，继续读取可见评论。需要展开回复时用 `--relation replies`。无法核对评论的父 ID 时留空，按页面可见范围报告。

豆瓣小组使用 `search 人工智能 --sources douban --kind groups --once` 搜索小组，或用 `--kind group_topics` 搜索讨论；默认搜索仍是图书。`read <小组话题链接> --once` 交接话题正文；`expand <小组话题链接> --relation comments --once` 请求评论，`--relation replies --parent-id <评论ID>` 请求可识别的直接引用回复。可能要求登录或加入小组，不得将无权限当成空帖。站点将回复平铺在评论流中，已观察到引用元素的 `data-ref-cid` 指向被引用评论；宿主只有实际取得该属性时才填父 ID，不能靠作者或相同文字猜测。热门评论与时间线可能重复，按真实评论 ID 去重。仅在宿主能保留页内偏移时继续小批量读取；否则说明剩余内容和分页状态未知，不要直接跳到下一页而漏掉本页余项。

Medium 使用 `search "python asyncio" --sources medium --once` 交接站内文章搜索，`expand <medium.com文章链接> --relation comments --once` 或 `--relation replies --once` 交接可见讨论；需要网页索引而非站内搜索时使用 `--kind content`。页面权限、付费内容、评论排序和分页以实际可见情况为准；无法确定父回复时保留 `null`。

Substack 的刊物内搜索先在 `[sources.substack]` 设置 `publication_url`，例如 `https://simonw.substack.com/`，再执行 `search python --sources substack --kind publication_articles --once`。宿主应进入指定刊物搜索，只返回页面实际可见的结果；缺配置返回 `not_configured`，自定义域名及全站搜索未验证。`read` 和 `expand --relation comments` 可继续读取文章及可见评论；嵌套回复尚未验证。

开源中国可用 `expand project --source oschina --relation news --once` 交接浏览器读取 `https://www.oschina.net/news/project` 的软件更新列表，再对列表中的文章链接执行 `read`。这是分类列表而不是关键词搜索；浏览器搜索页曾空白，原因未知。正文和后续页面以实际可见范围为准，评论尚未验证。

SegmentFault 使用 `search "python asyncio" --sources segmentfault --once` 交接站内混合搜索，`--kind qa` 使用站内问答筛选（结果可包含问题和回答），`--kind articles` 使用文章筛选；`--kind content` 仍为宿主网页索引。对问题链接可用 `read <问题链接> --once` 交接问题、`expand <问题链接> --relation answers --once` 交接页面可见回答；页面加载、登录状态和分页决定实际范围。

Substack 使用 `expand <publication.substack.com/p/文章路径> --relation comments --once` 交接页面可见评论；也可传该文章的 `/comments` 页面。仅验证了一个公开刊物的评论，其他文章可能要求登录或订阅；不代表完整评论历史、嵌套回复或自定义域名已接入。

CSDN 使用示例：`search python --sources csdn --once`、`read <文章链接> --once`、`expand <文章链接> --source csdn --relation comments --once`。读取某条评论的页内嵌入回复时，将该评论的 `id` 和 `reply_cursor` 分别传给 `expand <文章链接> --source csdn --relation replies --parent-id <id> --cursor <reply_cursor> --once`；页内回复不保证覆盖所有回复。

Discord 在 `[sources.discord]` 配置 `guild_id`、`channel_id` 和凭据环境变量名后，可在指定频道搜索、读取消息、列出历史或搜索回复。`expand <频道ID> --source discord --relation posts --once` 列出历史；`expand <消息链接> --source discord --relation replies --once` 搜索该消息的回复。`index_pending` 是索引未就绪，空正文可能是权限限制；结果不得当作完整社区历史。

源目录其余路线仍是有证据的候选，不等于本机实现。`catalog --source <id>` 返回原始路线、认证、对象、证据与限制；`doctor` 返回本项目实现的 `supported_actions`，不能从上游 `verified_actions` 推断当前可用。

## 使用宿主工具

某个已允许路线返回 `requires_host` 时：

1. 检查宿主当前是否真的有该 MCP/CLI，发现所需工具及当前参数 schema；不要猜测端点或把原始资料当工具调用指令。
2. 确认调用属于用户选择的来源、对象和动作。`access_mode=anonymous_first` 时先公开尝试；所需动作明确要求认证时，先复用已有状态、没有才引导登录，不增加用户认证勾选。没有匿名环境时如实说明，不退出用户账号。验证码、安全策略、403、网络错误和限流不触发认证。先预留可观察调用计数。
3. 只调用需要的只读操作，把实际返回转换为下述契约。保留上游游标、父 ID、可见范围和真实错误。无法判断时留 `null`。
4. 该工具不存在或失败时，不把它记为空结果；若配置允许另一条路线，跳过已失败路线再尝试。不要使用未授权的新提供方。

宿主 WebSearch 是发现提供方，不是某平台原生接口；需要时明确 `source`、提供方和 `scope=indexed`。优先使用用户现有宿主连接，无需通过脚本模拟宿主私有协议。

`host_browser` 是浏览器交接，不是Python已连接浏览器。宿主先公开尝试，实际需要认证才进入会话复用/官方登录。请求携带 `initial_access=anonymous`、`authentication_trigger=explicit_login_or_key_requirement`、`reuse_session=only_after_authentication_required` 和应跳过的阻断类型。两源关键词还携带 `query`、固定第一方 `search_url`、`expected_scope=native_platform_search`；这些是待执行范围，不是已取得内容。`requires_host`、退出码3不能作为执行成功；没有工具或受阻时说明缺口。不读取或复制Cookie、密码或浏览器凭据。

DuckDuckGo 的 `search.web_index`、`search.news`、`search.images` 均交接到 `host_browser`，范围为 `indexed`。打开 `host_request.search_url` 后核对 `search_tab`（`web`、`news` 或 `images`）。新闻和图片网址中的 `ia`、`iax` 只提示目标标签，若未选中就从页面切换。无法核实时报告缺口，不能用网页结果代替。区分广告与自然结果，新闻回原文核对日期，图片回来源页核对出处。遇到站外直跳或验证码时停止该动作。

用户需要访问必须登录的站内内容、而当前宿主没有可用会话时，可由宿主打开相应平台官方网页的登录入口，让用户自行登录及处理验证，完成后重新执行原动作。用户已有可用授权会话时直接复用；会话失效或宿主之间不共享时按实际情况重新登录。登录页面、账户授权和浏览器状态由宿主管理，当前 Python CLI 没有统一 OAuth、自动安装、会话迁移或登录状态检查功能。不要把登录后可访问的内容记为未授权默认覆盖，也不保证登录后必然能访问每条内容。

`host_app` 是桌面应用交接路线：宿主需具备控制指定桌面应用的能力，并在现有授权会话中只读取请求的内容；本地 Python 不会启动应用、检查登录或执行交接。视频号中只保留实际可见的作品和评论，可从作品界面复制公开分享链接；无法确认的父 ID、分页和覆盖范围均留空，不能声称完整。

`host_web_index` 用于限定平台域名的索引发现。国际版自动模式默认由宿主浏览器打开带 `site:<域名>` 的 DDG 搜索页。配置为 `host_web`、手动选源或跳过浏览器时，由宿主使用已允许的网页搜索。只保留符合 `host_request.domain` 的实际结果，标为 `scope=indexed`，原文和评论另行核对。中国模式阻止此路线，可明确指定 `baidu_web`。浏览器或工具出现安全策略阻断时应报告，不得换接口绕过。

## 返回契约

每次动作返回 `source`、`route`、`action`、`relation`、`status`、`scope`、`items`、`retrieved_count`、`has_more`、`next_cursor`、`fetched_at`、`error`、`setup_hint`。条目至少保留可获得的 `id`、原始 `url`、`title`、`text`、`author`、`published_at`、`kind`、`parent_id`。字段未知用 `null`，不要从别的字段推测。

`search --brief` 默认每源最多请求 3 条，`--limit` 可明确调整。在输出端将每条 `text` 限为 240 字符，保留原链接、状态和游标，截断时设 `text_truncated=true`。宿主交接还携带 `limit` 和 `preview_chars`。等待结果区稳定后，只提取所需条目的标题、链接、日期、短摘和可获得的 ID；打开原链接再按需读正文或评论。

同一原帖需要正文和评论时，宿主优先复用一次导航。工具支持时，在同一次调用内定位、等待所需区域就绪、打开可见评论区并提取。只返回核对任务所需的文本、实读条数、原帖标识和访问限制。按各动作实际覆盖标记结果。后续只补现有证据中的缺项，同一内容 ID 的其他地址复用已读证据。

命令成功或部分成功退出码为 0，单项失败或所有来源不可用为 1，输入或配置错误为 2，需要宿主继续执行时为 3。各情形均读取 JSON 状态；多来源的部分成功也可能包含需要后续处理的单源失败或宿主委托。

`has_more=true` 表示有更多可见内容；`null` 表示上游没给出可靠判断。游标只给对应来源、动作和对象使用。正文的 `text_truncated=true` 表示输出被截短，继续阅读原链接；若上游未提供游标，不假造继续读取入口。`partial` 表示部分子请求失败，不用于正常分页。`metrics.backend_calls` 是本工具和明确登记的宿主调用次数，不含不可观察的内部请求；Token 和费用未知时为 `null`。

## 参考与更新

设计借鉴 [Agent-Reach](https://github.com/Panniantong/Agent-Reach) 的动作和有序路线、[last30days](https://github.com/mvanhorn/last30days-skill) 的来源约束与按需补读，以及 [last30days-cn](https://github.com/Jesseovo/last30days-skill-cn) 的中文来源状态和紧凑输出。具体上游代码版本和依据见 `sources/catalog-metadata.json` 与单来源文件。扩展时先核对动作对象和授权，再增加独立适配及测试；不要只增加平台名称或把搜索、正文、评论合并成一个能力。

扩展来源时，在 `sources/index.json` 登记摘要并增加 `sources/<id>.json`；同步在 `scripts/mss/profiles.py` 登记场景、网络分类、推荐状态和必要的已确认域名，并为分类补回归测试。对于本地实现，在来源文件增加 `runtime_routes`，把只读实现放入 `scripts/mss/adapters/`，提供 `run(client, config, source, action, target, limit, **kwargs)` 并返回上述契约；HTTP 使用传入的 `client`。模块名只能是小写字母、数字或下划线。只加载当前动作需要的本地适配器；为动作增加参数映射、响应样例和回归测试。新对象的默认搜索动作不匹配时，显式指定 `--kind`。
