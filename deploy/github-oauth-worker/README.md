# Hachimitex 无设备码 GitHub 一键登录中转（Cloudflare Worker）

这是一个**完全免费、无状态、不存储任何用户数据**的极简中转 Worker（约 80 行代码），用于在桌面端实现 Cursor / Raycast / GitHub Desktop 同款的「点一下 → 浏览器点 Authorize → 自动回软件登录」，同时确保 `GITHUB_CLIENT_SECRET` 绝不打包进本地客户端。

## 3 分钟免费部署步骤

### 1. 创建 GitHub OAuth App
打开 <https://github.com/settings/applications/new> 填写：
- **Application name**: `Hachimitex`
- **Homepage URL**: `https://github.com/your-name/hachimitex`（任意合法网址）
- **Authorization callback URL**: `https://hachimitex-github-oauth.<你的子域名>.workers.dev/callback`
  *(可以先填个占位 URL，部署完 Worker 拿到真实域名后再回来改一次)*

创建后复制 **Client ID**，并点击 **Generate a new client secret** 复制 **Client Secret**。

### 2. 部署到 Cloudflare Workers（免费额度每天 10 万次请求）
```bash
cd deploy/github-oauth-worker
npx wrangler login
npx wrangler secret put GITHUB_CLIENT_ID
npx wrangler secret put GITHUB_CLIENT_SECRET
npx wrangler deploy
```

部署后会得到类似 `https://hachimitex-github-oauth.xxx.workers.dev` 的地址。确保第 1 步 GitHub OAuth App 的 **Authorization callback URL** 为：
```text
https://hachimitex-github-oauth.xxx.workers.dev/callback
```

### 3. 接入 Hachimitex
- **自用测试**：打开 Hachimitex → 右上角 GitHub 图标 → 填入 `Client ID` 和 `Worker 地址`（保存一次即可永久记住）。
- **分发给其他用户**：把 `DEFAULT_GITHUB_CLIENT_ID` 和 `DEFAULT_GITHUB_OAUTH_PROXY` 写入 `engine/github_sync.py` 后重新打包，所有终端用户即可**零配置一键浏览器登录**！
