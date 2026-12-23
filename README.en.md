# Taoke Studio

[简体中文](./README.md)

Taoke Studio is a video workspace for enterprise training and course-production teams. Bring a script, slide deck, narration track, or existing video into chat, review the work as it takes shape, then refine it on an editable multitrack timeline.

## What you can do

- **Start with the materials you have.** Work from a script, narration, captions, or a storyboard. For a full micro-course, review the visual style, copy, voice, timing, and storyboard as the project progresses.
- **Edit video, captions, and motion graphics.** Select an element on the canvas or timeline to edit its text, position, or timing. You can also describe a change in the editing chat. Follow captions during playback and assemble saved sections from the video library.
- **Reuse video templates.** The Inspiration Gallery brings together built-in examples and templates saved to your project. Open an editable sample to make direct changes, or start with a new topic and let Studio choose the layout for each shot. Individual motion components are available in the editor.
- **Work individually or as a team.** PXB (培训宝) OIDC can provide company sign-in. Personal workspaces are account-scoped. Team members can review shared projects, edit according to their permissions, and inspect or restore earlier versions.

## Quick start

Run these commands from the repository root. The Docker build installs the browser, FFmpeg, and runtime dependencies used by the renderer.

**Windows PowerShell**

```powershell
$studioEnv = '微课程生产工作流/短视频工作台/.env'
if (-not (Test-Path -LiteralPath $studioEnv)) {
    Copy-Item -LiteralPath "$studioEnv.example" -Destination $studioEnv
}
docker compose up -d --build --wait
docker compose ps
```

**macOS or Linux**

```sh
studio_env='微课程生产工作流/短视频工作台/.env'
test -f "$studio_env" || cp "${studio_env}.example" "$studio_env"
docker compose up -d --build --wait
docker compose ps
```

Open the workbench after the service is healthy. You can try basic editing in local mode and enable model features in the workbench's `.env` as needed. [Open Taoke Studio](http://127.0.0.1:8766/) · [Example configuration](./微课程生产工作流/短视频工作台/.env.example)

If Python and the media tools are already installed locally, you can also launch from the repository root with the command below. Follow the workbench guide for the Node.js, Playwright, and FFmpeg setup used by local MP4 export.

```sh
python "微课程生产工作流/短视频工作台/server.py" --open
```

## Deployment and data

- **Model access.** Set `BAILIAN_API_KEY` and the configuration for the models you use. Voice synthesis, transcription, image generation, and visual analysis depend on the enabled providers.
- **Company sign-in.** Register a platform OIDC client in the appropriate PXB environment. Set `STUDIO_AUTH_MODE=pxb_oidc`, `STUDIO_PUBLIC_ORIGIN`, and the matching `PXB_OIDC_*` settings. The callback path is `/v1/auth/pxb/callback`. By default, Docker publishes port 8766 on the server's loopback interface so the company HTTPS entry point can proxy to it.
- **Workspace data.** Docker keeps it in the `studio-data` volume. A local run writes to `短视频工作台项目/`. Use GitHub for source code and documentation, and keep `.env` files, credentials, company media, and rendered outputs in their designated storage.

The workbench guide covers deployment settings, troubleshooting, and editor controls. [Workbench and deployment guide in Chinese](./微课程生产工作流/短视频工作台/README.md)

## Version management

Verify the workflow snapshot and run the workbench tests from the repository root.

```sh
python "微课程生产工作流/scripts/workflow_version.py" verify --scope microcourse
python -m unittest discover -s "微课程生产工作流/短视频工作台" -p "test_*.py"
```

After validating changes to tracked workflow files, publish a new version with `workflow_version.py publish --scope microcourse --version <version>` and commit the resulting manifest with the code. Tag the release commit as `v<version>` and use the same version number for its deployment package. [Current version manifest](./微课程生产工作流/workflow-current.json) · [Production workflow in Chinese](./微课程生产工作流/README.md)

