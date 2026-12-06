> 提交包说明：本目录为 06-MVP，代码版本 `mvp-0.9.2`；测试报告 v2.1；验收清单 v0.9；开发计划 v0.4。以下为 `mvp/README.md` 原文。

> 在线原型（GitHub Pages）：https://captainsjh.github.io/papergap-research-mvp/


# PaperGap Research · MVP

从文献证据出发的选题工作台：上传文本层 PDF 或粘贴题录 → 逐页抽取线索句 → 跨文献识别正式缺口 / 待验证假设 → 生成带证据引用的候选选题与论证卡 → 导出最终选题报告、证据—结论表、审计包与综述提纲。

本目录是 06-开发计划 v0.2 的实现（`mvp/` v0.9.2，`APP_VERSION=mvp-0.9.2`），只承诺 macOS 本地运行。v0.9 按 PRD §6.4 补齐默认 HTTPS 传输加密与 SQLite/PDF 静态加密；v0.9.1 将 `evidence.cue` 纳入静态加密；v0.9.2 统一迁移失败错误码为 `migration_failed`。本轮不改功能范围，测试与验收仍由独立 Test/Accept 执行。

---

## 1. 环境与启动

依赖：macOS、Python 3.9+、Swift/PDFKit（Xcode Command Line Tools 或 Xcode 提供的 `swiftc`）、系统自带 `openssl`（LibreSSL 3.3.6 已自测）。不需要 pip 安装任何包。

在项目根目录运行：

```bash
python3 mvp/server.py --port 8765
```

打开 <https://127.0.0.1:8765/>。**默认即 HTTPS**；首次启动会在 `<data-dir>/tls/` 生成自签名证书（RSA 2048，SAN 含 `localhost` 与 `127.0.0.1`，有效期 397 天），私钥权限 0600。浏览器会提示“证书不受信任”，这是自签名证书的正常现象；确认是本机证书后再继续。

可选参数：

```bash
python3 mvp/server.py --host 127.0.0.1 --port 8765 --data-dir /tmp/papergap-test
```

- `--data-dir` 用于测试隔离或换数据目录；默认是 `mvp/data/`。
- 首次启动会检查 `mvp/bin/pdftext`，缺失时用 `swiftc` 编译 `mvp/tools/pdftext.swift`（PDFKit）。
- 首次启动还会在 `mvp/samples/` 缺失时生成 4 篇文本层示例 PDF（内置纯标准库 PDF 写入器）。
- 控制台会打印 PDF parser 状态、HTTPS 证书摘要、加密算法与密钥来源；**不会打印密钥、私钥内容或数据目录绝对路径**。
- 健康检查（自签名证书需 `-k`）：

```bash
curl -k https://127.0.0.1:8765/api/health
```

`pdf_parser_available` 为 `false` 时，上传 PDF 会明确报解析组件不可用，而不是伪造文本。排查：

```bash
xcrun swiftc mvp/tools/pdftext.swift -o mvp/bin/pdftext -framework PDFKit
```

`GET /api/health` 返回 `version`（`mvp-0.9.2`）、`engine_version`（`pg-engine-0.8`，规则引擎本轮未改）、
`analysis_timeout_seconds`、`limits`，以及：

```json
{
  "tls": true,
  "scheme": "https",
  "tls_cert": {
    "self_signed": true,
    "subject": "CN=PaperGap Research Local",
    "san": ["DNS:localhost", "IP Address:127.0.0.1"],
    "not_after": "...",
    "sha256_fingerprint": "..."
  },
  "storage_encryption": true,
  "encryption": "AES-256-CBC+HMAC-SHA256",
  "key_source": "file",
  "key_protected": true
}
```

`key_source` 只会是 `file` 或 `env`；`key_protected` 表示密钥文件权限不含 group/other 位（或来自环境变量）。接口不返回密钥、私钥内容或密钥文件路径。

### 1.1 本机信任自签名证书（可选）

浏览器地址栏出现证书警告时，可核对证书指纹后再继续，或把本机证书加入 macOS 登录钥匙串并设为始终信任：

```bash
security add-trusted-cert -d -r trustRoot \
  -k ~/Library/Keychains/login.keychain-db mvp/data/tls/cert.pem
```

不同 `--data-dir` 的证书不同；只应信任自己本机生成的证书。不要把 `tls/key.pem` 或 `.pg_key` 复制给他人。

### 1.2 明文 HTTP 调试开关（不满足验收）

```bash
python3 mvp/server.py --port 8765 --no-tls
```

`--no-tls` 仅用于本机回环调试，控制台会打印警告；**它不满足 PRD §6.4，不得通过不受信任网络使用，也不得用于验收证据**。默认端口在 TLS 模式下不接受明文 HTTP：`curl http://127.0.0.1:8765/api/health` 会握手失败。

---

## 2. 页面与能力

| 页面 | 内容 |
| --- | --- |
| 首页 | 项目列表（活跃项目 X/20）、新建、示例项目、重命名/删除、复制工作区链接、删除整个工作区、数据说明 |
| 向导 1 方向 | 兴趣、导师方向、数据条件（主）+ 方法、时间（高级）；均可跳过；自动保存；修改方向后顶部提示“结果待重算” |
| 向导 2 文献 | 拖拽/选择 PDF；粘贴题录（摘要级/未验证）；元数据展示与编辑；300MB/1500 页/30 篇配额；失败文件重试；进度轮询 |
| 向导 3 缺口 | Top 5 正式缺口、全部正式缺口、类型/置信度筛选、勾选 1–3 条、待验证假设、判断依据、可点击术语解释 |
| 向导 4 选题 | 每个选中缺口 2 个候选；四维可行性 + 四类风险矩阵；选择后生成可编辑论证卡（自动保存 + 手动保存） |
| 证据工作台 | 三栏联动；当前缺口证据置顶；证据“定位原文”（高亮该页片段）/“打开 PDF 第 N 页”；缺口备注；删除本次分析结果 |
| 综述提纲 | 章节标题与论点可编辑、保存、重新生成、复制/下载 Markdown；论证卡更新后旧提纲标“已过期”而不删除 |
| 导出 | 最终选题报告（0–6 节）、证据—结论表、审计包、综述提纲；Markdown 复制/下载；生成信息含版本/引擎/解析器/时间/匿名工作区 |
| 新手引导 | 首次进入项目显示 5 步 guided tour，可跳过；顶部“新手引导”可重开；localStorage 记录已看 |
| 浏览器提示 | Chrome/Edge/Safari/Firefox 版本或 Web API 检测，不满足时显示可关闭横幅，不硬阻断 |

正式缺口门槛：≥2 篇独立文献（或跨文献证据）且 ≥1 条可定位证据。只有 1 篇文献的线索进入“待验证假设”，不进入 Top 5，也不能生成正式选题。没有线索时不生成缺口；不调用外部 LLM，不编造引用。摘要级题录不产生正文证据。

### 2.1 文献元数据与去重（A-01）

- papers 保存 `authors / year / venue / doi / abstract / source_type / size_bytes / title_norm / metadata_json`；旧库启动时自动 `ALTER TABLE`、回填并加密敏感字段。
- 上传 PDF 后从首页文本/文件名尽力抽取标题、作者、年份、期刊/会议、DOI、摘要；抽取不到保持空值，不编造。UI 文献卡显示这些字段，可“编辑元数据”。
- `POST /api/projects/{id}/papers/metadata` 导入题录：`title` 必填，`authors/year/venue/doi/abstract` 可选；`source_type=metadata`、`status=metadata`，标“摘要级/未验证”，没有正文/证据，不进入正式证据。
- 去重：
  - 同项目 **sha256 或 DOI 精确重复**：自动合并到已有条目并补齐空元数据，返回 `200` + `duplicate:true` + `merged_into`，不新增论文。DOI 比较在解密后的 Python 值上完成，不使用 SQL 明文字符串比较。
  - **标题相似度 >0.9**（`db.normalize_title` + `difflib.SequenceMatcher`）：返回 `409 similar_title` + 候选；携带 `confirm_similar:true` 保留两者，或 `merge_paper_id` 合并。UI 弹窗让用户选择“合并到已有文献 / 保留两者”。
  - 相似合并若命中摘要级或解析失败条目、且新文件可解析，会把该条目升级为全文；不删除已有证据。
- 配额：每项目 ≤30 篇；单文件 ≤50MB；项目总量 ≤300MB、≤1500 页。上传解析前/后都校验；1501 页文件以 `422 project_page_limit` 拒绝并说明。项目总大小超限以 `422 project_size_limit` 拒绝。旧库的 `size_bytes` 从已有文件回填。
- 上传限制保持 v0.8：仅 PDF、≤50MB/篇、≤300MB/项目、≤1500 页、≤30 篇；不解压，压缩炸弹 N/A。

### 2.2 证据定位（A-03）

- evidence 保存 `char_start / char_end / quote_hash`（sha256(sentence)）与 `locatable / locatable_reason`；在逐页文本中用精确子串或空白容忍匹配定位。定位不到时保留空值和原因，不伪造位置。`quote_hash`、字符偏移、页码是明文元数据；证据句与定位原因加密。
- `GET /api/projects/{id}/papers/{paper_id}/file` 读取 `.pdf.enc`、校验 HMAC 后解密返回 `application/pdf`（`inline`）；浏览器地址加 `#page=N` 可跳页。解密/HMAC 失败返回 500 `decryption_failed` / `integrity_error`，不返回明文。
- `GET /api/projects/{id}/papers/{paper_id}/pages/{page_no}` 返回该页文本（1 起；从加密的 `pages_enc` 解密）。
- 工作台证据“定位原文”弹层读取该页文本并用 `<mark>` 高亮保存的字符范围；同时提供“打开 PDF 第 N 页”。无页码/定位失败显示原因。没有使用外部 PDF.js/CDN。
- 原有“页码 + 原文”最低要求保留。

### 2.3 工作区链接与恢复（A-10）

- token 为 `ws_` + `secrets.token_urlsafe(32)`（不可猜测）；同时通过 HttpOnly cookie、localStorage 与 `X-Workspace-Token` 传递。
- `GET /api/workspace` 返回 `{token, link}`；link 使用 URL fragment，并按当前 scheme 生成：HTTPS 下为 `https://host/#workspace=<token>`，`--no-tls` 下为 `http://...`。token 不放查询串，避免 Referer 泄漏。
- 新浏览器打开 fragment 链接：前端读取 fragment → `POST /api/workspace/attach {token}` → 服务端校验后设置 HttpOnly cookie、返回项目列表 → 清理地址栏 fragment。HTTPS 下 attach 正常。
- 无效/不存在 token：attach 与普通 API 均返回 `401 invalid_workspace`；UI 显示可恢复页面“链接无效或已失效”，提供“新建工作区 / 返回首页 / 数据说明”，不清空成白屏。
- 每个工作区 ≤20 个活跃项目；第 21 个创建返回 `429 project_limit`，UI 显示上限弹窗并提示先删除项目（MVP 只做删除，不做归档）。

### 2.4 删除与回执（A-11）

四条删除路径均有 UI 入口、二次确认与回执。回执统一包含 `deleted` 计数、`scope`、`backup_note`（本地无备份）、`third_party_note`（本地无第三方）：

| 路径 | API | 行为 |
| --- | --- | --- |
| 单篇文献 | `DELETE /api/projects/{id}/papers/{paper_id}` | 删除文献、加密 PDF、逐页密文与该文献证据；**保留其余结果**，清理引用、项目标 `needs_reanalysis`（stale_reason “文献已删除：…”）；删除失败文件不影响结果 |
| 本次分析结果 | `DELETE /api/projects/{id}/analysis` | 删除证据/缺口/选题/论证卡/提纲，保留文献与方向，状态回 `papers_ready` |
| 单个项目 | `DELETE /api/projects/{id}` | 删除项目记录、加密 PDF、逐页密文与全部派生结果 |
| 整个工作区 | `DELETE /api/workspace` | 删除当前工作区全部项目、加密 PDF、逐页密文与派生结果；保留空工作区 token |

单篇文献、分析结果与项目删除在成功响应中带 `deletion_receipt`（分析结果删除返回项目 payload + 回执；单篇文献返回 payload + 回执 + `paper_deletion`）；工作区删除返回 `{ok, deletion_receipt}`。回执仍说明本地无备份、无第三方日志。

### 2.5 方向修改与重算保留（A-14）

- `PATCH /api/projects/{id}` 修改 `direction` 且实际变化、且已有派生结果 → 状态 `needs_reanalysis`、`stale_reason="研究方向已修改，当前结果待重算"`，保留现有结果；UI 顶部黄色提示并给“重新分析 / 删除本次分析结果”按钮。
- 删除已解析文献同样标 `needs_reanalysis`，不静默清空全部结果。
- `POST /analyze` 已有派生结果仍返回 `409 needs_confirmation`（附 `reset_items`、`preserve_items`、`preserve_edits_default:true`）。确认后默认 `preserve_edits:true`：
  - 缺口 `user_note/selected` 按归一化标题/关键词/类型匹配回填；
  - argument 用户编辑按 topic 标题 + gap 匹配回填（字段、`edited_at`、edit_history 保留）；
  - outline 编辑章节保留，失效证据剔除并标 stale；
  - 响应与项目 `analysis_json` 返回 `preserved_edits` 摘要；匹配不到时在 `messages` / `unmatched_gaps` 中说明，不静默丢数据。
  - 显式传 `preserve_edits:false` 可关闭保留（不建议）。
- 确认弹窗说明“会重算哪些、默认保留哪些”。

### 2.6 配额、并发与进度（A-15 / 6.3）

- 同一工作区同一时间只允许 1 个 analyze；并发第二个返回 `429 analysis_in_progress`，附 `retry_after`（建议重试秒数）。UI 弹窗提示等待/重试；不会两个都执行。
- `POST /analyze` 仍同步返回最终结果（兼容现有 API），服务端维护内存 job：`GET /api/projects/{id}/analyze/status` 返回
  `{state, stage, progress, eta_seconds, processed_papers, total_papers, partial, message}`。
  UI 在请求进行中轮询该端点，显示阶段/百分比/ETA，请求结束后停止。
- 硬超时 15 分钟（`PAPERGAP_ANALYSIS_TIMEOUT_SECONDS` 默认 900，仅用于自测可调低）：engine 按文献/页检查 deadline；超时停止，保留已完成证据，返回 `200 + partial:true + partial_reason`，UI 明确提示“部分结果，可重试”。已完成结果不会丢。
- 本地离线，无外部 API，因此没有 API 费用；UI/README 不伪造预算。模型/LLM 异常路径为 N/A（无 LLM）。

### 2.7 四维可行性与风险（A-05）

- topics 增加 `feasibility_data / feasibility_method / feasibility_time / feasibility_capability`（各带 `level: high/medium/low` + `note`）与 `risks_json`（技术/数据/伦理/时间四类）。
- 综合 `feasibility_level` 取四维最低；`risk_level` 取四类最高。UI 以矩阵展示；旧数据缺字段时从旧综合等级回退并标 `legacy`。旧字段 `feasibility/risk/feasibility_level/risk_level` 继续保留。

### 2.8 错误处理与上传（A-12）

- 统一错误格式 `{"error":{"code","message"}}`；部分错误在顶层附恢复数据（如 `upload_errors`、`similar_title`、`retry_after`、`limit`）。
- 上传失败/网络中断：前端保留已选文件清单，显示“重试上传”；不做分片续传，重试会重新上传整份文件。单个失败文件可重试或移除。
- 仅 PDF；不解压上传文件，压缩炸弹不适用。0 字节（`empty_file`）、非 PDF（`not_pdf`）、损坏/无文本层/加密、单文件 >50MB、项目 >300MB、>1500 页、>30 篇均有明确文案与恢复动作。
- 存储失败（`OSError`，如目录不可写）返回 `507 storage_error`，提示检查磁盘空间/写权限后重试。
- 加密/解密失败、HMAC 校验失败、密钥不可用：返回明确错误码（`encryption_failed` / `decryption_failed` / `integrity_error` / `key_unavailable` / `key_mismatch`）与恢复动作；**绝不回退为明文**。密钥缺失/不可读/与已有数据不匹配时服务启动失败，不提供明文降级。
- 本地版没有 LLM，因此“模型超时/限流/拒答/上下文超限”为 N/A；README 不伪造这些路径。
- 浏览器兼容：支持桌面 Chrome/Edge/Safari/Firefox 最新两个大版本；通过 UA + feature detection 显示可关闭提示横幅，不硬阻断。检测阈值（2026-12 自测口径）：Chrome/Edge ≥156、Firefox ≥144、Safari ≥17。

### 2.9 导出生成信息（A-09）

所有 Markdown 导出的生成信息包含：`APP_VERSION`（mvp-0.9.2）、`engine_version`（pg-engine-0.8）、解析器（macOS PDFKit / 不可用）、生成时间、工作区匿名标识（`ws-anon-<sha256 前 10 位>`）与模型“离线规则引擎（无外部 LLM）”。最终选题报告仍为 0–6 节结构，不新增编号章节。导出不包含密钥、密钥路径或数据目录绝对路径。

### 2.10 术语与新手引导（A-13 结构部分）

- 缺口类型、置信度、证据强度、正式缺口/待验证假设、可行性四维、风险四类、摘要级、证据定位、重算保留、配额等术语均可点击 `?` 查看中文解释（保留英文术语）。
- 首次进入项目向导显示 5 步 guided tour（可跳过、可重开“新手引导”），不遮挡关键操作，无死链；`localStorage` 记录已看。用户可用性评分仍由用户完成，不由本工具伪造。

---

## 3. 加密设计（v0.9.2）

### 3.1 传输加密（TLS）

- 默认启动即 HTTPS，不默认监听明文 HTTP；只有显式 `--no-tls` 才使用 HTTP，且仅供本机回环调试。默认端口在 TLS 模式下不接受明文 HTTP。
- `mvp/tls.py` 首次启动用系统 `openssl` 在 `<data-dir>/tls/` 生成自签名证书：
  - RSA 2048、SHA-256 签名、有效期 397 天；
  - SAN 含 `DNS:localhost`、`IP Address:127.0.0.1`；
  - `cert.pem` 0644、`key.pem` 0600；
  - 已存在且未过期、SAN 完整、私钥权限 0600 时复用；过期或缺 SAN 时重新生成。
- `ThreadingHTTPServer` 的监听 socket 用 `ssl.SSLContext`（最低 TLS 1.2）包装；证书生成/加载失败直接报错退出，不降级为 HTTP。
- 工作区链接按当前 scheme 生成 `https://.../#workspace=...`；`POST /api/workspace/attach` 在 HTTPS 下正常。
- `GET /api/health` 返回 `tls:true`、`scheme:"https"`、`tls_cert` 摘要（subject/SAN/到期时间/SHA256 指纹），不返回私钥。

### 3.2 静态加密（SQLite / PDF）

**密钥**

- 优先读取环境变量 `PAPERGAP_DATA_KEY`：
  - 64 位 hex → 32 字节密钥；
  - base64 且解码为 32 字节 → 直接使用；
  - 其他非空字符串 → 作为口令，经 PBKDF2-HMAC-SHA256（固定应用盐，120000 次）派生 32 字节主密钥。
- 否则使用 `<data-dir>/.pg_key`：首次生成 32 字节随机密钥并写入该文件，`chmod 0600`；已存在则复用。也兼容读取旧版 hex/base64 文本密钥文件。
- 主密钥只在本机；`health` 只返回 `key_source`（env/file）与 `key_protected`，不返回密钥；日志/导出/错误不包含密钥。
- 启动时用 `app_meta.key_check` 的加密校验值检测密钥是否匹配；密钥被替换/丢失时明确报错并退出，不使用错误密钥继续。

**算法与完整性**

- 负载加密：系统 `openssl enc -aes-256-cbc -pbkdf2 -salt -md sha256`。密钥通过 `-pass file:<keyfile>` 或 `-pass env:PAPERGAP_DATA_KEY` 传入，**不出现在命令行参数**。
- 防篡改：encrypt-then-MAC。独立 HMAC-SHA256 密钥由主密钥经 HKDF-SHA256 派生；MAC 覆盖版本标记 + 完整 OpenSSL 输出（salt + 密文）。解密先做常量时间 HMAC 校验，再调用 openssl；失败明确报错，不回退明文。
- 文本格式：`enc1:` + base64(`PGENC1` + 32 字节 HMAC + OpenSSL 密文)。
- 文件格式：二进制 `PGENC1` 头 + 32 字节 HMAC + OpenSSL 密文，权限 0600。
- 兼容旧明文：读取时若无 `enc1:` 前缀则按 v0.8 明文处理（仅迁移期）；新写入一律加密；启动迁移后旧明文字段被替换。

**SQLite 字段**

以下用户内容字段静态加密，业务层（engine/server）仍拿明文 dict：

- `projects.name/direction_json/stale_reason/analysis_json`
- `papers.filename/stored_name/title/authors/venue/doi/abstract/title_norm/metadata_json`
- `papers.pages_enc`：整篇逐页文本序列化为一个加密 blob；`get_pages` 解密。旧 `pages` 表保留用于迁移兼容，迁移后清空。
- `evidence.sentence/cue/keyword/keywords_json/locatable_reason`（`char_start/char_end/quote_hash` 明文）
- `gaps.title/keyword/rationale/possible_direction/why/evidence_json/paper_ids_json/user_note`
- `topics.title/question/method/data/feasibility/risk/feasibility_*_json/risks_json/angle/evidence_ids_json`
- `arguments.fields_json/edit_history_json`
- `outlines.sections_json/payload_json/stale_reason`

允许明文的只有 schema/ID/时间/计数/状态/类型/置信度/强度/页码/哈希等非内容元数据。空字符串/NULL 保持为空（无内容可加密）；非空字段一律加密。DOI 查询改为解密后 Python 比较；`load_gaps` 的标题排序改为解密后 Python 排序，不依赖 SQL 明文字符串比较。

**PDF**

- 上传与示例项目的 PDF 一律以 `.pdf.enc` 落盘；解析时使用 0600 临时明文文件（`upload_*.part`），解析/加密完成后立即删除。
- DB `papers.path` 指向 `.pdf.enc`；`GET /papers/{id}/file` 读取密文、校验 HMAC、解密后返回 `application/pdf`。
- 删除单篇/项目/工作区会删除 `.enc`；启动迁移会清理遗留 `.part`，不保留明文 PDF。
- `--no-tls` 只影响传输；静态加密始终开启，没有“关闭静态加密”的开关。

### 3.3 旧数据迁移（v0.8/v0.9 → v0.9.2）

启动时自动执行，失败即报错退出并保留原文件：

1. `ALTER TABLE` 增加 `papers.pages_enc`；旧 DB 字段逐列加密（已是 `enc1:` 的跳过，可重复运行）。v0.9.1 起 `evidence.cue` 也纳入迁移，旧 v0.9 数据启动时会补加密。
2. 旧 `pages` 逐页明文序列化为加密 `pages_enc`，随后删除旧 `pages` 行。
3. `<data-dir>/files/**/*.pdf` 加密为 `.pdf.enc`，更新 `papers.path`，再删除明文；孤立 `.pdf`/`.part` 一并处理。
4. 迁移后执行 WAL checkpoint + `VACUUM`，并用 `PRAGMA secure_delete=ON` 减少旧明文残留。
5. 写入 `app_meta.key_check`；后续启动校验密钥。

迁移失败会打印 `migration_failed` 并中止启动；错误文案统一提示“请检查磁盘空间/目录写权限/系统 openssl；服务未启动；原文件保留”，不包含路径或密钥。不会静默丢数据或降级明文。迁移前仍建议自行复制数据目录做备份（应用本身不提供备份）。

### 3.4 密钥丢失、轮换与备份

- **密钥丢失不可恢复**：`PAPERGAP_DATA_KEY`/`.pg_key` 丢失或被替换后，已加密的 SQLite 字段与 PDF 无法解密，应用不会回退明文。
- **未实现密钥轮换**；如需换密钥，必须先在旧密钥可用时导出/重建数据，当前版本不提供自动重加密工具。
- 未接入云端、LLM、第三方存储或备份服务；没有“零留存/供应商条款”可声明。本地删除后应用内不可恢复。

### 3.5 性能影响

- 每个敏感文本字段写入/读取会调用一次系统 `openssl` 子进程（毫秒级）；1500 页文本按“每篇一个加密 blob”处理，避免逐页 1500 次进程调用。
- 进程内维护有界明文缓存（仅内存，重启清空）：同一进程内分析保存后立即回读项目不再重复解密；冷启动后首次读取大量证据仍需逐字段解密。
- 自测（2026-12-05，本机 macOS，隔离数据目录，30 篇 × 50 页 = 1500 页）：上传约 2 秒；分析约 58 秒（3000 条证据、2 个正式缺口）；分析后同进程读取项目约 0 秒。1 篇 × 50 页分析约 5 秒，10 篇 × 50 页约 19 秒。远低于 PRD 10 分钟 p95 门槛；冷启动后首次读取 3000 条证据约 100 秒，属于逐字段解密的预期成本。
- SQLite 仅敏感字段为密文，无法对这些字段做 SQL 明文排序/比较；已在 DB 层改为解密后处理，功能语义不变。

---

## 4. 本地数据与匿名工作区

- SQLite：`<data-dir>/app.db`；加密 PDF：`<data-dir>/files/<project_id>/<paper_id>.pdf.enc`；密钥：`<data-dir>/.pg_key`（env 模式无此文件）；TLS：`<data-dir>/tls/`。
- 浏览器首次请求时获得匿名 workspace token（`ws_` + 32 字节 URL-safe 随机数），保存在 HttpOnly cookie 与 localStorage；项目按 token 隔离。服务端 `workspaces` 表校验 token 是否存在。
- 首页“复制工作区链接”生成当前 scheme 的 fragment 链接；其他浏览器打开后恢复同一工作区。
- 删除工作区会删除全部项目、加密 PDF、逐页密文与派生结果；MVP 不额外保留备份。
- 服务只监听本机地址（默认 127.0.0.1），不调用外部 API、LLM、CDN。PDF 与文本不会离开本机。
- 静态加密默认开启；传输默认 HTTPS。详见 §3。

---

## 5. API（测试/自动化）

统一错误格式：

```json
{"error": {"code": "project_not_found", "message": "项目不存在……"}}
```

工作区 token 可通过 `X-Workspace-Token` 请求头或 `pg_workspace` cookie 传递，请求头优先。第一次调用 `GET /api/projects`、`POST /api/projects` 或 `POST /api/demo` 后，响应头和响应体（创建项目时）会带 token；后续请求使用它。同一 keep-alive 连接上的每个请求独立解析 token。

以下示例均使用默认 HTTPS 与自签名证书（`-k` 跳过本机证书校验；生产/验收环境可先按 §1.1 信任证书后去掉 `-k`）：

```bash
# 健康检查
curl -k -sS https://127.0.0.1:8765/api/health

# 创建项目并保存 token（响应头为 X-Workspace-Token）
curl -k -sS -D /tmp/pg-headers -H 'Content-Type: application/json' \
  -d '{"name":"测试项目"}' \
  https://127.0.0.1:8765/api/projects -o /tmp/pg-create.json
TOKEN=$(awk 'tolower($1)=="x-workspace-token:"{print $2}' /tmp/pg-headers | tr -d '\r')
PID=$(python3 -c 'import json;print(json.load(open("/tmp/pg-create.json"))["id"])')

# 工作区链接 / 跨浏览器恢复
curl -k -sS -H "X-Workspace-Token: $TOKEN" https://127.0.0.1:8765/api/workspace
curl -k -sS -H 'Content-Type: application/json' \
  -d '{"token":"ws_xxx"}' https://127.0.0.1:8765/api/workspace/attach
curl -k -sS -X POST -H 'Content-Type: application/json' -d '{}' \
  https://127.0.0.1:8765/api/workspace/new

# 上传 PDF（可多文件）
curl -k -sS -H "X-Workspace-Token: $TOKEN" \
  -F 'files=@mvp/samples/Temporal Graph Learning under Distribution Shift.pdf' \
  https://127.0.0.1:8765/api/projects/$PID/papers

# 题录导入（摘要级/未验证；title 必填）
curl -k -sS -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"A Metadata Paper","authors":"A. Author","year":2024,"venue":"Journal","doi":"10.1234/x","abstract":"..."}' \
  https://127.0.0.1:8765/api/projects/$PID/papers/metadata

# 标题相似时：confirm_similar=true 保留两者，或 merge_paper_id 合并
curl -k -sS -H "X-Workspace-Token: $TOKEN" \
  -F 'files=@paper.pdf' -F 'confirm_similar=true' \
  https://127.0.0.1:8765/api/projects/$PID/papers

# 编辑元数据
curl -k -sS -X PATCH -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"authors":"New Author","year":2023,"doi":"10.1234/y"}' \
  https://127.0.0.1:8765/api/projects/$PID/papers/PAPER_ID

# 分析 / 进度 / 并发
curl -k -sS -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{}' https://127.0.0.1:8765/api/projects/$PID/analyze
curl -k -sS -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/projects/$PID/analyze/status

# 方向修改（已有结果时标待重算）
curl -k -sS -X PATCH -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"direction":{"interest":"新方向"}}' \
  https://127.0.0.1:8765/api/projects/$PID

# 确认重算并保留编辑
curl -k -sS -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"confirm_reset":true,"preserve_edits":true}' \
  https://127.0.0.1:8765/api/projects/$PID/analyze

# 题录/缺口/选题/论证卡/提纲
curl -k -sS -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"gap_ids":["g_xxx"]}' https://127.0.0.1:8765/api/projects/$PID/topics
curl -k -sS -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"topic_id":"t_xxx_1"}' https://127.0.0.1:8765/api/projects/$PID/argument
curl -k -sS -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{}' https://127.0.0.1:8765/api/projects/$PID/outline

# 证据定位：PDF inline（解密后返回）/ 某页文本
curl -k -sS -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/projects/$PID/papers/PAPER_ID/file -o paper.pdf
curl -k -sS -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/projects/$PID/papers/PAPER_ID/pages/2

# 四条删除路径
curl -k -sS -X DELETE -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/projects/$PID/papers/PAPER_ID
curl -k -sS -X DELETE -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/projects/$PID/analysis
curl -k -sS -X DELETE -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/projects/$PID
curl -k -sS -X DELETE -H "X-Workspace-Token: $TOKEN" \
  https://127.0.0.1:8765/api/workspace

# 导出（report 需要已有论证卡）
curl -k -sS -H "X-Workspace-Token: $TOKEN" \
  'https://127.0.0.1:8765/api/projects/'$PID'/export?kind=report'
```

### 端点

| Method | Path | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查、PDF parser 状态、版本、限制、TLS/加密状态与密钥来源（不含密钥） |
| GET | `/api/workspace` | `{token, link}`；link 为当前 scheme 的 `#workspace=<token>` fragment |
| POST | `/api/workspace/attach` | `{token}` 校验并设置 cookie，返回项目列表；无效 401 `invalid_workspace` |
| POST | `/api/workspace/new` | 新建匿名工作区并设置 cookie；用于无效 workspace 恢复页，不依赖旧 token |
| DELETE | `/api/workspace` | 删除当前工作区全部项目与密文文件，返回回执 |
| GET | `/api/projects` | 当前工作区项目列表 |
| POST | `/api/projects` | `{name}` 创建；超过 20 个返回 429 `project_limit` |
| GET | `/api/projects/{id}` | 项目全量（papers/evidence/gaps/topics/argument/outline/stats；业务明文） |
| PATCH | `/api/projects/{id}` | `{name}` 或 `{direction}`；方向实际变化且有结果时标 `needs_reanalysis` |
| DELETE | `/api/projects/{id}` | 删除项目与密文文件，返回 `deletion_receipt` |
| POST | `/api/projects/{id}/papers` | multipart，字段名 `files`；可带 `confirm_similar` / `merge_paper_id`；落盘为 `.pdf.enc` |
| POST | `/api/projects/{id}/papers/metadata` | 题录导入（`source_type=metadata`，不进证据） |
| GET | `/api/projects/{id}/papers/{paper_id}` | 单篇文献及逐页文本（验证页码/越界；从密文解密） |
| PATCH | `/api/projects/{id}/papers/{paper_id}` | 编辑 `title/authors/year/venue/doi/abstract` |
| GET | `/api/projects/{id}/papers/{paper_id}/file` | 读取 `.pdf.enc`、校验 HMAC、解密后返回 PDF inline，支持 `#page=N` |
| GET | `/api/projects/{id}/papers/{paper_id}/pages/{page_no}` | 返回该页文本（1 起；解密） |
| DELETE | `/api/projects/{id}/papers/{paper_id}` | 移除文献与密文；保留其余结果并标待重算，带回执 |
| DELETE | `/api/projects/{id}/analysis` | 删除派生结果，保留文献与方向，带回执 |
| POST | `/api/projects/{id}/analyze` | 可选 `{direction, confirm_reset, preserve_edits}`；409 确认；429 并发；200 可带 `partial` |
| GET | `/api/projects/{id}/analyze/status` | 内存 job 状态/阶段/百分比/ETA |
| PATCH | `/api/projects/{id}/gaps/{gap_id}` | `{selected, note}` 保存选择/备注（备注加密存储） |
| POST | `/api/projects/{id}/topics` | `{gap_ids:[1–3]}` 生成每个缺口 2 个候选（含四维可行性/风险） |
| POST | `/api/projects/{id}/argument` | `{topic_id}` 生成/打开论证卡 |
| PATCH | `/api/projects/{id}/argument` | 编辑论证卡字段；仅实际变化时写 `edited_at`/`edit_history`，并把已有提纲标过期 |
| POST | `/api/projects/{id}/outline` | 生成/重新生成综述提纲基础版 |
| PATCH | `/api/projects/{id}/outline` | `{sections:[{title,claim,evidence_ids}]}` 保存编辑后的提纲 |
| GET | `/api/projects/{id}/export?kind=report\|evidence\|audit\|outline` | 返回 Markdown（含生成信息；不含密钥/绝对路径） |
| POST | `/api/demo` | 使用 `samples/` 创建并跑通示例项目；受 20 项目上限约束 |

### 限制与错误码（摘要）

| 场景 | HTTP | code |
| --- | --- | --- |
| 非 PDF / 0 字节 / 解析失败 / 加密 / 无文本 | 400（单文件批次全失败时） | `upload_failed` / `empty_file` / `not_pdf` / `parse_failed` 等，明细在 `upload_errors` |
| 单文件 >50MB | 400（明细） | `file_too_large` |
| 项目总量 >300MB | 422 | `project_size_limit` |
| 项目 >1500 页 | 422 | `project_page_limit` |
| >30 篇/项目 | 400 | `too_many_papers` |
| >20 个活跃项目/工作区 | 429 | `project_limit`（`limit`） |
| 标题相似 >0.9 | 409 | `similar_title`（`similar_title` 候选 / `confirm_field` / `merge_field`） |
| 已有结果未确认重算 | 409 | `needs_confirmation`（`reset_items` / `preserve_items`） |
| 同工作区并发分析 | 429 | `analysis_in_progress`（`retry_after`） |
| 存储失败 | 507 | `storage_error` |
| 加密/写入密文失败 | 500 | `encryption_failed` |
| 解密失败/密文损坏 | 500 | `decryption_failed` |
| HMAC 完整性校验失败 | 500 | `integrity_error` |
| 密钥缺失/不可读/格式错误 | 启动失败 | `key_unavailable`（HTTP 服务不启动） |
| 密钥与已有数据不匹配 | 启动失败 | `key_mismatch`（HTTP 服务不启动） |
| 数据迁移失败（含加密/解密/HMAC 失败） | 启动失败 | `migration_failed`（HTTP 服务不启动，保留原文件；提示检查磁盘空间/目录写权限/系统 openssl） |
| 系统 openssl 不可用 | 启动失败 | `openssl_unavailable`（HTTP 服务不启动） |
| 无效/过期工作区 | 401 | `invalid_workspace` |
| 题录字段非法 | 400 | `invalid_metadata` |
| 页/文献不存在 | 404 | `page_not_found` / `paper_not_found` / `file_not_found` / `no_pages` |
| 请求体过大 | 413 | `request_too_large` |

未知服务端异常仍返回 500 `internal_error`，不打印密钥；详细 traceback 只写服务端 stderr，不进入响应或导出。

---

## 6. 规则引擎与边界

- 证据：英文/中文线索句（limitation、future work、gap、underexplored、lack、不足、缺乏等）；保留文献、页码、原文、线索、强度、主题、字符起止与 quote_hash。
- 分组：按主题短语/关键词与证据类型聚合；类型不一致时按证据权重选主类型，避免同一主题被拆碎。
- 正式性：≥2 篇独立文献或跨文献证据；单篇为待验证假设；0 证据不生成缺口。
- Top 5：跨文献数 → 证据强度 → 置信度 → 标题，确定性排序（标题为解密后 Python 排序）。
- 选题：每个选中的正式缺口生成 2 个规则模板候选；字段含题目、研究问题、方法、数据、可行性四维、风险四类、引用证据；方向只影响可行性与风险文案。
- 论证卡：规则生成后可在 UI 编辑并持久化；仅当字段实际变化时记录 `edited_at` 与编辑历史；审计包标记用户编辑。
- 提纲：章节 + 论点 + 可用证据；可编辑/保存/导出，不生成综述初稿；论证卡更新后标记过期并保留旧章节。

**不包含**：真实 LLM 调用、OCR、DOI/arXiv 自动抓取、账号/团队、Word/PDF 导出、文献地图、受控追问、选题对比矩阵、跨平台部署、密钥轮换、云端备份。前端不显示这些功能；无 LLM 即无模型超时/限流/拒答路径。

---

## 7. 自测（开发自检，不作为验收依据）

开发自测使用隔离数据目录、`python3 -m py_compile`、Python 3.9 标准库 API 脚本与系统 curl/openssl 完成，覆盖：默认 HTTPS、证书 SAN/有效期/私钥 0600、明文 HTTP 拒绝、`POST /workspace/attach`、完整 API 流程、SQLite/PDF 静态加密、密钥 0600、HMAC 篡改拒绝、v0.8 明文数据迁移、四条删除路径与回执、性能抽样。详细命令与结果由本轮 Dev 返回主会话记录；不以自测代替 Test/Accept。

示例命令：

```bash
python3 -m py_compile mvp/*.py
node --check mvp/web/app.js

# 隔离目录启动默认 HTTPS
python3 mvp/server.py --port 8876 --data-dir /tmp/papergap-selftest
curl -k -sS https://127.0.0.1:8876/api/health | python3 -m json.tool
openssl s_client -connect 127.0.0.1:8876 -servername localhost </dev/null
curl -sS http://127.0.0.1:8876/api/health   # 预期握手失败（非 TLS）

# 证书 SAN / 有效期 / 私钥权限
openssl x509 -in /tmp/papergap-selftest/tls/cert.pem -noout -text | grep -A2 "Subject Alternative Name"
openssl x509 -in /tmp/papergap-selftest/tls/cert.pem -noout -dates
stat -f '%Sp %N' /tmp/papergap-selftest/tls/key.pem /tmp/papergap-selftest/.pg_key

# 示例项目（默认 HTTPS）
curl -k -sS -X POST -H 'Content-Type: application/json' -d '{}' \
  https://127.0.0.1:8876/api/demo | python3 -m json.tool | head -40

# 已有派生结果时，重新分析会先返回 409；确认并默认保留编辑后重试：
curl -k -sS -X POST -H "X-Workspace-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"confirm_reset":true,"preserve_edits":true}' \
  https://127.0.0.1:8876/api/projects/$PID/analyze

# 需要观察硬超时部分结果时，可调低超时做自测：
PAPERGAP_ANALYSIS_TIMEOUT_SECONDS=1 python3 mvp/server.py --port 8877 \
  --data-dir /tmp/papergap-timeout-selftest

# 静态检查（示例；路径按实际数据目录替换）
strings /tmp/papergap-selftest/app.db | grep -F "测试标题" || echo "no plaintext title"
strings /tmp/papergap-selftest/app.db-wal | grep -F "测试标题" || echo "no plaintext title in WAL"
head -c 8 "/tmp/papergap-selftest/files/<project_id>/<paper_id>.pdf.enc" | xxd
find /tmp/papergap-selftest/files -name '*.pdf' -print   # 应为空

# 密钥来源切换与权限
PAPERGAP_DATA_KEY='<64-hex-or-base64-or-passphrase>' python3 mvp/server.py \
  --port 8878 --data-dir /tmp/papergap-env-key
```

示例项目应包含：4 篇解析成功文献、至少 1 条正式缺口、至少 1 条待验证假设、候选选题（含四维矩阵）、论证卡和提纲。

前端冒烟：HTTPS 打开首页（首次确认自签名证书）→ 示例项目 → 缺口筛选 → 选题/论证卡 → 工作台/定位原文 → 导出；页面不发起外部网络请求。

开发自测结果不构成验收结论；Test 独立执行并产出 `tests/report.md`，Accept 独立判定。

---

## 8. 已知限制

- 只支持 macOS；非 macOS 上服务可启动但 PDF 解析不可用。
- 只用文本层 PDF；不支持 OCR、加密 PDF、复杂双栏版式；页序异常时以 PDFKit 页面顺序为准。
- 元数据抽取是启发式：可能把页眉/首行误判为标题，或抽不到作者/年份/DOI/摘要；抽不到保持为空，不编造，可手动编辑。
- 规则引擎不判断文献质量、不保证选题创新性；主题短语/中文切分为轻量启发式，可能漏抽或把相关主题合并。
- 示例 PDF 是程序生成的极简文本层 PDF，只用于演示，不代表真实论文。
- PDF 解析失败文件保留在清单中，可重试或移除；不会静默改写为成功。
- 分析硬超时只在 engine 按页检查点触发；若单页解析本身超过底层 PDFKit 子进程超时（120 秒/文件），该文件会以解析错误结束。
- 不做项目归档（30 天/90 天规则未实现）；工作区上限只靠删除释放。
- 自签名证书会触发浏览器警告；需要按 §1.1 手动信任，未做公共 CA/ACME。
- 静态加密保护的是数据目录中的 SQLite 内容字段与 PDF；schema、ID、时间、计数、状态、类型、页码、哈希等元数据仍为明文，操作系统/磁盘级攻击面不在本 MVP 防护范围。
- 密钥丢失不可恢复；未实现密钥轮换、密码修改、HSM/钥匙串托管、云端备份或第三方密钥管理。
- 逐字段 OpenSSL 子进程带来读取代价：大量证据的冷启动首次读取会明显慢于 v0.8（自测 3000 条证据约 100 秒）；同进程分析后回读有内存缓存。
- 删除是应用层删除：不保留应用内备份，但底层文件系统/磁盘快照是否可恢复取决于运行环境；删除回执不承诺物理擦除。
- 不做跨工作区协作、分片续传、云端备份。

---

## 9. 版本与回滚

- 本目录当前为 `mvp/` v0.9.2（`APP_VERSION=mvp-0.9.2`，`Server: PaperGapMVP/0.9.2`，规则集 `pg-rules-0.1`，引擎版本 `pg-engine-0.8`；engine 规则未改，故版本如实保持 0.8）。
- v0.9.2 变更：迁移路径（`db.migrate_pdf_files` 中的加密/解密，包括孤立 `.pdf`/`.enc` 处理）捕获 `CryptoError` 并统一重抛 `migration_failed`；错误文案不含路径/密钥，仍中止启动并保留原文件。正常上传/运行时的 `storage_error` 不变。`APP_VERSION`、UI/README/health 同步为 v0.9.2。
- v0.9.1 变更：在 v0.9 基础上把 `evidence.cue` 纳入 SQLite 静态加密（旧 v0.9 数据启动时补加密）；版本说明同步为 v0.9.1。
- v0.9 变更：默认 HTTPS + 自签名证书（`mvp/tls.py`）；AES-256-CBC+PBKDF2 + HMAC-SHA256 静态加密（`mvp/crypto.py`）；SQLite 敏感字段与 `pages_enc` 加密；PDF `.pdf.enc`；v0.8 明文数据迁移；health/UI/README 加密状态；错误码与密钥丢失/迁移失败处理。
- 上一版（v0.9.1）快照：`versions/server_v0.9.1_1206.py`、`versions/db_v0.9.1_1206.py`、`versions/README_v0.9.1_1206.md`、`versions/app_v0.9.1_1206.js`、`versions/index_v0.9.1_1206.html`；更早的 v0.9/v0.8 快照仍保留在 `versions/`。
- 回滚：从 `versions/` 取目标快照复制回 `mvp/` 对应位置（去掉版本日期后缀），并在 `dialog.md` 登记原因与目标版本；不要删除历史快照。回滚 v0.9.2 前注意：v0.9.2/v0.9.1/v0.9 已把旧库字段/PDF 加密，直接换回 v0.8 代码无法读取加密数据；需同时恢复 v0.8 数据目录备份。
- 磁盘上的旧 `app.db` 启动时会自动补齐新列、回填并迁移加密；旧项目可直接打开（迁移失败则中止启动并保留原文件）。
