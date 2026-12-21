# 立陶宛（Vilnius 优先）英语 / 中文法律岗位监控

每 15 分钟自动检查一次立陶宛主要招聘网站。只要出现**新的**法律顾问及相关岗位，并且岗位要求英语或中文，就立刻发邮件通知。

## 监控范围

| 项目 | 内容 |
|---|---|
| 网站 | LinkedIn（公开搜索）、CVbankas.lt、CVonline.lt、CV.lt |
| 地区 | 立陶宛全境；邮件里 Vilnius 岗位排在前面并标 📍 |
| 岗位 | Legal Counsel / Lawyer / Attorney / Paralegal / Teisininkas / Juristas / Compliance / DPO / AML / KYC / Regulatory 等 |
| 语言 | 标题是英文，或职位描述要求英语（English / anglų kalba）或中文（Chinese / Mandarin / kinų kalba / 中文） |
| 频率 | 每 15 分钟（GitHub 定时任务高峰期可能会晚几分钟） |

邮件会标出每个岗位的地点、类别（法律 / 合规/AML）、语言要求、来源和链接。要求中文的岗位排在最前面。

- **第一次运行**会发一封「初始快照」，列出当前所有在招的匹配岗位。
- 之后只发新出现的岗位。没有新岗位就不发邮件。
- 已发过的岗位记录在 `seen_jobs.json`，由 GitHub Actions 自动提交。

## 设置（只需一次）

在仓库 **Settings → Secrets and variables → Actions → New repository secret** 添加：

| Secret 名称 | 值 |
|---|---|
| `SMTP_USER` | 用来**发信**的 Gmail 地址，例如 `xxx@gmail.com` |
| `SMTP_PASSWORD` | 这个 Gmail 的**应用专用密码**（16 位，不是登录密码） |
| `EMAIL_TO` | 收件人，例如 `pengzhen154@gmail.com`（多个收件人用逗号分隔） |

获取 Gmail 应用专用密码：
1. 先给这个 Google 账号开启两步验证。
2. 打开 <https://myaccount.google.com/apppasswords>，新建一个应用密码（名字随便填）。
3. 复制生成的 16 位密码，填到 `SMTP_PASSWORD`。

如果不用 Gmail，可以在 `.github/workflows/monitor.yml` 的 `env` 里另外设置 `SMTP_HOST` 和 `SMTP_PORT`（465 = SSL，587 = STARTTLS）。

设置好后，打开 **Actions → Legal jobs monitor → Run workflow** 手动跑一次，就会收到初始快照邮件。

## 本地测试

```bash
pip install -r requirements.txt
python monitor.py --dry-run   # 只打印结果，不发邮件，也不保存状态
```

## 调整

- 关键词：`monitor.py` 里的 `LEGAL_TITLE_RE`，以及各网站的 `*_KEYWORDS`
- 排除的岗位：`EXCLUDE_TITLE_RE`
- 检查频率：`.github/workflows/monitor.yml` 里的 `cron`
