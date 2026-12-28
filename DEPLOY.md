# 上线到微信：Render

这个项目需要 **Python 后端**（携程/百度数据、OSRM 路网、今晚房价和报告），不能像 `1-CS2` 那样直接用 GitHub Pages。

Render 的控制台 `render.com` 在部分网络会连接超时。**部署阶段可以打开香港代理**完成登录、授权和部署；网站上线后运行在 Render 云端，关闭电脑上的代理不会影响服务。

> 代理只解决“本机打开管理页面”的问题。最终链接能否被微信用户访问，要以**关闭代理后的实际链接**为准。

## 部署步骤

1. 在电脑上打开可用的香港代理（只在部署和后续管理时需要）。
2. 打开 [Render Blueprint 一键部署](https://render.com/deploy?repo=https://github.com/mdust-Y/Habitat)。
3. 用 GitHub 登录 Render，并授权读取这个公开仓库。
4. 确认服务名 `qidian-habitat`、实例类型 **Free**、区域 **Singapore**，点击 **Deploy / Apply**。
5. 等状态变成 **Live**，复制 Render 分配的 `https://...onrender.com` 地址。
6. **关闭电脑代理**，用无痕窗口和手机流量分别打开这个地址，确认首页、酒店搜索和房价都能用，再发到微信。

以后把新代码推到 GitHub `main`，Render 可以自动重新部署。若要查看 Render 日志或修改配置，可能仍需临时开启代理。

## 仓库里的配置

`render.yaml` 已经配置：

- Runtime：Python
- `plan: free`
- `region: singapore`
- 启动命令：`python app.py`
- `HOST=0.0.0.0`，端口自动使用 Render 注入的 `PORT`
- 健康检查：`/api/health`
- 推送到 `main` 后自动部署

## 微信分享

首页已经包含 `og:title`、`og:description`、`og:image`；封面图是 `web/share-cover.png`，封面地址和分享地址都会按实际访问域名生成。

- 微信有缓存：换封面后可以在链接后加 `?v=2` 再发一次。
- Render 免费实例闲置约 15 分钟后会休眠，下一次打开需要等待约 30–60 秒唤醒；这不是代理造成的。
- 微信内置浏览器可能限制 CSV / HTML 下载，需要导出时请点右上角“在浏览器打开”，或直接用系统浏览器访问同一个链接。
- 公开链接没有登录，任何拿到链接的人都可以使用；不要高频刷接口。

## 排查

1. 打不开 `render.com`：开启香港代理后再试；它和成品 `*.onrender.com` 链接不是同一个域名。
2. 浏览器打开正常但微信里慢：先关闭代理，用手机流量测试实际链接；如果必须开代理才能打开，说明该线路不适合微信传播，需要换托管方式。
3. 打开 `https://你的域名/api/health`，应返回含 `"ok":true` 的 JSON。
4. Render 状态不是 Live：打开服务日志，确认服务使用了仓库的 `render.yaml`（Runtime 为 Python，Start Command 为 `python app.py`），且 Blueprint 没有被改成其他启动方式。
5. 页面能打开但酒店数据异常：检查服务和日志；拉取携程/百度/OSRM 失败时，应用会回退内置快照或直线估算，并在界面标注。
