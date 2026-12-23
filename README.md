# 淘课 Studio

[English](./README.en.md)

淘课 Studio 面向企业培训和课程制作团队。把讲稿、PPT、配音或已有视频放进对话，边制作边审核，最后在多轨时间线里精修和导出。

## 能做什么

- **按现有材料继续制作。** 从口播稿、配音、字幕或分镜中的任一环节开工。制作完整微课时，可以逐步确认风格、文稿、配音、校时与分镜。
- **剪辑、加字幕和做 MG 动效。** 在画布或时间线上选元素，直接改字、移动、调整时间，或在剪辑对话中说明修改。播放时可跟随字幕。已保存的小节可从视频库拼接成整集。
- **套用视频模板。** 灵感中心可预览和套用内置模板，也可管理项目已有模板。既能打开样片工程直接改字，也能输入新主题，让 Studio 按每段内容匹配镜头版式。单个动效组件在剪辑器里预览和插入。
- **个人与团队协作。** 可以接入培训宝 OIDC。个人工作区按账号隔离，加入团队的成员可以查阅共同项目、按权限编辑、查看修改记录及恢复历史版本。

## 快速启动

从仓库根目录运行。Docker 路线会安装渲染所需的浏览器、FFmpeg 和运行依赖。

**Windows PowerShell**

```powershell
$studioEnv = '微课程生产工作流/短视频工作台/.env'
if (-not (Test-Path -LiteralPath $studioEnv)) {
    Copy-Item -LiteralPath "$studioEnv.example" -Destination $studioEnv
}
docker compose up -d --build --wait
docker compose ps
```

**macOS 或 Linux**

```sh
studio_env='微课程生产工作流/短视频工作台/.env'
test -f "$studio_env" || cp "${studio_env}.example" "$studio_env"
docker compose up -d --build --wait
docker compose ps
```

启动后打开本机工作台。模型能力可按需在工作台的 `.env` 中启用，基础编辑可先用本地模式体验。[打开淘课 Studio](http://127.0.0.1:8766/) · [配置示例](./微课程生产工作流/短视频工作台/.env.example)

已有本地 Python 和媒体工具时，也可以从仓库根目录运行以下命令。需要本地导出 MP4 时，请按工作台手册安装 Node.js、Playwright 和 FFmpeg。

```powershell
python "微课程生产工作流/短视频工作台/server.py" --open
```

## 部署与数据

- **模型配置**填写 `BAILIAN_API_KEY`、所用模型及相应配置。配音、转写、生图和视觉分析取决于启用的模型能力。
- **企业登录**在培训宝对应环境登记平台 OIDC 客户端，将 `STUDIO_AUTH_MODE` 设为 `pxb_oidc`，填写 `STUDIO_PUBLIC_ORIGIN` 和 `PXB_OIDC_*`。回调路径为 `/v1/auth/pxb/callback`。Docker 默认发布到服务器本机的 8766 端口，企业 HTTPS 入口可反向代理到这里。
- **工作区数据**在 Docker 中保存在 `studio-data` 数据卷，本机运行时保存在 `短视频工作台项目/`。GitHub 用于版本管理源码和文档。提交时请只选需要的文件，将 `.env`、访问密钥、企业素材和导出文件留在各自的存储位置。

部署参数、启动排查与工作台用法见详细手册。[工作台使用与部署](./微课程生产工作流/短视频工作台/README.md)

## 版本管理

从仓库根目录核对工作流文件，并运行工作台测试。

```sh
python "微课程生产工作流/scripts/workflow_version.py" verify --scope microcourse
python -m unittest discover -s "微课程生产工作流/短视频工作台" -p "test_*.py"
```

流程文件改动通过验证后，用新的版本号运行 `workflow_version.py publish --scope microcourse --version <版本号>`，将更新后的版本清单与代码一起提交。正式交付用 `v<版本号>` 标记对应的 Git 提交，部署包沿用同一版本号。[当前版本清单](./微课程生产工作流/workflow-current.json) · [微课程生产工作流](./微课程生产工作流/README.md)

