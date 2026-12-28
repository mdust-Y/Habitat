# 上线到微信：让链接点开就能用

这个项目和 `1-CS2` 那类纯静态页面不同：酒店抓取、地址解析、OSRM 路网、今晚房价和行程报告都需要 **Python 后端**，所以 GitHub Pages 只能显示代码，不能直接运行。

推荐使用 **Render** 的免费 Python Web 服务。仓库已经包含 `render.yaml`，部署时不需要手动填写构建命令。

## 一键部署

1. 打开 [Deploy to Render](https://render.com/deploy?repo=https://github.com/mdust-Y/Habitat)。
2. 用 GitHub 登录并授权 Render 读取这个公开仓库。
3. 在 Blueprint 页面确认服务名为 `qidian-habitat`、实例类型为 **Free**、区域为 **Singapore**，然后点击 **Deploy** / **Apply**。
4. 等待状态变成 **Live**。Render 会分配一个 `https://...onrender.com` 地址，把它复制到微信即可打开。

`render.yaml` 已经配置：

- Python 运行时、`plan: free`、`region: singapore`；
- 启动命令 `python app.py`；
- `HOST=0.0.0.0`，端口自动使用 Render 注入的 `PORT`；
- 健康检查 `/api/health`；
- 推送到 `main` 后自动重新部署。

## 微信里的体验

- **链接访问**：微信里点开就是完整网页，可添加单位、切换六城、查酒店、调节点权重、看地图和房价。
- **分享卡片**：首页已加入 `og:title`、`og:description`、`og:image`；封面图为 `web/share-cover.png`，图片地址由服务端按当前访问域名动态生成。微信有缓存，换封面后可加 `?v=2` 再发一次。
- **首次打开慢**：Render 免费实例闲置约 15 分钟后会休眠，下一次打开要先唤醒，通常需要 30–60 秒；唤醒后会恢复正常速度。
- **导出限制**：微信内置浏览器可能限制 CSV/HTML 下载。需要导出时，点右上角“在浏览器打开”，或直接用电脑浏览器访问同一个链接。
- **公开访问**：链接是公开的，任何拿到链接的人都能使用；搜索和房价查询会消耗 Render 免费实例和公开数据源请求，请不要高频刷接口。
- **更新**：以后把新代码推到 GitHub `main`，Render 会自动重新部署。Render 免费磁盘是临时的，重启/重新部署后服务器缓存可能清空，但仓库里的酒店快照仍在。

## 如果部署失败

1. 打开 Render 服务的 **Logs**，确认启动命令是 `python app.py`。
2. 访问 `https://你的服务.onrender.com/api/health`，应返回包含 `"ok":true` 的 JSON。
3. 确认 Render 环境变量里有 `HOST=0.0.0.0`；不要手动把 `PORT` 写成固定端口。
4. 如果浏览器打开正常但微信里分享卡片没有封面，检查 `https://你的服务.onrender.com/share-cover.png` 是否能直接打开。
5. 如果服务名 `qidian-habitat` 已被占用，在 Blueprint 页面换一个服务名即可，功能不受影响。
