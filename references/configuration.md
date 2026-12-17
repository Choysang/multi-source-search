# 配置与诊断

## 首次使用

先运行 `python scripts/retrieve.py profile`。首次运行 `configure`，在本地页面选择中国版或国际版，再勾选补查平台。通用渠道直接展示，专业分类默认折叠。没有配置页时使用下面的 CLI。国际版自动模式默认用 DuckDuckGo 搜索网页。站内补查仍限于选中的平台。

```text
python scripts/retrieve.py configure
python scripts/retrieve.py catalog --network china --scenario programming
python scripts/retrieve.py catalog --network china --scenario finance
python scripts/retrieve.py setup --network china --scenarios programming,finance --sources juejin,guba --routing auto
python scripts/retrieve.py search "python" --sources juejin --brief
python scripts/retrieve.py search "招商银行" --sources guba --brief
```

分类可以选 `general`、`programming`、`finance`、`business`、`academic`、`public_affairs` 的任意组合。通用类不混入掘金、CSDN、股吧、雪球等专业来源；仅在用户选择编程或金融后展示相应来源和配置。`catalog` 默认只展示已选分类，`catalog --enabled-only` 只显示已选来源；首次配置可以显式指定网络和分类预览，不会保存或启用它们。推荐候选不等于启用。`setup` 必须传 `--sources`；`--sources none` 可明确保存空选择，未选来源默认不查。

`auto` 由 Agent 根据语义从已选来源中选少量互补渠道，再传给 `search --sources`；CLI 不运行模型，只按固定顺序和分类过滤。`manual` 每次须显式传 `search --sources`。两种模式都不扩大已保存的选择。每轮最多3个来源、最多2轮、12次可观察后端调用，这是可配置预算，不是性能测量结果。

网页索引独立于补查平台，无需勾选，结果标 `scope=indexed`。百度用 `search <关键词> --sources baidu_web --brief --once` 临时指定。国际模式另可临时指定 `yandex_web`。

### DuckDuckGo 默认搜索

当 `profile` 显示 `default_web_provider` 为 `duckduckgo_web` 时，以下命令只交接一次 DDG 搜索。即使补查平台选了 `none` 也可使用。指定 `--sources`、`--scenario` 或 `--domain` 后，按所选平台或范围检索，不另加一次全网搜索。

```text
python scripts/retrieve.py search "site:docs.python.org asyncio" --brief
python scripts/retrieve.py search "空间站" --kind news --ddg-region cn-zh --brief
python scripts/retrieve.py search "朱鹮" --kind images --brief
```

省略 `--kind` 时查网页。中文关键词可直接输入。需要偏向中国地区时加 `--ddg-region cn-zh`，对应[官方地区参数](https://duckduckgo.com/duckduckgo-help-pages/settings/params) `kl=cn-zh`。省略时不覆盖地区设置。该参数不切换网络模式，也不代表大陆可直连。

在配置文件顶层设置 `web_provider = "host_web"` 可保留宿主搜索，恢复原有 CLI 按已选平台检索的行为。将 `duckduckgo_web` 加入 `hard_disabled_sources` 或从 `regions` 移除 `Global` 也会关闭默认 DDG。国际版手动模式须传 `--sources duckduckgo_web`。若已关闭默认 DDG，本次明确指定时可加 `--once`。中国模式始终不调用 DDG。

CLI 返回 `requires_host` 时，宿主按[浏览器交接规则](backend-contract.md)打开搜索页。无法访问时记录原因，只有来源范围允许时才能改用宿主搜索。查询词会出现在请求网址中，可能留在浏览器历史或日志里。[DDG 的隐私政策](https://duckduckgo.com/privacy)不涵盖宿主和结果网站。仅发送必要的公开关键词，避开会把查询转交其他网站的 [!bang 和直达语法](https://duckduckgo.com/duckduckgo-help-pages/results/syntax)。

### 本地偏好与预算

偏好保存在 `~/.config/multi-source-search/profile.json`。`--profile` 或 `MSS_PROFILE` 可指定另一文件。指定 `--config` 时，默认偏好文件是该配置名加 `.profile.json`。v3 包含 `network`、`routing`、`scenarios`、`sources`。v2 按匿名优先读取。旧 v2、v3 写入的通用索引从有效选择中过滤，旧文件保留。v1 需补选来源后保存。TOML 的 `enabled_sources` 不扩大 profile 中的明确选择。

路线、实例和预算等高级设置参考[示例](../assets/config.example.toml)，按需写入 `~/.config/multi-source-search/config.toml`，不覆盖现有配置。`MSS_CONFIG` 或子命令前的 `--config <文件>` 可指定另一位置。领域包不修改来源选择；`hard_disabled_sources` 阻止自动调用。用户本次明确选择来源或提供其URL时才加 `--once`；它仍遵守网络限制及匿名优先流程，不改变永久偏好。

配置页只监听 `127.0.0.1`，命令输出实际地址；`configure --port <端口>` 可指定本机端口。它只保存普通偏好，不提供密码、Cookie或Key输入框。保存失败保留当前勾选，文件被其他进程更新时拒绝覆盖并提示重载。关闭页面后可在命令终端按Ctrl+C停止服务。

中国版按用户认可的常识基线剔除通常受限或不确定的来源，候选可包含通常直连的国际学术/数据网站；不是按网站语言或国别分类。`catalog` 中的 `network_evidence` 含依据、复核日期和大陆实测标记；当前未做大陆现场实测，不以其他出口的成功代替。实际动作受阻时跳过，不改变为登录要求。

`regions` 是兼容旧配置的额外自动候选过滤，不等同于回答语言或用户所在地；旧配置并不视为已经选择网络模式。`enabled_sources` 用目录中的来源 ID。`[sources.<id>] routes` 是该来源允许的有序路线；实际路由先过滤当前动作。可对动作单独覆盖：

```toml
[sources.xiaohongshu.actions."list.comments"]
routes = ["xiaohongshu_mcp", "opencli"]
```

用户明确要求本次使用某路线时，可加 `--route <路线>`，但仍需遵守来源开关和授权；宿主确认第一条路线不可用后，可用 `--skip-route <路线>` 尝试配置中余下的路线。不得借此启用用户未允许的付费后端。

## 凭据和会话

所有选中来源默认先尝试公开检索，无需单独配置认证许可。例如：

```text
python scripts/retrieve.py setup --network china --scenarios general,programming --sources xiaohongshu,juejin --routing auto
```

`anonymous_first` 的公开请求先屏蔽可选凭据。公开成功直接使用；明确HTTP401等认证要求才用已有凭据重试一次。仅有凭据路线的动作标明原因并按需配置。宿主浏览器先匿名尝试；实际页面要求登录时，选择该来源本身已允许必要的登录流程，先复用已有会话、没有才打开官方登录入口。无法提供匿名环境时如实说明，不退出用户账号，也不把已登录读取称为匿名。403、验证码、安全阻断、超时和限流不自动触发认证。浏览器登录与API Key是不同路线；未选来源不检查或配置凭据，用户跳过的认证不重复要求。样本条件见[认证表](platform-login.md)。

配置只写环境变量名或连接名，真实凭据由用户已有的安全凭据机制或运行环境提供。不要在聊天、命令参数、配置文件或日志中放 Key、Cookie 或 OAuth 密码。脚本只读取必要的环境变量，输出缺少与否，不输出值。系统安装、登录和支付由用户决定。

Windows 用户可运行 `scripts/setup_windows.ps1 -Source fred|mastodon|sec|congress|youtube|discord` 并在隐藏提示中输入值。脚本写入 Windows 当前用户环境变量（不是加密密码库；同一用户进程可能读取），默认不覆盖已有值。运行中的宿主若进程环境中不存在该变量，可读取新写入的用户环境设置；进程中显式设置的同名值优先。

- GitHub：公开动作先匿名；明确需要认证时才读取 `GITHUB_TOKEN`。403/限流不自动以Token重试。
- YouTube：先使用宿主公开浏览器；Data API路线另需 `YOUTUBE_API_KEY`，不能把API需Key写成网站必须登录。字幕使用单独的可选 `youtube-transcript-api` 包，缺失或限制按实际报告。
- Reddit：获准的 OAuth 应用及 `REDDIT_CLIENT_ID`、`REDDIT_CLIENT_SECRET`、`REDDIT_USER_AGENT`。应用权限和服务可用性需自行核验。
- Discord：只使用用户明确指定的 `guild_id` 和 `channel_id`，以及获准 Bot 的 `DISCORD_BOT_TOKEN`。Bot 需要频道查看和历史权限；搜索、消息正文还受 `MESSAGE_CONTENT` 权限与索引状态约束。本地实现尚未用真实账号实测。
- 小红书、抖音：可使用已安装的 OpenCLI 和已授权的浏览器会话，或选定现有 MCP。公众号的 OpenCLI 搜索依赖浏览器连接。出现登录或验证页面时由用户处理。
- Discourse、MediaWiki：分别配置实例 `base_url`；需要认证的 Discourse 还需 `api_key_env` 和 `api_username`。SearXNG 需配置允许 JSON 的实例。
- Substack：要搜索某一刊物的文章，在 `[sources.substack]` 配置 `publication_url = "https://刊物名.substack.com/"`，再使用 `search <关键词> --sources substack --kind publication_articles`。该配置只限定刊物，不代表覆盖全站；自定义域名的站内搜索尚未验证。
- Mastodon 默认读取 `https://mastodon.social` 的公开帖子和线程；可配置其他公开实例。实例全文帖子搜索需要该实例支持及 `MASTODON_ACCESS_TOKEN`。匿名线程存在范围限制。
- Congress.gov 需要 `CONGRESS_API_KEY`；FRED 需要 `FRED_API_KEY`。SEC EDGAR 近期申报记录不需要 API Key，但要求在 `SEC_EDGAR_USER_AGENT` 中提供应用标识与联系邮箱。仅在用户选择这些来源时使用对应配置。
- OpenAlex 可使用 `OPENALEX_API_KEY`；无 Key 的公开查询是否可用由服务决定。`host_browser`、`host_app` 和 `host_web_index` 都需要宿主实际有相应工具；返回交接状态不证明执行成功。

显式使用通用模板：`expand <feed-url> --source rss --relation feed` 读取RSS，`search <查询> --sources web` 调用已配置SearXNG，普通网页用 `read <url> --source website`。中国模式按通常可直连的来源和域名放行，不按语言或国别；拦截未归类网页/RSS、通用搜索服务和不明宿主索引，网页/RSS拒绝跨域跳转。用户明确归类额外可直连网站时，可在 `[sources.website]` 或 `[sources.rss]` 配置 `china_domains = ["example.cn"]`；已明确剔除的受限/不确定平台仍需切换国际模式。归类不证明物理位置、网络路径或数据驻留；本地/私网目标默认不读，确有需要时由用户设置对应来源的 `allow_private_target = true`。

`doctor` 默认只检查已选来源，`doctor --source <id>` 可显式检查某来源；普通诊断先不读凭据。`configured=true` 不是在线成功，`session_state=not_checked` 不是登录检测。实际检查用 `doctor --source <id> --live --query <查询>`；关闭来源只在用户本次明确选择时用 `--once`。检查结果可保存在本次 `--run-state` 文件，不跨任务自动继承。

## 配置优先级和故障

本次明确来源与参数优先，其次领域和用户偏好，均遵守网络、逐源选择及匿名优先。保留其他来源结果，区分 `source_selection_required`、`disabled`、`deferred_authentication`（暂缓凭据路线以先查公开内容）、`not_configured`、`requires_host`、`authentication_required`、`access_denied`、`rate_limited`、`not_implemented`、`backend_error`、`partial` 和真正空结果。

带 `--run-state` 的命令必须串行，状态文件只存计数及诊断，不存查询、结果或凭据。文件应放本次任务临时目录，使用后由宿主按其临时文件策略处理。外部工具内部请求数不可观测，不能声称被总预算精确限制。
