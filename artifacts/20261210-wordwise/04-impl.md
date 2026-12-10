# WordWise 实现说明（04-impl）

| 项目 | 内容 |
|---|---|
| 任务 ID | 20261210-wordwise |
| 角色 | 开发工程师 |
| 日期 | 2026-12-10 |
| 依据 | `docs/技术方案.md`（0.1.0）、`docs/产品设计.md`（0.1.0） |
| 仓库 | https://github.com/PoxenStudio/mybooks-wordwise |

## 1. 实施范围

技术方案没有使用 DS-x 编号，下表按方案章节建立实现单元（IU）与里程碑（M）的对应。

| IU | 里程碑 | 方案章节 | 内容 | 状态 |
|---|---|---|---|---|
| IU-1 | M1 | 第 4 节 | 工具骨架、manifest、路由、前端页面、打包脚本 | 完成 |
| IU-2 | M2 | 第 6.1 节 | 词形索引生成脚本与随包索引 | 完成 |
| IU-3 | M2 | 第 6.2 节 | 正则分词、词形与词组匹配 | 完成 |
| IU-4 | M3 | 第 7、8 节 | 词典接口客户端、释义整理、klld 追加写入 | 完成 |
| IU-5 | M4 | 第 5.2、9 节 | AZW3 正文提取、偏移换算、LanguageLayer、zip 产物 | 完成 |
| IU-6 | M5 | 第 5.3、10 节 | EPUB 注音脚注版、入库 | 完成 |
| IU-7 | M6 | — | 单元测试、界面检查、打包验证、实现说明 | 完成 |

页面主流程（预检、开始、进度轮询、继续生成、下载、安装步骤）在 IU-1 与 IU-5/6 中一并实现。

## 2. 变更清单

| 路径 | 变更要点 |
|---|---|
| `manifest.json` | 工具元数据、7 条 API 路由、`core_api_version` 1.5.0、仓库地址 |
| `.toolbuilder.json` | 前端无需构建 |
| `icon.png` | 256×256 生成的占位图标 |
| `README.md` | 构建、测试、配置说明 |
| `backend/tool.py` | 入口类、书库列表、预检、任务创建/恢复、异步流水线、下载、配置接口 |
| `backend/settings.py` | 默认值、语言映射、难度范围、Token 掩码、文件名常量 |
| `backend/lemma_index.py` | 只读词形索引，线程内复用连接，词目优先规则 |
| `backend/text_match.py` | 分词、最长词组匹配、重叠跳过、难度过滤 |
| `backend/dict_client.py` | mydict 接口、鉴权、错误码映射、3 次重试（2/4/8 秒） |
| `backend/gloss.py` | 中英文简短释义、完整释义、词性映射 |
| `backend/klld.py` | klld schema、原子追加、词条 ID 稳定、未收录表 |
| `backend/mobi_text.py` | ASIN/语言处理、MobiReader/Mobi8Reader、文本段与字节偏移 |
| `backend/lang_layer.py` | LanguageLayer 内存库、9 项 metadata、glosses 写入 |
| `backend/epub_annotate.py` | 解包、spine 扫描、ruby/脚注、OPF 登记、repack |
| `backend/data/lemma_index.db` | 40,361 词目、86,146 条（词形, 词目）、最大词组 5 词 |
| `frontend/index.html` | 书库选择、格式/目标/难度/语言/词典设置、预检、任务、结果 |
| `frontend/app.js` | 接口调用、状态渲染、2 秒轮询、localStorage 恢复任务、i18n |
| `frontend/app.css` | DESIGN.md 令牌、亮/暗主题、响应式、加载与结果状态 |
| `frontend/lib/i18n.js` | 宿主脚手架默认实现，未修改 |
| `frontend/locales/{zh,en,zh-TW}.json` | 三份文案，键集合一致 |
| `scripts/build_lemma_index.py` | 从 Proficiency 数据生成索引，原子替换 |
| `scripts/build.py` | 清理字节码、源目录校验、确定性 zip、产物校验 |
| `tests/test_*.py` | 37 项单元测试 |
| `docs/技术方案.md` | 修正 `repo_url` 为实际仓库地址 |

未执行任何 git 操作。

## 3. 需求映射

### 3.1 技术方案 → 代码

| 方案条目 | 代码位置 | 说明 |
|---|---|---|
| 4 工具骨架、路由 | `manifest.json`、`backend/tool.py` | `entry_backend` 为 `tool.WordwiseTool`；JSON 接口用 `@js` + `@is_admin`，下载接口手工鉴权 |
| 5.1 总流程 | `WordwiseTool._run_task` | 复制 → 提取 → 匹配 → 去重 → 查询 → 写出 → 保存结果 |
| 5.2 AZW3 | `mobi_text.prepare_azw3`、`lang_layer`、`_write_kindle` | ASIN 校验/随机补全、locale 改英文、字节偏移、zip |
| 5.3 EPUB | `epub_annotate.annotate_epub` | spine 顺序、ruby/脚注、word_wise.xhtml、mimetype 首个且不压缩 |
| 5.4 格式限制 | `settings.FORMAT_TARGETS`、`_parse_job_params` | AZW3↔Kindle、EPUB↔EPUB 阅读器，不匹配返回 `params.invalid` |
| 6.1 词形索引 | `scripts/build_lemma_index.py` | JSON 难度/词性 + 源库 forms；输出 `lemmas/forms/meta` |
| 6.2 匹配 | `text_match.match_text` | 最长词组优先、单空格约束、词目等于词形优先、已覆盖位置跳过 |
| 7.1–7.3 接口 | `dict_client.DictClient` | `/api/v1/dictionaries`、`/api/v1/query`、Bearer、`full_style=false` |
| 7.4 释义整理 | `gloss.build_glossary` | 中文取首条/最短，英文不超 5 词，去方括号和句末标点 |
| 7.5 查询顺序与并发 | `_fetch_glosses` | klld → 未收录表 → 接口；4 并发、10 秒超时 |
| 7.6 错误处理 | `dict_client`、`_fetch_glosses` | 401/403/404 失败；429/5xx/网络暂停或失败；重试 3 次 |
| 8 klld | `klld.KlldStore` | 12 项 pos_types、6 项 sources、9 项 metadata、Base64、原子替换、进程锁 |
| 9 注释位置文件 | `lang_layer.py` | 文件名 `LanguageLayer.en.{ASIN}.kll`，9 项 metadata 与 WordDumb 一致 |
| 10 EPUB 注解 | `epub_annotate.py` | 短释义比例阈值选 ruby 或普通链接，脚注 id 用 `ww{n}` |
| 11 接口 | `tool.py` 各 Handler | books/settings/preview/start/progress/resume/download |
| 12 错误码 | `tool.py`、locales | 后端返回 err code，前端按语言映射文案 |
| 13 任务 | `_task_path`、`_write_task`、任务线程 | 任务 JSON 落盘，进度按阶段和已处理数更新 |

### 3.2 产品场景 → 自测方式

| 场景 | 自测方式 | 结果 |
|---|---|---|
| A/B：AZW3 生成 Kindle 中文/英文提示 | 单元测试覆盖偏移、lang layer、klld；未做真机 | 部分验证 |
| C：EPUB 注解版 | `tests/test_epub_annotate.py` 校验 ruby、脚注、OPF、zip 结构 | 通过 |
| 预检四项数字 | 前端 mock + 后端 `preview` 流程；真实接口实测 `appellation` | 通过 |
| 额度用完暂停/继续 | 代码路径覆盖 `DictError`，单测覆盖 429；未做端到端 | 部分验证 |
| 非英文书继续生成 | `preview` 返回 language 与前端警告；未阻断 | 通过 |
| 英文释义不可用 | 真实接口实测只有 en→zh-Hans，`has_dictionary('en')` 为 False | 符合预期 |
| 原书不被修改 | AZW3 在复制件上改 ASIN/language；EPUB 只读源文件 | 通过 |

## 4. 规范遵循

- 编码规范：`docs/Coding_Standards.md` v1.1。Python 采用 4 空格、snake_case、早返回；最大函数 `_run_task` 约 70 行，含阶段编排，未再拆分。
- 注释：仅保留 3 处说明性注释（Base64 Token、WordDumb 偏移来源语义、EPUB id 说明），均在 2 行以内。
- 日志：关键路径统一前缀 `[wordwise]`，见第 7 节。
- 前端：遵循 `docs/DESIGN.md`（ElevenLabs 设计分析）：off-white 画布、ink 主色、Waldenburg Light 展示字、Inter 正文、ink 药丸主按钮、hairline 分隔、无高饱和 CTA。
- 安全：所有 JSON 接口 `@is_admin`；下载接口检查登录与管理员；文件名 `safe_name` 与工作目录前缀校验；Token 只回传末 4 位。

偏离项：

1. Token 默认值以 Base64 存放，避免明文出现在公开仓库。Base64 不是加密，Token 轮换后应通过设置覆盖或重新构建。
2. 任务进度使用工具自己的 `tasks/<id>.json`，未接宿主 `BackgroundService`。依据方案第 13 节的任务落盘要求，这样重启后可继续。
3. EPUB 注解采用“按段落从后往前替换”的实现，与原方案第 10.3 节一致；段落内实体统一重新转义。
4. 未引入任何方案之外的第三方库。

## 5. UI 检查

已调用 `impeccable` skill，读取其 `DESIGN.md` 上下文与 craft floor，并用 Playwright + Chrome 在 1280×1000、390×844 下实际渲染亮色、暗色、中文、英文、Kindle 与 EPUB 两种目标。

检查发现并修正：

| 问题 | 处理 |
|---|---|
| 搜索按钮被压缩成两行 | `.search-row` 输入可收缩，按钮固定宽并 `white-space: nowrap` |
| Kindle 目标下“注解版入库”仍显示 | 增加全局 `[hidden]{display:none!important}`，覆盖 `.field` 的 flex |
| 统计块像嵌套卡片 | 改为上下 hairline + 列分隔线，无独立边框 |
| 暗色下原生单选控件为白色 | 亮/暗主题分别设置 `color-scheme` |
| 移动端“Most common”换行拥挤 | ≤560px 隐藏等级子标签，保留数字，并用 `aria-label` 保留含义 |
| 语言徽标被强制大写 | 单独覆盖 `#preview-language` 的 `text-transform` |
| 状态与进度缺少无障碍语义 | 状态 `role=status aria-live`，进度 `role=progressbar aria-valuenow`，分段按钮 `role=radio aria-checked` |
| 选区、光标、滚动条沿用浏览器默认 | 用 ink 令牌设置 `::selection`、`caret-color`、书列表滚动条 |
| 三张卡片同时入场 | 只让预检/任务卡在出现时入场，并支持 `prefers-reduced-motion` |

复查结论：上述问题已修正，桌面亮/暗、移动端、EPUB 目标均无溢出或遮挡；未发现新的阻断项。

## 6. 运行/验证方式

环境要求：

- MyBooks v4.7.0 及以上（`core_api_version` 1.5.0），镜像内自带 calibre。
- 词典服务默认 `https://mybooks.top/dict`，管理员 Token。
- 开发机执行测试只需 Python 3 标准库；AZW3 真机路径需要宿主 calibre。

已执行：

```bash
python3 -m unittest discover -s tests -v     # 37 项全部成功
node --check frontend/app.js                 # 通过
python3 scripts/build.py                     # 22 个条目，约 2605 KB
```

产物：`dist/wordwise-0.1.0.zip`，sha256 `23d40ac7fc80f978ba672e63bcd24f9b0e8c8df3e1b3dbfb7037d8c92e441f91`。

真实接口实测（2026-12-10）：

- `GET /api/v1/dictionaries`：存在 en→zh-Hans；不存在 en→en。
- `GET /api/v1/query?word=appellation&from=en&to=zh-Hans`：返回 ECDICT 释义。
- `gloss.build_glossary` 得到简短释义 `名称`、词性名词、来源 `ECDICT英汉词典`。

未执行：Kindle 真机安装、KOReader 脚注交互、MyBooks 宿主内 EPUB 入库。这些需要测试专家在目标环境执行。

## 7. 调试日志位置

统一前缀 `[wordwise]`，通过宿主日志查看：

| 位置 | 内容 |
|---|---|
| `preview` | 书籍、格式、目标、难度、释义语言；结束时的注释/词条/缓存数量 |
| `StartHandler` | 任务 ID 与参数快照 |
| `ResumeHandler` | 恢复的任务 ID |
| `_run_task` / `stage` | 进入 extract/match/fetch/write 阶段及数量 |
| `_fetch_glosses` | 每 50 个词条的抓取进度；暂停/失败原因 |
| `_write_kindle` | 写入 gloss 数量 |
| `_write_epub` | 注释与词条统计；入库失败原因 |
| `DownloadHandler` | 任务 ID 与下载文件名 |
| 异常 | `task failed` / `crashed` 带错误码与堆栈 |

## 8. 已知问题与偏离说明

1. 索引规模与技术方案的源表统计口径不同：索引是“词形→词目”对，只导出 Kindle 启用词目所属词形组，共 86,146 对、84,176 个去重词形；方案第 6.1 节的 128,360/120,804 是 Proficiency `forms` 源表全量行数。词目总数 40,361 与方案一致。
2. 难度分布实测为 1:11,051、2:7,453、3:7,667、4:7,965、5:6,225；方案第 7 节写 4:7,966、5:6,226，总数相同，差 1 个词，属于大小写去重顺序差异，未改动文档数据。
3. 没有词性消歧，沿用方案第 6.3 节的已知限制；同一词形多词目时按“词目等于词形优先，否则字母序”选择。
4. AZW3 路径依赖 calibre 的 `MetadataUpdater`、`MobiReader`、`Mobi8Reader`，开发机没有宿主镜像，无法执行集成测试；逻辑逐行对照 WordDumb 的 `metadata.py`、`parse_job.py`。
5. `kindle_en_en_v1.db` 源库来自本机 calibre 插件缓存，构建脚本要求外部传入路径；重建索引前需按 README 准备数据。
6. EPUB 注解版未在 KOReader 验证脚注弹窗；真机验证清单待测试阶段补充。
7. 默认 Token 为公开仓库内置凭据，存在被滥用风险；如果仓库公开，建议轮换 Token 并改为部署时配置。
8. 入库失败不会让任务失败：结果里带 `import_failed`，下载仍可用，前端显示警告。产品文档未明确这种情况是否应整体失败。

## 9. 发现但未处理的问题

1. `scripts/build.py` 未像查重工具那样检查 CRLF 行尾，跨平台打包的字节一致性没有校验。
2. `tool._preview_epub_hits` 复用了 `epub_annotate` 的私有函数，模块边界不够干净；后续可提取为公开的“只扫描不写出”函数。
3. `klld` 的 `sources` 表按最后一次写入的词典名更新 ID 3；若以后同时使用多本词典，标签只能保留一个。
4. 预检的“注释位置”是匹配命中数，实际写出时因 klld 缺失或偏移定位失败可能略少；当前未在预检里区分。
5. 任务目录与 klld 文件没有清理策略，长期运行会持续增长；词典库需要保留，任务 JSON 与工作目录可以按时间清理。
6. EPUB 中 `epub:type` 仅在根元素补 `xmlns:epub`；对没有 `<html>` 起始标签的异常文件不处理。

## 10. 交接

开发阶段完成，未自评“通过”。请架构师按 `references/architect.md` 的 G2 标准审查本文件与代码，重点核对：

- AZW3 偏移换算与 LanguageLayer 字段是否与 WordDumb 一致；
- klld 追加写入的 ID 稳定性与原子性；
- EPUB 脚注 id、OPF 登记与 mimetype 顺序；
- 任务暂停/恢复与错误码映射；
- 前端引用的接口字段与后端返回是否完全一致。
