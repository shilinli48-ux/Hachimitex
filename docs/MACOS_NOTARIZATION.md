# macOS Developer ID 签名与 Apple 公证指南

当 Hachimitex 准备面向更多数学系同学/老师公开分发、希望用户双击 `.dmg` **零 Gatekeeper 弹窗**（不再需要 `xattr -cr`）时，只需 3 步开启自动签名公证（无需修改任何代码）：

## 1. 准备 Apple Developer ID 证书
1. 加入 Apple Developer Program（\$99/年），在 Xcode 或 Apple Developer 后台生成 **Developer ID Application** 证书。
2. 在 macOS「钥匙串访问」中将该证书和私钥导出为 `.p12` 文件，并转为 Base64：
   ```bash
   base64 -i DeveloperID.p12 | pbcopy
   ```
3. 在 [appleid.apple.com](https://appleid.apple.com) 的「登录与安全性 → App 专用密码」中生成一个公证专用密码。

## 2. 在 GitHub 仓库配置 6 个 Secrets
打开仓库 **Settings → Secrets and variables → Actions → New repository secret**，添加：

| Secret 名称 | 说明 |
| :--- | :--- |
| `APPLE_CERTIFICATE_P12` | 上一步导出的 `.p12` Base64 字符串 |
| `APPLE_CERTIFICATE_PASSWORD` | 导出 `.p12` 时设置的密码 |
| `APPLE_SIGN_IDENTITY` | 证书名称，如 `Developer ID Application: Your Name (TEAMID)` |
| `APPLE_NOTARY_APPLE_ID` | Apple Developer 账号邮箱 |
| `APPLE_NOTARY_PASSWORD` | App 专用密码 |
| `APPLE_TEAM_ID` | 10 位 Apple Team ID |

## 3. 自动生效
下次推送 `v*` 标签时，`.github/workflows/release.yml` 会自动完成：
- 对 `Hachimitex`、`pdfrender`、`tectonic` 与 `.app` 包执行 Hardened Runtime 签名；
- 通过 `xcrun notarytool submit --wait` 提交 Apple 公证并 `stapler staple` 装订票据；
- 未配置 Secrets 时自动跳过此步，不影响现有开源构建流程。
