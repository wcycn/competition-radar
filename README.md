# Competition Radar — 计算机 / AI 竞赛奖金情报自动化推送系统

面向高校在校生（本/硕/博）的自动化竞赛收集与每日邮件推送工具。以 **中国一线大厂与国产算力高奖金赛事**（如华为昇腾算子大赛、阿里天池、百度飞桨、DataFountain/CCF、魔搭社区等）为最高优先级，同时广覆盖全网长尾官网、微信公众号与国际赛事，每天 **北京时间 09:00** 由 **GitHub Actions** 零服务器成本自动运行并推送到你的邮箱。

## 核心特性
- **双通道 + RSS 三层采集**：
  - 平台直采：阿里天池、魔搭社区、DataFountain、百度飞桨 AI Studio、Kaggle（可选 Key）。
  - 联网长尾 + 微信公众号发现：支持博查搜索 / Tavily / Serper，无 Key 时自动降级使用免费 Bing News RSS，定向捕捉昇腾算子大赛、大厂黑客松与 `mp.weixin.qq.com` 优质推文。
  - 通用 RSS 订阅：可在 `config/sources.yaml` 直接填入 WeWe-RSS 等公众号 RSS 源，零代码扩展。
- **LLM 防幻觉结构化抽取**：兼容任意 OpenAI 格式模型（DeepSeek-V3 / 智谱 GLM-4-Flash 免费 / Gemini Flash），只对首次出现的新增网页调用，日均几乎零费用。
- **奖金优先智能排序**：按「主办方梯队（中国大厂 40 分）+ 奖池力度（40 分）+ 在校生红利与绿卡福利（12 分）+ 个人偏好领域（8 分）」综合排序，全部权重可在 `config/scoring.yaml` 自由调整。
- **增量不刷屏推送**：每日只推「新发现比赛」+「距截止 7 / 3 / 1 天提醒（每节点只推一次）」；每周一附带「当前在办高奖金 Top 10 速览」。

---

## 本地快速试运行（1 分钟）

```bash
cd competition-radar
uv venv --python 3.11
uv pip install -e ".[dev]"

# 1. 运行单元测试
.venv/bin/pytest

# 2. 本地 Dry-Run 实测（抓真实平台最新数据并生成 HTML 邮件预览，不发邮件、不改状态库）
.venv/bin/python -m src.main --dry-run --preview-all --force-weekly
open output/preview_digest.html
```

---

## 10 分钟零成本部署到 GitHub Actions

### 第 1 步：创建 GitHub 仓库并推送代码（Public 仓库可享无限免费 Actions 额度）
```bash
git init
git add .
git commit -m "init: competition radar"
git branch -M main
git remote add origin https://github.com/<你的用户名>/competition-radar.git
git push -u origin main
```

### 第 2 步：准备你的邮箱 SMTP 授权码（以 QQ 邮箱为例，免费且微信同步弹窗）
1. 电脑登录网页版 QQ 邮箱 → **设置** → **账号**（或「常规」→「第三方服务」）。
2. 开启 **POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV 服务** 中的 **IMAP/SMTP 服务**。
3. 按提示发送验证短信，复制生成的 **16 位授权码**（这就是 `SMTP_PASS`，不是 QQ 密码）。
4. 发件邮箱 `SMTP_USER` 和收件邮箱 `MAIL_TO` 可以填**同一个 QQ 邮箱**（自己发给自己，微信「QQ邮箱提醒」会准点弹窗）。

### 第 3 步：在 GitHub 仓库配置 Secrets
进入仓库 `Settings -> Secrets and variables -> Actions -> New repository secret`，按需添加：

| Secret 名称 | 是否必填 | 示例 / 说明 |
| :--- | :---: | :--- |
| `SMTP_HOST` | 必填 | QQ 邮箱填 `smtp.qq.com`；163 填 `smtp.163.com`；Gmail 填 `smtp.gmail.com` |
| `SMTP_PORT` | 必填 | `465`（SSL 加密端口） |
| `SMTP_USER` | 必填 | `123456@qq.com` |
| `SMTP_PASS` | 必填 | 邮箱 16 位 SMTP 授权码 |
| `MAIL_FROM` | 可选 | 默认同 `SMTP_USER` |
| `MAIL_TO` | 必填 | 接收日报的邮箱（多个用英文逗号分隔） |
| `LLM_API_KEY` | 强烈推荐 | 智谱 `GLM-4-Flash`（免费）/ DeepSeek / Gemini API Key |
| `LLM_BASE_URL` | 可选 | 默认 `https://api.deepseek.com/v1`（智谱填 `https://open.bigmodel.cn/api/paas/v4`） |
| `LLM_MODEL` | 可选 | 默认 `deepseek-chat`（智谱填 `glm-4-flash`） |
| `BOCHA_API_KEY` / `TAVILY_API_KEY` | 可选 | 填任意一个可显著提升微信公众号与长尾官网发现率；不填自动走免费 Bing RSS |
| `KAGGLE_USERNAME` & `KAGGLE_KEY` | 可选 | 填入后自动同步 Kaggle 国际高奖金赛事 |

### 第 4 步：手动触发测试一次
进入 GitHub 仓库的 **Actions** → **Daily Competition Radar Digest** → 点击 **Run workflow**，即可立即收到第一封竞赛日报邮件。此后每天北京时间 **09:00** 会全自动运行。

---

## 进阶：精准订阅指定微信公众号
如果你想长期跟踪某几个特定公众号（如昇腾社区、Datawhale、极市平台、CCF）的每一篇文章，可搭配开源项目 `WeWe-RSS` 生成标准 Atom/RSS 链接，直接粘贴到 `config/sources.yaml` 的 `rss_feeds.feeds` 列表中即可自动纳入每日筛选。
