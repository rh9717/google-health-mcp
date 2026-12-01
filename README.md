# Fitbit Air × Claude：自己搭一个 AI 健康助理

> **English summary:** A self-hosted remote MCP server that lets Claude (web and mobile) read your Fitbit Air data through the Google Health API. It adds a daily health report page whose numbers are computed by code, and whose plain-language insights are written by one AI and checked by code plus a second, independent AI reviewer before they are published. It runs on Google Cloud Run for free or close to free. Your secrets stay in environment variables, and your health data stays in your own private bucket. Deploy guide: [DEPLOY_ZH.md](DEPLOY_ZH.md) (Chinese, maintained) and [DEPLOY_EN.md](DEPLOY_EN.md) (original English guide).

这是一个业余项目：把 **Fitbit Air 手环**的数据接到 **Claude**。手机和网页上都可以直接问"我最近睡得怎么样"，每天还会自动生成一份看得懂的健康日报。

**不做医疗诊断。** 所有提示都只是健康参考，身体不舒服请去看医生。

---

## 它能做什么

- **在 Claude 里随时问健康数据**：睡眠、心率、HRV（心率变异性）、呼吸频率、皮肤温度、步数、VO2 max（最大摄氧量）等。Claude 会先拿你过去的数据做对比，再回答。
- **每日健康报告网页**：
  - 4 个关键指标卡片，外加一个"可能的生病早期信号"提醒。这个提醒由代码按你自己 28 天的基线判断，不是 AI 拍脑袋得出的。
  - 每张图都可以左右滑动，看 90 天的历史。
  - 每张图下面有三段解读："昨晚/今天""趋势""留意"。
- **每周和每月小结**：按周、按月汇总趋势。

## 整体架构

```mermaid
flowchart LR
  A[Fitbit Air 手环] -- 蓝牙 --> B[手机 Google Health app]
  B -- 同步 --> C[Google Health API]
  C -- 只读 OAuth --> D[你的 Cloud Run 服务器<br/>本仓库代码]
  D -- MCP 工具 --> E[Claude 网页 / 手机 app]
  D -- 报告网页 --> F[浏览器]
  D <-- AI 洞察 / 缓存 --> G[(你自己的私有存储桶)]
```

- 手环只和手机 app 通信，app 大约每 15 分钟同步一次。所以这里说的"实时"，指的是"和你手机最后一次同步一样新"。
- 服务器部署在**你自己的** Google Cloud 项目里，不经过任何第三方服务器。

## AI 洞察是怎么写出来的：写稿和审稿分开

报告里的文字由 AI 撰写，但数字全部由代码计算。流程如下：

```mermaid
flowchart TD
  F[① 代码算出「事实清单」<br/>get_insight_facts] --> W[② AI 写草稿]
  W --> V[③ 代码检查<br/>check_insights：数字是否都来自事实清单、<br/>字数、禁用词如「确诊」]
  V --> R[④ 另一个 AI 独立审稿<br/>只看事实清单 + 草稿 + 评分标准，<br/>看不到写稿 AI 的思路]
  R -- 不合格 --> W
  R -- 合格 --> S[⑤ 存进私有存储桶<br/>save_insights]
  S --> P[报告网页显示]
```

- **为什么要两个 AI？** 和写稿、审稿分开是一个道理：审稿的 AI 是一个全新的子智能体（sub-agent），它看不到写稿 AI 的推理过程，只能拿数据去核对，所以不会跟着写稿 AI 一起犯错。第一次实际运行时，13 段解读里有 8 段被它退回重写。
- 每段文字都会记录是哪个模型写的、哪个模型审的，显示在网页上。
- 某一段改了一次还没通过，网页就改用代码模板生成的那一版，不会显示没审过的内容。
- 数据更新以后，旧的解读会被标成"过期"，然后自动换回模板。

## 工具一览（MCP tools）

| 工具 | 作用 |
|---|---|
| `get_daily_report` | 30 天汇总和 90 天历史，回答健康问题时首选 |
| `get_period_summary` | 周和月小结 |
| `get_sleep` / `get_hrv` / `get_resting_heart_rate` | 睡眠、心率变异性、Fitbit 每日估算的静息心率 |
| `get_sleep_heart_rate` | 用原始心率读数算出昨晚的睡眠最低心率和平均心率 |
| `get_daily_activity` / `get_activity_timeline` / `get_workouts` | 每日活动量、一天内的活动时间线、运动记录 |
| `get_data_points` | 读取任意数据类型的原始数据点 |
| `get_insight_facts` → `check_insights` → `save_insights` | 上面的 AI 洞察流程 |
| `get_insights` | 读出网页上显示的原文和它依据的事实，用于追问 |

## 安全设计（这个仓库是公开的）

| 风险 | 做法 |
|---|---|
| 别人连上你的服务器 | 只有 `https://<服务>/<密钥>/mcp` 和 `/<密钥>/report` 能访问，其他地址一律返回 404（见 `guard.py`）。密钥至少 32 个字符，随机生成 |
| 密钥进了代码库 | 密钥、OAuth 的 client secret、refresh token 都只放在 `env.yaml`（本地）和 Cloud Run 的环境变量里。`.gitignore` 和 `.gcloudignore` 会挡住这些文件，`Dockerfile` 也只复制代码文件 |
| 不小心提交了密钥 | `tests/test_no_secrets.py` 会扫描所有要发布的文件，发现像密钥的内容（Google OAuth secret、token、API key、私钥、带密钥的网址、项目编号等）就让测试失败 |
| 健康数据进了代码库 | AI 洞察、事实快照、心率缓存都只存在你自己项目里的**私有**存储桶（开启了 public access prevention），不进 GitHub |
| 权限太大 | 只申请 Google Health 的 `.readonly` 只读权限，所有工具都只读，不会改你的数据 |

**如果密钥泄露了**：删掉 `env.yaml` 里 `MCP_PATH_SECRET` 那一行，重新执行部署指南里的 C、D 两步，会生成新的网址，旧网址立刻失效。OAuth client secret 泄露的话，到 Google Cloud 控制台的 Credentials 里重置它。

**提交代码前**，可以先跑一遍检查：

```bash
python3 -m unittest discover -s tests
```

- `python3 -m unittest`：用 Python 自带的测试工具运行测试
- `discover -s tests`：自动找出 `tests` 文件夹里的全部测试

## 快速开始

全程在浏览器里的 Google Cloud Shell 完成，电脑上不用安装任何东西。照着 **[DEPLOY_ZH.md](DEPLOY_ZH.md)** 一步步做：

1. **A–B**：建 Google Cloud 项目，开启 Google Health API，设置只读 OAuth
2. **C**：在 Cloud Shell 里完成一次授权，生成 `env.yaml`
3. **D–E**：部署到 Cloud Run，然后自检
4. **F**：在 claude.ai 的 Connectors 里添加服务器网址（选 "No sign-in needed"）
5. **H**：建私有存储桶，用来保存 AI 洞察

费用：Cloud Run 和 Cloud Storage 都有免费额度，个人使用一般在免费范围内。账单以你自己的 Google Cloud 为准。

## 项目结构

```
google_health_mcp.py   MCP 服务器：调用 Google Health API，提供各个工具
guard.py               密钥路径保护（不带密钥的请求返回 404）
get_refresh_token.py   在 Cloud Shell 里完成 OAuth 授权，写入 env.yaml
report/
  metrics.py           计算每日指标、基线、生病早期信号、周和月汇总
  changes.py           比较今天和昨天：新出现、已恢复、持续中的状态
  facts.py             生成「事实清单」，给 AI 写解读用
  prompts.py           写稿规则、审稿标准、服务器说明
  validate.py          代码检查（数字来源、字数、禁用词）
  insights.py          代码模板版解读（AI 没写或没通过时用）
  render.py / web.py   报告网页
  store.py             私有存储桶的读写
  vendor_ow/           来自 open-wearables 的睡眠算法（MIT）
tests/                 单元测试，包括密钥扫描
```

## 已知限制

- **约每 7 天要重新授权一次**：OAuth 处于 Testing 模式时，refresh token 大约 7 天过期。重新授权的步骤见 DEPLOY_ZH.md 里的"每周续期"。
- **原始心率读数很多**：一晚有几千个读数，请求太多会被 Google 限流（返回 429）。服务器会缓存每晚的结果，并在被限流后自动等一会儿再试。
- **数据只和手机最后一次同步一样新。**
- **生病早期信号**是基于统计的提醒（和你自己的 28 天基线相比偏离较大），不是诊断。

## 致谢与许可

- 基础代码 fork 自 [KaalaAadmi/google-health-mcp](https://github.com/KaalaAadmi/google-health-mcp)，作者 Arnav Bhattacharya。原项目目前没有声明开源许可证。
- `report/vendor_ow/` 的睡眠算法来自 [the-momentum/open-wearables](https://github.com/the-momentum/open-wearables)，使用 MIT 许可证，详见该文件夹里的 `LICENSE` 和 `UPSTREAM_COMMIT`。
- 本仓库新增和修改的部分使用 MIT 许可证，原项目那部分不在其内，详见 [LICENSE](LICENSE)。已经去请原作者补上许可证。
