# 上线到微信：Zeabur（香港 / 新加坡 / 东京）

这个项目需要 **Python 后端**（携程/百度数据、OSRM 路网、今晚房价和报告），不能像 `1-CS2` 那样直接用 GitHub Pages。

当前网络环境中 `render.com` 会连接超时，所以改用 **Zeabur**。项目已准备好 [Dockerfile](Dockerfile)，Zeabur 导入 GitHub 仓库后会自动按 Dockerfile 构建。

## 免费方案说明

根据 [Zeabur Free Plan 官方说明](https://zeabur.com/docs/zh-CN/pricing/free-plan)：

- 免费方案不需要信用卡；
- 服务空闲后会自动休眠，下一次访问唤醒，官方说明是**几秒级冷启动**；
- 香港、新加坡、东京等亚洲节点更适合微信用户访问。

免费配额和节点政策可能调整，以 Zeabur 控制台页面为准。

## 上线步骤

1. 打开 [Zeabur Dashboard](https://zeabur.com/projects)，用 **GitHub 登录**。
2. 点击 **Create Project / 创建项目**，区域选 **Hong Kong（香港）**，也可以选新加坡或东京等亚洲节点。
3. 在项目中点击 **Add Service / 添加服务** → **GitHub**。首次使用需要按页面提示给 Zeabur GitHub App 授权，选择仓库 `mdust-Y/Habitat`，分支选 `main`。
4. Zeabur 会识别仓库根目录的 `Dockerfile` 并开始构建；不需要手动填写安装命令或启动命令。
5. 等待构建完成，服务状态变成运行中。
6. 打开服务的 **Networking / 公网访问 / Domains** 页面，点击生成一个公网域名（通常形如 `https://xxx.zeabur.app`）。
7. 在手机或电脑浏览器打开这个域名，确认能加载首页和酒店名单，再把它复制到微信分享。

以后把新代码推到 GitHub `main`，Zeabur 可以自动重新构建部署。

## Dockerfile 已经配置了什么

- 基础镜像：`python:3.12-slim`
- 监听地址：`HOST=0.0.0.0`
- 默认端口：`PORT=8080`；如果 Zeabur 注入自己的 `PORT`，应用会优先使用平台端口
- `EXPOSE 8080`
- 非 root 用户运行
- 不依赖额外 Python 包，项目只使用标准库
- 健康检查地址：`/api/health`

## 微信分享

首页已经包含 `og:title`、`og:description`、`og:image`；封面图是 `web/share-cover.png`，封面和分享地址都会按实际访问域名生成。

- 微信有缓存：换封面后可以在链接后加 `?v=2` 再发一次。
- 微信内置浏览器可能限制 CSV / HTML 下载，需要导出时可以点右上角“在浏览器打开”，或直接用电脑浏览器打开同一个链接。
- 公开链接没有登录，任何拿到链接的人都可以使用；不要高频刷接口。

## 排查

1. 打开 Zeabur 服务日志，确认构建方式使用了 `Dockerfile`，且启动成功后能看到监听的 8080 端口。
2. 直接访问 `https://你的域名/api/health`，应返回含 `"ok":true` 的 JSON。
3. 打不开 `https://你的域名/` 时，先确认服务已运行、公网域名已生成，且没有开启仅内网访问。
4. 首次访问遇到几秒等待，通常是免费实例从休眠中唤醒；刷新后会恢复。
5. 如果 GitHub 授权列表里看不到仓库，检查 Zeabur GitHub App 是否只授权了部分仓库，并补充授权 `Habitat`。
6. 如果后续换平台，只要平台支持 Docker 或能读取 `HOST` / `PORT` 环境变量，现有代码都可以直接运行。
