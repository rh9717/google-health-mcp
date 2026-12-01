# 部署步骤（中文版，全程在浏览器里完成）

目标：把 Fitbit Air 的数据通过 Google Health API 接到 Claude，手机上也能直接问。
全程使用 **Google Cloud Shell**（Google Cloud 控制台里自带的浏览器终端），电脑上不用安装任何东西。

> 和原项目的区别：加了**访问密钥**。只有 `https://<服务地址>/<密钥>/mcp` 这个网址能访问，其他网址一律返回 404。
> 密钥只存在 `env.yaml` 和 Cloud Run 的环境变量里，不在代码里，也不会上传到 GitHub。
> 把完整网址当作密码保管；如果泄露了，删掉 `env.yaml` 里的 `MCP_PATH_SECRET` 那一行，重新执行 C、D 两步就会生成新的密钥。

---

## A. Google Cloud 项目（每个账号只做一次）

1. 打开 https://console.cloud.google.com ，用 Fitbit Air 绑定的 Google 账号登录。
2. 选择（或新建）项目，记下 **Project ID**。
3. 打开 **APIs & Services → Library**，搜索 **Google Health API**，点 **Enable**。

## B. OAuth 授权设置（只做一次）

控制台里这部分现在叫 **Google Auth Platform**，以前叫 OAuth consent screen，名字会随改版变化。

1. **Audience**：User type 选 **External**，Publishing status 保持 **Testing**；在 **Test users** 里加入你自己的 Google 账号。
2. **Data access**：添加这 4 个只读 scope：
   - `.../auth/googlehealth.activity_and_fitness.readonly`
   - `.../auth/googlehealth.health_metrics_and_measurements.readonly`
   - `.../auth/googlehealth.sleep.readonly`
   - `.../auth/googlehealth.nutrition.readonly`
3. **Clients → Create client**：类型选 **Desktop app** → 创建后点 **Download JSON**。
4. 把下载的文件**改名为 `client_secret.json`**。

## C. 在 Cloud Shell 里拿授权（第一次做；之后约每 7 天重做一次）

1. 打开 https://shell.cloud.google.com ，等终端启动。
2. 复制粘贴：
   ```bash
   git clone https://github.com/rh9717/google-health-mcp
   cd google-health-mcp
   pip install --user --quiet google-auth-oauthlib
   ```
3. 上传密钥文件：点终端右上角 **⋮（More）→ Upload**，选 `client_secret.json`。它会被传到主目录，再执行：
   ```bash
   mv ~/client_secret.json .
   ```
4. 运行：
   ```bash
   python3 get_refresh_token.py
   ```
   - 打开它打印的链接，用你的 Google 账号登录并点 **同意**。
   - 浏览器会跳到 `http://localhost:8085/...` 并显示"无法访问此网站"，**这是正常的**。
   - 把浏览器地址栏里的**完整网址**复制，粘贴回终端，按回车。
   - 看到 `Saved to env.yaml` 就成功了。**不要把 env.yaml 的内容发给任何人，包括 AI。**

## D. 部署到 Cloud Run（第一次做；改代码后重做）

把下面的 `你的PROJECT_ID` 换成 A 步骤记下的 Project ID，然后整段复制：

```bash
gcloud config set project 你的PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com
gcloud run deploy google-health-mcp \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --env-vars-file env.yaml
```

中途如果问 "create Artifact Registry repository?"，输入 `Y`。完成后会显示 **Service URL**。

> `--allow-unauthenticated` 的意思是"Google 不在门口拦人"，因为 claude.ai 没法提供 Google 身份。
> 真正的门锁是网址里的密钥，由代码里的 guard 检查。

## E. 自检

```bash
URL=$(gcloud run services describe google-health-mcp --region us-central1 --format='value(status.url)')
SECRET=$(python3 -c "import json;print([json.loads(l.split(':',1)[1]) for l in open('env.yaml') if l.startswith('MCP_PATH_SECRET')][0])")
curl -s -o /dev/null -w "不带密钥: %{http_code}（应为 404）\n" "$URL/mcp"
curl -s -o /dev/null -w "带密钥:   %{http_code}（应为 400 或 406，说明服务正常）\n" "$URL/$SECRET/mcp"
echo "Connector 网址：$URL/$SECRET/mcp"
```

## F. 连接 Claude

1. 在**电脑浏览器**打开 claude.ai → **Settings → Connectors → Add custom connector**。
2. Name 填 `Fitbit Air`，URL 填 E 步骤最后打印的 Connector 网址 → **Add**。
3. 新开一个对话，问："我最近 7 天睡得怎么样？"
4. 在网页版添加之后，手机 Claude app 就能直接使用。

## 每周续期（Testing 模式下授权约 7 天过期）

症状：Claude 调用工具时报错，日志里提到 `invalid_grant`。在 Cloud Shell 里执行：

```bash
cd ~/google-health-mcp
python3 get_refresh_token.py
gcloud run services update google-health-mcp --region us-central1 --env-vars-file env.yaml
```

密钥会保留，所以 connector 网址不变，Claude 那边不用改。

---

## 后续计划（正式版）

- [ ] **开放全部只读权限**：除了现在这 4 个，再加上 Google Health API 的其他 `.readonly` scope（如 mindfulness、symptoms、reproductive health 等）。做法：在 Data access 里勾选，同步修改 `google_health_mcp.py` 和 `get_refresh_token.py` 里的 `SCOPES`，再重新执行 C 节和 `gcloud run services update`。
- [ ] **把"网址密钥"升级为完整的 OAuth 登录**：开放更多敏感数据之前优先完成。
- [ ] **解决每 7 天重新授权的问题**。


## H. AI 洞察的存储桶（一次性设置）

AI 写好的洞察存在你自己 Google Cloud 项目里的**私有**存储桶，不放 GitHub（这个仓库是公开的）。在 Cloud Shell 里运行：

```bash
PROJECT_NUMBER=$(gcloud projects describe "$(gcloud config get-value project)" --format='value(projectNumber)')
BUCKET=health-insights-$PROJECT_NUMBER
gcloud storage buckets create gs://$BUCKET --location=us-central1 --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets add-iam-policy-binding gs://$BUCKET \
  --member=serviceAccount:$PROJECT_NUMBER-compute@developer.gserviceaccount.com --role=roles/storage.objectAdmin
gcloud run services update google-health-mcp --region us-central1 --update-env-vars INSIGHTS_BUCKET=$BUCKET
echo "INSIGHTS_BUCKET: \"$BUCKET\"" >> ~/google-health-mcp/env.yaml
```

- 第 1 行：查出你自己项目的编号（project number），存进变量 `PROJECT_NUMBER`，不用手抄
- 第 2 行：给存储桶起名（名字全球唯一，用项目编号做后缀）
- 第 3 行：创建私有存储桶，`--public-access-prevention` 保证它不能被公开
- 第 4 行：只允许服务器的服务账号读写这个桶
- 第 5 行：告诉服务器桶的名字（`--update-env-vars` 只新增这一项，不动其他设置）
- 第 6 行：把桶名也写进 env.yaml，这样每周重新授权时不会把它覆盖掉

没有设置存储桶时，服务器会把洞察暂存在内存里，实例重启后就没了，所以要尽快设置。
