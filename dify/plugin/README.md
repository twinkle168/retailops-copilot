# Dify 插件源码

这个目录把已经跑通的 6 个 FastAPI 工具包装成 Dify Plugin SDK 形式，避免在 Dify 里重复写 SQL 或分析逻辑。插件只保存 API 地址，不保存数据库、模型密钥，也不直接写数据。

## 本地开发与打包（已在 Dify 1.17.0 实做）

本机没有独立 `dify` CLI 时，可以直接用官方 `plugin_daemon` 镜像内置 `/app/commandline`。最终流程：

```powershell
# 1. 将源码复制进 plugin_daemon 临时目录后打包
docker exec docker-plugin_daemon-1 /app/commandline plugin package /tmp/retailops-plugin -o /tmp/retailops-plugin.difypkg

# 2. 项目专钥签名；authorized category=community
docker exec docker-plugin_daemon-1 /app/commandline signature sign /tmp/retailops-plugin.difypkg -p /tmp/retailops_signing/retailops.private.pem -c community

# 3. 用对应公钥验签
docker exec docker-plugin_daemon-1 /app/commandline signature verify /tmp/retailops-plugin.signed.difypkg -p /tmp/retailops_signing/retailops.public.pem
```

最终包保存为 `dist/retailops-plugin-signed.difypkg`。本机 Dify 已实际安装并运行 `twinkle168/retailops 0.0.3`，Provider 凭证 `api_base=http://host.docker.internal:8001` 通过健康检查，六个工具均由 Dify ToolManager 真实调用成功。

## 验证状态

- 打包：Dify `plugin_daemon 0.6.10-local` 内置 CLI，`plugin packaged successfully`。
- 签名/验签：`plugin signed successfully` / `plugin verified successfully`，Dify 上传响应 `verified=true`、`authorized_category=community`。
- 安装：任务 `status=success/message=installed`；守护进程 `Installed tool: retailops`、`local runtime ready`。
- 运行：Dify ToolManager 实调 `query_sales_trend / compare_periods / run_rfm_segmentation / analyze_cancellations / generate_chart / compose_weekly_report` 全部成功。
- 安全：私钥在 Git 忽略的 `.secrets/retailops-private.pem`；公钥在 `dify/keys/retailops-public.pem`；本地验签配置见 `dify/docker-compose.plugin-thirdparty.override.yml`。这属于本地开发自签，不冒充 Marketplace 官方发布签名。
- 详细记录与截图：`reports/dify_plugin_openapi_report.md`。

