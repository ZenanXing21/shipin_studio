"""Local short-video workbench. Start with python server.py."""
import argparse
import base64
from contextvars import copy_context
from copy import deepcopy
from functools import lru_cache
from io import BytesIO
import errno
import hashlib
from html import escape
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import socket
from sqlite3 import Error as StorageError
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import model as m
from studio_tools import StudioTools
import mg_styles
import character_skills
import session_memory
import providers
import dictation_correction
import production as flow
import chat_input
import chat_images
import conversation as chat
import visual_chat
import edits
import episodes
import motion_assets
import motion_templates
import jobs
from asset_uploads import AssetUploads, PART_BYTES
from media_jobs import AccountMediaJobs, MediaJobs, required_assets
import pxb_auth
from pxb_identity import LoginError, TenantActivationRequired, workspace
from workspaces import Workspaces, Forbidden, PERSONAL
import collaboration
import version_history as versions
import template_design
import pptx_templates
import ppt_design
import video_recreate
import mg_style_samples
import visual_assets

PAGES = {"/": "home.html", "/home.html": "home.html", "/editor": "index.html", "/index.html": "index.html"}
STATIC = {"home.js", "home.css", "studio.js", "studio.css", "scene.js", "code-art.js", "crop-match.js",
          "scene.css", "range.js", "video-import.js", "web-paths.js", "template-import.js", "template-builder.js", "template-builder.css",
          "motion-template-ui.js",
          "collaboration-ui.js", "collaboration.css", "asset-library.js", "components/generative-ui.js",
          "components/dictation.js", "components/voice-input.js", "components/icons.js",
          "components/taoke.png", "components/workspace.js", "workspace.css", "editor-theme.css",
          "vendor/taste/motion/motion.css", "vendor/taste/motion/motion.js",
          "vendor/taste/moments/moments.js", "vendor/taste/moments/lib.js",
          "vendor/taste/moments/letters-assemble/moment.css", "vendor/taste/moments/letters-assemble/moment.js"}
LOCK = threading.RLock()
ACTIVE_STEPS = {}
STEP_ERRORS = {}
ACTIVE_IMPORTS = set()
STEP_PROGRESS = {
    ("script", "draft"): ("生成口播稿", ("整理需求与引用资料", "正在撰写口播稿", "保存口播稿")),
    ("audio", "synthesize"): ("生成配音", ("读取已确认的口播稿", "语音服务正在合成配音", "保存试听音频")),
    ("timing", "draft"): ("准备字幕", ("读取已确认的配音", "生成或校验字幕时间", "保存校时结果")),
    ("storyboard", "draft"): ("生成文字分镜", ("整理已确认的时间轴", "正在编写文字分镜", "保存分镜草稿")),
    ("storyboard", "approve"): ("准备分镜素材", ("按分镜匹配项目资产库", "生成缺少的图片", "保存图层素材和入库结果")),
    ("roles", "prepare"): ("准备分镜素材", ("按分镜匹配项目资产库", "生成缺少的图片", "保存图层素材和入库结果")),
    ("roles", "approve"): ("生成 MG 工程", ("核对角色和模板", "正在组装镜头和图层", "保存可编辑工程")),
}
LOOPBACK = "127.0.0.1"
START_PORT = 8766


def workbench_build():
    digest = hashlib.sha256()
    sources = {path.name for path in m.HERE.glob("*.py") if not path.name.startswith("test_")}
    sources.update(STATIC, PAGES.values(), ("login.html", "mg-style-packs.json", "code-styles.json"))
    for name in sorted(sources):
        digest.update(name.encode("utf-8"))
        digest.update(hashlib.sha256((m.HERE / name).read_bytes()).digest())
    return digest.hexdigest()[:16]


HEALTH = {
    "service": "taoke-studio",
    "workspace": hashlib.sha256(os.fsencode(os.path.normcase(m.ROOT))).hexdigest(),
    "build": workbench_build(),
}
UI_PREFIX = f"/ui/{HEALTH['build']}/"


def configured_public_origin(name="STUDIO_PUBLIC_ORIGIN", default=""):
    origin = os.environ.get(name, default).strip()
    if not origin:
        return None
    try:
        url = urlsplit(origin)
        if (url.scheme == "https" and url.hostname and url.username is None
                and origin == "https://" + url.netloc and not re.search(r"[\s\\]", url.netloc)
                and (url.port is None or url.port > 0)):
            return origin
    except ValueError:
        pass
    raise OSError(f"{name} 必须是 HTTPS 来源，可带端口，不能带路径、查询参数或登录信息。")


def service_health(settings):
    return {**HEALTH, "auth_mode": "pxb_oidc" if settings else "local",
            "auth_origin": settings.origin if settings else None}


def configured_lan_host():
    origin = os.environ.get("STUDIO_LAN_ORIGIN", "").strip()
    if not origin:
        return None
    try:
        url = urlsplit(origin)
        address = ipaddress.IPv4Address(url.hostname or "")
        port = url.port
        authority = str(address) + (f":{port}" if port is not None else "")
        private_subnets = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        if (origin == "http://" + authority and (port is None or port > 0)
                and any(address in ipaddress.IPv4Network(subnet) for subnet in private_subnets)):
            return str(address) if port == 80 else authority
    except ValueError:
        pass
    raise OSError("STUDIO_LAN_ORIGIN 须为单个内网 IPv4 的 HTTP 来源，可带端口。")


class StudioServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    # Avoid refusing navigation and upload connections during a burst of
    # module or poster requests. This is the listen backlog, not a worker pool.
    request_queue_size = max(128, ThreadingHTTPServer.request_queue_size)

    def __init__(self, address, handler):
        self.uploads = AssetUploads()
        public_origin = configured_public_origin()
        self.https_hosts = set()
        if public_origin:
            public = urlsplit(public_origin)
            authority = public.netloc.lower()
            port = public.port
            name = authority.rsplit(":", 1)[0] if port is not None else authority
            self.https_hosts.update((authority, f"{name}:{port or 443}"))
            if port in (None, 443):
                self.https_hosts.add(name)
        self.https_origins = {f"https://{host}" for host in self.https_hosts}
        lan_host = configured_lan_host()
        published = os.environ.get("STUDIO_HOST_PORT", "").strip()
        if published and (not re.fullmatch(r"[0-9]{1,5}", published) or not 1 <= int(published) <= 65535):
            raise OSError("STUDIO_HOST_PORT 必须是 1 到 65535 的端口")
        super().__init__(address, handler)
        ports = {self.server_port, int(published)} if published else {self.server_port}
        self.http_hosts = {f"{host}:{port}" for host in (LOOPBACK, "localhost") for port in ports}
        if lan_host:
            self.http_hosts.add(lan_host)
        try:
            settings = pxb_auth.Settings.from_environment(public_origin)
            self.health = service_health(settings)
            team_origin = configured_public_origin("STUDIO_TEAM_ORIGIN", "https://vibe-course.91pxb.com") if not settings else None
            self.team_login = team_origin + "/" if team_origin else None
            self.auth = pxb_auth.Auth(settings, m.DATA) if settings else None
            self.collab = collaboration.Collaboration(Workspaces(self.auth.store) if self.auth else None, LOCK, ACTIVE_STEPS)
            self.jobs = AccountMediaJobs(m.DATA, LOCK) if self.auth else MediaJobs(m.DATA, LOCK)
        except Exception:
            self.server_close()
            raise

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self):
        super().server_close()
        self.uploads.close()

    def serve_forever(self, poll_interval=.5):
        stop = threading.Event()
        workers = self.jobs.start(stop)
        try:
            super().serve_forever(poll_interval)
        finally:
            stop.set()
            for worker in workers:
                worker.join(timeout=.5)


def library(index, folder=flow.DEFAULT, *, applied=None):
    result = {key: flow.builtin_template(folder, index, key) for key in flow.BUILTIN_TEMPLATES}
    for path in (m.data_dir() / "templates").glob("*.json"):
        item = flow.workspace_template(m.read_json(path), folder)
        if item.get("_original_id", item["id"]) not in flow.IMMUTABLE_TEMPLATES:
            result[item["id"]] = item
    return {key: item for key, item in result.items() if not item.get("archived") or key == applied}


def template_list(index, folder):
    return [flow.template_summary(item) for item in library(index, folder).values()]


def template_materials(item, index):
    """Resolve only the referenced media. Reading a cover or editing a template never imports files."""
    if not item or item["id"] in flow.IMMUTABLE_TEMPLATES:
        return {}
    missing = {key for key in required_assets(item["project"])
               if key not in index or index[key].get("library_hidden")}
    if not missing:
        return {}
    files = {key: m.find_asset(key) for key in missing}
    if any(not row or not row["path"].is_file() for row in files.values()):
        raise ValueError("模板引用的素材已丢失，请先修复模板")
    return files


def use_template_assets(folder, item, index):
    materials = template_materials(item, index)
    if not materials:
        return {}
    info = flow.folder_info(folder)
    owned = set(info["assets"]) | info.get("visual_assets", {}).keys()
    # Do not reinstate intentionally hidden files, or mirror the source directory tree.
    added = materials.keys() - owned
    if added:
        flow.add_assets(folder, sorted(added))
    scoped = flow.scoped_index(folder, materials)
    index.update(scoped)
    return {key: scoped[key] for key in added if key in scoped}


def open_editable_video(folder, source, subtitle="", *, force=False, report=None):
    key = (m.data_dir(), folder, source["id"], subtitle)
    with LOCK:
        if key in ACTIVE_IMPORTS:
            raise ValueError("这段视频正在复刻，请等待当前任务完成")
        if not force:
            for row in flow.overview():
                if row["id"] != folder:
                    continue
                for video in row["videos"]:
                    state = flow.read_state(video["id"]) or {}
                    current_recreation = (state.get("origin") == "snapshot" or
                                          state.get("recreation_version") == video_recreate.RECREATION_VERSION)
                    if current_recreation and state.get("reference_video") == source["id"] and state.get("reference_srt", "") == subtitle:
                        return {"id": state["id"], "mode": state["origin"], "notes": state.get("import_notes", [])}
        index = flow.scoped_index(folder, m.asset_index())
        attached = m.read_srt(index[m.require_asset(subtitle, index, "字幕")]["path"]) if subtitle else None
        ACTIVE_IMPORTS.add(key)
    try:
        project, assets, origin, notes = video_recreate.recreate(source, supplied_captions=attached, on_progress=report)
        with LOCK:
            flow.add_assets(folder, [source["id"], *assets])
            state, _ = flow.create_video(folder, project["name"], project["ratio"], project,
                                         production=False, origin=origin, conversation=True)
            editable = [shot for shot in project["scenes"] if not shot.get("recreation_pending")]
            if origin == "recreated" and editable:
                index = flow.scoped_index(folder, m.asset_index())
                sample = max(editable, key=lambda shot: sum(layer["type"] == "text" for layer in shot["layers"]))
                try:
                    template = flow.save_template(folder, Path(source["title"]).stem[:86] + " · 复刻版式",
                                                  {**project, "scenes": [sample]}, index)
                    state["template"] = template["id"]
                except (ValueError, OSError):
                    notes.append("视频工程已保存，复刻版式暂未存入模板库。")
            state.update(reference_video=source["id"], reference_srt=subtitle, import_notes=notes)
            if origin == "recreated":
                state["recreation_version"] = video_recreate.RECREATION_VERSION
            m.save_json(flow.meta_path(state["id"]), state)
            return {"id": state["id"], "mode": origin, "notes": notes}
    finally:
        with LOCK:
            ACTIVE_IMPORTS.discard(key)


def fingerprint(project):
    return hashlib.sha256(json.dumps(project, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def project_path(key):
    if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{1,64}", key):
        raise ValueError("项目 ID 无效")
    return m.data_dir() / "projects" / (key + ".json")


def active_project_path(video):
    path = project_path(video)
    if not path.is_file():
        if flow.deleted_timeline_path(video).is_file():
            raise ValueError("这条对话已删除，可在「最近删除」恢复")
        raise FileNotFoundError
    return path


def list_projects(folder=None):
    projects = []
    for path in sorted((m.data_dir() / "projects").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        state = flow.read_state(path.stem) or {}
        if folder is not None and state.get("folder", flow.DEFAULT) != folder:
            continue
        if "messages" in state and state.get("stage") != "edit":
            continue
        projects.append({"id": path.stem, "name": m.read_json(path)["name"]})
    return projects


def wan_project(value):
    project_path(value)
    return value


def production_step(data, folder, index=None, *, actor=None, authorize=None):
    video = flow.key(data["id"])
    key = m.data_dir(), video
    request_id = flow.key(data["request_id"]) if data.get("background") is True else ""
    with LOCK:
        state = flow.read_state(video)
        if not state or state["folder"] != folder or state["version"] != data["version"]:
            raise ValueError("操作对应的是旧版本，请刷新当前视频对话")
        if key in ACTIVE_STEPS:
            if request_id and ACTIVE_STEPS[key].get("step_request") == request_id:
                return {"accepted": request_id}
            raise ValueError("此视频有一步正在处理，请等待结果")
        original = m.read_json(active_project_path(video))
        history = versions.History()
        history.ensure(video, original, state)
        stage = state["stage"]
        action = data["action"]
        title, phases = STEP_PROGRESS.get((stage, action), ("更新制作阶段", ("核对提交内容", "保存阶段结果")))
        active = {"title": title, "step": 0, "total": len(phases), "detail": phases[0]}
        if request_id:
            STEP_ERRORS.pop((key, request_id), None)
            active["step_request"] = request_id
        ACTIVE_STEPS[key] = active

    def execute():
        try:
            return _complete_step(data, state, original, history, active, phases, index, actor, authorize)
        except Exception as exc:
            if not request_id:
                raise
            logging.warning("Production step %s failed (%s)", request_id, type(exc).__name__)
            detail = (str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError)
                      else "制作步骤未完成，请检查素材或服务器日志后重试。")
            with LOCK:
                STEP_ERRORS[key, request_id] = detail[:500]
                if len(STEP_ERRORS) > 256:
                    STEP_ERRORS.pop(next(iter(STEP_ERRORS)))
        finally:
            with LOCK:
                ACTIVE_STEPS.pop(key, None)

    if not request_id:
        return execute()
    # Keep the authenticated workspace context and recheck edit rights at commit.
    try:
        threading.Thread(target=copy_context().run, args=(execute,), daemon=True).start()
    except RuntimeError:
        with LOCK:
            ACTIVE_STEPS.pop(key, None)
        raise ValueError("暂时无法启动制作任务，请稍后重试") from None
    return {"accepted": request_id}


def _complete_step(data, state, original, history, active, phases, index, actor, authorize):
    video, folder, stage, action = state["id"], state["folder"], state["stage"], data["action"]

    def report(step, detail=None):
        with LOCK:
            active.update(step=step, detail=detail or phases[step])

    needs_assets = (
        (stage, action) == ("audio", "attach")
        or (stage, action) == ("audio", "synthesize") and data.get("reuse") is True
        and (state["drafts"].get("audio") or state.get("prior_approvals"))
        or stage in {"timing", "storyboard", "roles"} and action != "return"
        or stage in flow.COURSE_INTAKE and action != "return" or action == "choose-template"
        or (stage, action) == ("script", "draft") and (data.get("refs") or data.get("template") or state.get("guided_course"))
    )
    if index is None:
        index = flow.scoped_index(folder, m.asset_index()) if needs_assets else {}
    needs_template = data.get("template")
    if stage == "roles" and action == "approve":
        needs_template = state.get("template") if state.get("guided_course", {}).get("template_confirmed") else data.get("template", state.get("template"))
    needs_library = (action == "choose-template" or
                     bool(state.get("template")) and (stage in {"storyboard", "roles"} or
                     action == "approve" and stage in {"script", "timing"}))
    templates = library(index, folder, applied=state.get("template")) if (
        needs_library or needs_template and stage in {"template", "script", "roles"}) else {}
    project_index = index
    chosen = needs_template if isinstance(needs_template, str) else state.get("template")
    design = templates.get(chosen)
    if design:
        index = {**index, **template_materials(design, index)}
    if action == "choose-template" and stage == "template" and state.get("guided_course"):
        lines = versions.context_messages(state, existing_messages(state))
        artifacts = [(line, line["artifact"]) for line in reversed(lines) if line.get("artifact")]
        flow.use_course_result(state, index, *chat_input.course_result(artifacts, index))
    generated = {}
    updated, project = flow.transition(state, data, index, templates, project=original,
                                       progress=report, on_assets=generated.update)
    if active.get("step_request"):
        updated["events"][-1]["step_request"] = active["step_request"]
    report(len(phases) - 1)
    result = {"state": updated, "project": project}
    with LOCK:
        if authorize:
            authorize()
        current = flow.read_state(video)
        if current["version"] != state["version"]:
            raise ValueError("处理期间制作阶段已更新，请刷新当前视频对话")
        if "messages" in current:
            updated["messages"] = current["messages"]
            if current["messages"] and updated["events"][-1].get("selections"):
                updated["events"][-1]["after_message"] = current["messages"][-1]["id"]
        latest_project = m.read_json(project_path(video))
        # The sidebar can rename the conversation while the transition is running.
        if updated["stage"] == "edit" and state["stage"] != "edit":
            if latest_project != {**original, "name": latest_project["name"]}:
                raise ValueError("处理期间工程已更新，请刷新后再确认")
        if latest_project["name"] != original["name"]:
            project = result["project"] = {**project, "name": latest_project["name"]}
        selected = templates.get(updated.get("template", chosen))
        if selected:
            linked = use_template_assets(folder, selected, project_index)
            if linked:
                result["assets"] = [m.public_asset(item) for item in linked.values()]
        if generated:
            flow.add_visual_assets(folder, generated)
            result.setdefault("assets", []).extend(m.public_asset(index[asset]) for asset, info in generated.items()
                                                   if info["reusable"])
        if updated["stage"] == "edit" and state["stage"] != "edit":
            m.save_json(project_path(video), project)
        if state["stage"] == "audio" and data["action"] == "synthesize":
            asset_id = updated["drafts"]["audio"]["asset"]
            flow.add_assets(folder, [asset_id])
            if item := m.find_asset(asset_id):
                result["asset"] = m.public_asset(item)
        m.save_json(flow.meta_path(video), updated)
        history.record(video, m.read_json(project_path(video)), updated, actor)
        if "_portrait" in updated:
            result["state"] = session_memory.public_state(updated)
        result["change"] = versions.last_changes(video)
        if action == "approve" and stage in {"storyboard", "roles"}:
            try:
                session_memory.record_design(updated, project, templates)
            except OSError:
                logging.warning("Could not save project design memory for video %s", video)
    return result


def assistant_line(value, reply_to=""):
    return {**value, "role": "assistant", "id": m.uid(), "reply_to": reply_to}


def record_preview(state, job, actor=None):
    state["preview"] = job["id"]
    if "messages" in state and not any(line.get("artifact", {}).get("job") == job["id"]
                                       for line in state["messages"]):
        state["messages"].append({**assistant_line(chat.answer("视频已提交渲染。", {
            "kind": "video", "project": state["id"], "job": job["id"]})), **collaboration.who(actor)})
    m.save_json(flow.meta_path(state["id"]), state)


def chat_import_reply(plan, message, folder, index, media_jobs, report, *, actor=None, authorize=None):
    report("正在复刻镜头、原声和字幕")
    result = open_editable_video(folder, index[plan["asset"]], plan["subtitle"], report=report)
    artifact = {"kind": "editable-video", "project": result["id"], "mode": result["mode"],
                "copilot": plan["edit"]}
    if not plan["edit"]:
        return chat.answer("可编辑工程已就绪。", artifact)

    report("正在把修改要求带入时间线副驾驶")
    try:
        target = flow.read_chat(result["id"], "editor")
        if authorize:
            authorize(target["id"])
        response = chat_turn({"id": target["id"], "version": target["version"], "request_id": message["id"],
                              "text": message["text"], "refs": [ref for ref in message["refs"]
                                                               if index.get(ref, {}).get("kind") != "视频"],
                              "action": "edit-video", "chat_channel": "editor"}, folder, media_jobs,
                             actor=actor, authorize=authorize)
    except ValueError as exc:
        return chat.answer(f"可编辑工程已就绪。修改要求暂未处理。{exc}", artifact, error=True)
    last = next((line for line in reversed(response["state"].get("messages", []))
                 if line.get("reply_to") == message["id"]), {})
    return chat.answer("可编辑工程已就绪，修改要求已送到副驾驶。" + (" " + last["text"] if last.get("error") else ""),
                       artifact, error=bool(last.get("error")))


def existing_messages(state):
    if "messages" in state:
        return state["messages"]
    messages = []
    if state.get("brief"):
        messages.append({"role": "user", "id": m.uid(), "text": state["brief"], "refs": state.get("refs", [])})
    if audio := state["drafts"].get("audio"):
        messages.append(assistant_line(chat.answer("已有的配音。", {"kind": "speech", **audio})))
    if state.get("preview"):
        messages.append(assistant_line(chat.answer("已有的视频预览。", {
            "kind": "video", "job": state["preview"], "project": state["id"]})))
    return messages


def chat_turn(data, folder, media_jobs, *, actor=None, authorize=None):
    video = flow.key(data["id"])
    channel = flow.chat_channel(data.get("chat_channel", "main"))
    state_path = flow.chat_path(video, channel)
    request_id = flow.key(data["request_id"])
    text = data.get("text", "")
    if not isinstance(text, str) or len(text) > 18000:
        raise ValueError("一条消息最多 18000 字")
    refs = m.entries(data.get("refs", []), 12)
    if any(not isinstance(asset, str) for asset in refs):
        raise ValueError("引用编号无效")
    refs = [motion_templates.canonical_id(ref) for ref in refs]
    message = {"role": "user", "id": request_id, "text": text.strip(), "refs": list(dict.fromkeys(refs))}
    for key in ("action", "source", "approval", "clarification_reply"):
        if data.get(key):
            message[key] = flow.key(data[key])
    if message.get("action") == "confirm-requirements":
        message["requirements"] = chat_input.requirement_values(data.get("requirements"))
        message["text"] = chat_input.requirement_brief(message["requirements"])
    if message.get("action") in ("storyboard-template-pick", "ppt-source-pick"):
        message["template_choice"] = m.string(data.get("template_choice"), 80)
    if message.get("action") in ("select-template", "save-template") and data.get("ppt_options") is not None:
        message["ppt_options"] = m.ppt_options(data["ppt_options"])
    if message.get("action") == "save-captions":
        changes = m.entries(data.get("cue_edits", []), 1000)
        positions = set()
        for row in changes:
            if (not isinstance(row, dict) or type(row.get("index")) is not int
                    or not 0 <= row["index"] < 1000 or row["index"] in positions
                    or not isinstance(row.get("text"), str) or len(row["text"]) > 500
                    or not all(type(row.get(key)) in (int, float) for key in ("start", "end"))):
                raise ValueError("字幕修改内容无效")
            positions.add(row["index"])
        if not positions:
            raise ValueError("没有需要保存的字幕修改")
        message["cue_edits"] = [{name: row[name] for name in ("index", "start", "end", "text")} for row in changes]
    if data.get("voice"):
        voice = data["voice"]
        if not isinstance(voice, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", voice):
            raise ValueError("音色编号无效")
        message["voice"] = voice
    if (frame := data.get("frame")) is not None:
        if not isinstance(frame, dict):
            raise ValueError("画布位置无效")
        message["frame"] = {"time": m.number(frame.get("time"), 0, m.MAX_EPISODE_SECONDS)}
        track = frame.get("track", "")
        if track:
            if not isinstance(track, str) or not re.fullmatch(r"(?:layer|group):[A-Za-z0-9_-]{1,64}", track):
                raise ValueError("画布图层无效")
            message["frame"]["track"] = track
        if frame.get("matched_crop") is True and len(refs) == 1 and data.get("scope"):
            message["frame"]["matched_crop"] = True
    if (scope := data.get("scope")) is not None:
        if not isinstance(scope, dict):
            raise ValueError("时间线选区无效")
        start = m.number(scope.get("start"), 0, m.MAX_EPISODE_SECONDS)
        end = m.number(scope.get("end"), 0, m.MAX_EPISODE_SECONDS)
        if end <= start:
            raise ValueError("请提供有效的时间线选区")
        message["scope"] = {"start": start, "end": end}
        if scope.get("tracks") is not None:
            tracks = m.entries(scope["tracks"], edits.MAX_TRACKS)
            if any(not isinstance(track, str) or len(track) > 90 for track in tracks):
                raise ValueError("时间线轨道编号无效")
            message["scope"]["tracks"] = list(dict.fromkeys(tracks))
        if (clip := scope.get("clip")) is not None:
            if not isinstance(clip, dict) or clip.get("kind") not in ("shot", "audio", "caption", "captions"):
                raise ValueError("请选择有效的时间线片段")
            kind = clip["kind"]
            selected_clip = {"kind": kind}
            track = "main" if kind == "shot" else "captions"
            if kind in ("audio", "shot"):
                identity = clip.get("id")
                if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", identity):
                    raise ValueError("时间线片段编号无效")
                selected_clip["id"] = identity
                if kind == "audio":
                    track = "audio:" + identity
            message["scope"].update(clip=selected_clip, tracks=[track])
        if (area := scope.get("area")) is not None:
            if (not isinstance(area, dict) or clip or message["scope"].get("tracks") != ["main"]
                    or not isinstance(area.get("shot"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", area["shot"])):
                raise ValueError("请在当前镜头内重新框选")
            message["scope"]["area"] = {"shot": area["shot"], **m.canvas_box(area)}
    if not (message["text"] or refs):
        raise ValueError("请输入消息或添加资料")
    with LOCK:
        original = m.read_json(active_project_path(video))
        main = flow.read_state(video)
        current = main if channel == "main" else flow.read_chat(video, channel)
        if current is None and folder == flow.DEFAULT:
            current = {"id": video, "folder": folder, "stage": "edit", "version": 0, "events": [],
                       "drafts": {}, "approvals": {}, "refs": [], "brief": ""}
        if not current or current["folder"] != folder:
            raise ValueError("对话不属于当前项目")
        history = existing_messages(current)
        duplicate = next((line for line in history if line["id"] == request_id), None)
        if duplicate and duplicate.get("refs"):
            duplicate = {**duplicate, "refs": [motion_templates.canonical_id(ref) for ref in duplicate["refs"]]}
        comparable = {"id", "role", "text", "refs", "action", "source", "approval", "clarification_reply",
                      "voice", "scope", "frame", "requirements", "cue_edits", "ppt_options", "template_choice"}
        if duplicate and (duplicate.get("note") or any(duplicate.get(key) != message.get(key) for key in comparable)
                          or (actor and duplicate.get("author_id", actor["user_id"]) != actor["user_id"])):
            raise ValueError("这条消息的请求编号已在使用")
        if duplicate and any(line.get("reply_to") == request_id for line in history):
            return {"state": session_memory.public_state(current), "project": original,
                    "change": versions.last_changes(video), "assets": []}
        if current["version"] != data["version"]:
            raise ValueError("对话已更新，请刷新后再发送")
        if (m.data_dir(), video) in ACTIVE_STEPS:
            raise ValueError("这个对话还有一条消息正在处理")
        active = {"channel": "chat", "chat_channel": channel, "request_id": request_id, "title": "Studio 正在处理",
                  "step": 0, "total": 3, "detail": "正在判断这条消息的用途"}
        index = flow.scoped_index(folder, m.asset_index())
        applied = current.get("template")
        needs_templates = (channel == "main" or applied or message.get("action") in chat_input.OPTIONS
                           or message.get("action") in visual_chat.CONTROLS or any(ref not in index for ref in refs))
        templates = library(index, folder, applied=applied) if needs_templates else {}
        if any(ref not in index and ref not in templates for ref in refs):
            raise ValueError("引用素材不属于当前项目")
        project_index = index.copy()
        for ref in [*refs, applied, message.get("template_choice")]:
            if isinstance(ref, str) and ref in templates:
                index.update(template_materials(templates[ref], index))
        history = [line for line in history if line["id"] != request_id]
        revisions = versions.History()
        before_version = revisions.ensure(video, original, main or (current if channel == "main" else {}))
        message.update(**collaboration.who(actor), before_version=before_version)
        context = versions.context_messages(current, history)
        session_memory.checkpoint(current, context)
        current["messages"] = [*history, message]
        m.save_json(state_path, current)
        ACTIVE_STEPS[m.data_dir(), video] = active

    def report(detail, step=None, total=None):
        with LOCK:
            if total is not None and total != active["total"]:
                active.update(total=total,step=0)
            step = active["total"] - 1 if step == -1 else 1 if step is None else step
            active.update(step=max(active["step"],step), detail=detail)

    try:
        project = deepcopy(original)
        added, visuals, interim, resolved_choice = {}, {}, [], {}
        tools = StudioTools(report, project_index, current)
        memory_action = session_memory.memory_command(message["text"]) if not message.get("action") else None
        # Only the main project owns casting and rendering decisions. Both chats share the same pending card.
        owner = deepcopy(main) if channel == "editor" and main else current
        try:
            reply = {} if memory_action else chat.run(current, project, message, context, index, templates, report=report, tools=tools,
                        on_asset=lambda item: added.update({item["id"]: item}),
                        on_visual=visuals.update, on_result=interim.append, on_choice=resolved_choice.update,
                        base=fingerprint(original), review_state=owner)
            if not reply.get("error") and owner is current and current.get("stage") in ("storyboard", "roles"):
                visual_chat.check_stage(current)
            if plan := reply.get("_video_import"):
                reply = chat_import_reply(plan, message, folder, index, media_jobs, report, actor=actor, authorize=authorize)
        except (ValueError, OSError, KeyError, TypeError, ImportError, subprocess.SubprocessError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else "处理消息时遇到错误，请检查素材格式或运行依赖。"
            reply = chat.answer(detail, error=True)
        report("正在保存对话结果", -1)
        with LOCK:
            if authorize:
                authorize(video)
            saved = flow.read_chat(video, channel)
            if saved["version"] != current["version"]:
                raise ValueError("处理期间对话发生了更新")
            if owner is not current and owner != main and flow.read_state(video)["version"] != main["version"]:
                raise ValueError("处理期间制作阶段已更新，请重新选择。")
            current["messages"] = saved["messages"]
            if saved.get("preview") and not (current.get("guided_course") and current["stage"] != "edit"):
                current["preview"] = saved["preview"]
            if memory_action:
                try:
                    reply = chat.answer(session_memory.apply_command(current,message,memory_action))
                except (ValueError, OSError) as exc:
                    reply = chat.answer(str(exc) if isinstance(exc, ValueError) else "记忆暂时无法保存。", error=True)
                reply["memory_entry"] = True
            if added:
                flow.add_assets(folder, list(added))
            if visuals:
                flow.add_visual_assets(folder, visuals)
            latest_project = m.read_json(project_path(video))
            same_timeline = latest_project == {**original, "name": latest_project["name"]}
            renamed = same_timeline and latest_project != original
            artifact = reply.get("artifact")
            if artifact and artifact["kind"] == "template-saved":
                values = reply.pop("_template")
                try:
                    artifact.update(flow.save_template(folder, values["name"], values["project"], index,
                                                       animated=values.get("animated", False)))
                except (ValueError, OSError) as exc:
                    reply = chat.answer(str(exc) if isinstance(exc, ValueError) else "无法写入模板库", error=True)
                    artifact = None
            if artifact and artifact["kind"] == "video-edit":
                artifact["base"] = fingerprint(latest_project if renamed else original)
                if renamed:
                    artifact["project"]["name"] = latest_project["name"]
                if m.is_team_workspace():
                    base_version = revisions.ensure(video, latest_project, saved) if renamed else before_version
                    artifact.update(base_video=video, base_version=base_version)
            if renamed and artifact and artifact["kind"] == "visual-targets":
                artifact["base"] = fingerprint(latest_project)
            if artifact and artifact["kind"] == "template-selected":
                selection = reply.pop("_template_selection")
                project = latest_project
                if not same_timeline:
                    reply = chat.answer("工程已更新，请在当前版本重新选择模板。", error=True)
                else:
                    design = {**project, "ratio": selection["ratio"]}
                    if selection["id"] in mg_styles.STYLES:
                        design["mg_style"] = selection["id"]
                    else:
                        design.pop("mg_style", None)
                    project = m.normalize_project(design, index)
                    m.save_json(project_path(video), project)
                    if current.get("guided_course"):
                        flow.choose_course_template(current, selection["id"], templates, selection["ratio"])
                    else:
                        current.pop("ppt_binding", None)
                        current["template"] = selection["id"]
            if not reply.get("error") and current.get("template") in templates:
                attached = use_template_assets(folder, templates[current["template"]], project_index)
                added.update(attached)
                index.update(attached)
            if artifact and artifact["kind"] == "applied-edit":
                candidate = reply.pop("_candidate")
                project = latest_project
                base = original if renamed else project
                version_matches = (not candidate.get("base_video") or
                    (candidate["base_video"] == video and candidate["base_version"] == (
                        before_version if renamed else revisions.ensure(video, project, saved))))
                if fingerprint(base) == candidate["base"] and version_matches:
                    refreshed = flow.scoped_index(folder, m.asset_index())
                    revised = m.normalize_project(candidate["project"], refreshed)
                    if renamed:
                        revised["name"] = project["name"]
                    if revised != project:
                        current["last_edit"] = {"base": fingerprint(revised), "project": project,
                                                "direction": reply.pop("_edit_direction", "undo-edit")}
                        m.save_json(project_path(video), revised)
                        current.pop("preview", None)
                        project = revised
                elif project != candidate["project"] or not version_matches:
                    reply = chat.answer("时间线已经更新，请基于当前版本重新生成修改提案。", error=True)
            if artifact and artifact["kind"] == "video":
                if not same_timeline:
                    project = latest_project
                    current["drafts"], current["stage"] = saved["drafts"], saved["stage"]
                    reply = chat.answer("处理期间时间线已更新。请用当前工程重新渲染。", error=True)
                else:
                    if renamed:
                        project["name"] = latest_project["name"]
                    if project != latest_project:
                        m.save_json(project_path(video), project)
                    try:
                        job = media_jobs.export(project, index, release_version(), scope=video)
                        artifact["job"] = job["id"]
                        current["preview"] = job["id"]
                    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
                        reason = str(exc) if isinstance(exc, ValueError) else "无法启动视频渲染"
                        reply = chat.answer(reason, artifact, error=True)
            else:
                project = m.read_json(project_path(video))
            if reply.get("error") and owner is current:
                for field in ("visual_review", "_portrait", "visual_requirements"):
                    if field in saved:
                        current[field] = saved[field]
                    else:
                        current.pop(field, None)
                if artifact and artifact["kind"] == "applied-edit":
                    current["drafts"] = saved["drafts"]
            if owner is not current and owner != main and not reply.get("error"):
                owner["version"] += 1
                if artifact and artifact["kind"] == "applied-edit":
                    owner.pop("preview", None)
                m.save_json(flow.meta_path(video), owner)
                current.pop("visual_review", None)
                if owner.get("visual_review"):
                    current["visual_review"] = owner["visual_review"]
            if not memory_action and not reply.get("error"):
                session_memory.observe(current, message)
            authored = next(line for line in current["messages"] if line["id"] == request_id)
            if resolved_choice and (not reply.get("error") or any(not item.get("error") for item in interim)):
                authored["resolved_choice"] = resolved_choice
            tools.attach(reply)
            response_lines = [{**assistant_line(item, request_id), **collaboration.who(actor)} for item in [*interim, reply]]
            current["messages"].extend(response_lines)
            session_memory.checkpoint(current, versions.context_messages(current, current["messages"]))
            current["version"] += 1
            actual_project = m.read_json(project_path(video))
            version_state = current if channel == "main" else flow.read_state(video) or {}
            after_version = revisions.record(video, actual_project, version_state, actor, message=request_id)
            for line in [authored, *response_lines]:
                line.update(before_version=before_version, after_version=after_version)
            m.save_json(state_path, current)
            change = versions.last_changes(video)
        return {"state": session_memory.public_state(current), "project": project,
                "change": change, "assets": [
            *[m.public_asset(item) for item in added.values()],
            *[m.public_asset(index[asset]) for asset, info in visuals.items() if info["reusable"]],
        ]}
    finally:
        with LOCK:
            ACTIVE_STEPS.pop((m.data_dir(), video), None)


def release_version():
    sys.path.insert(0, str(m.WORKFLOW / "scripts"))
    import workflow_version
    ok, message = workflow_version.verify("microcourse")
    if not ok:
        raise ValueError(message)
    return workflow_version.read_manifest()["scopes"]["microcourse"]["version"]


@lru_cache(maxsize=128)
def image_thumbnail(path, modified):
    """Cache only small previews, after checking access to the original."""
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as image:
            if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("图片像素过大，无法预览")
            image.thumbnail((112, 112))
            preview = BytesIO()
            ImageOps.exif_transpose(image).convert("RGBA").save(preview, format="PNG")
            return preview.getvalue()
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("无法生成缩略图") from error


class StudioHandler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        path = self.path.partition("?")[0]
        if path in (pxb_auth.CALLBACK, "/auth/pxb/callback", pxb_auth.LOGIN):
            self.log_message('"%s %s" %s %s', self.command, path, code, size)
        else:
            super().log_request(code, size)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        requested = urlsplit(self.path)
        embedded = requested.path == "/" and parse_qs(requested.query).get("embed") == ["editor"]
        ancestor = "'self'" if embedded else "'none'"
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' blob:; media-src 'self' blob:; frame-ancestors " + ancestor + "; object-src 'none'")
        super().end_headers()

    def json(self, value, status=200, *, cookies=()):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for cookie in cookies:
            self.send_header("Set-Cookie", cookie)
        try:
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            # A cancelled dictation request can disconnect while its model is running.
            self.close_connection = True

    def send_file(self, path, mime=None, download=False):
        size = path.stat().st_size
        start, stop = 0, size - 1
        self_status = 200
        request_range = self.headers.get("Range")
        if request_range:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", request_range)
            if match and (match[1] or match[2]):
                if match[1]:
                    start = int(match[1])
                    stop = min(stop, int(match[2])) if match[2] else stop
                else:
                    start = max(0, size - int(match[2]))
                self_status = 206
            if not match or self_status != 206 or start > stop:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(self_status)
        self.send_header("Content-Type", mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(max(0, stop - start + 1)))
        if self_status == 206:
            self.send_header("Content-Range", f"bytes {start}-{stop}/{size}")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(start)
            while start <= stop:
                chunk = handle.read(min(65536, stop - start + 1))
                if not chunk:
                    break
                self.wfile.write(chunk)
                start += len(chunk)

    def valid_host(self, host):
        return host in self.server.http_hosts or host in self.server.https_hosts

    def redirect(self, location, *, cookies=()):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for cookie in cookies:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def html(self, content, status=200):
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def login_page(self, next_path="/", message="", status=200, *, activation_required=False):
        settings = self.server.auth.settings
        labels = {"platform": "使用培训宝登录", "learner": "培训宝学员登录", "admin": "企业管理员登录"}
        if activation_required:
            admin_entry = "admin" if "admin" in settings.clients else "platform"
            entries = {admin_entry: "通过管理端开通企业"}
        else:
            entries = {entrance: labels[entrance] for entrance in settings.clients}
        entrances = []
        for entrance, label in entries.items():
            query = urlencode({"entry": entrance, "next": pxb_auth.safe_next(next_path)})
            url = escape(f"{settings.origin}{pxb_auth.LOGIN}?{query}", quote=True)
            entrances.append(f'<a class="login-button" href="{url}">{label}</a>')
        template = (m.HERE / "login.html").read_text(encoding="utf-8")
        notice = f'<p class="login-error" role="alert">{escape(message)}</p>' if message else ""
        self.html(template.replace("{{notice}}", notice).replace("{{entrances}}", "\n".join(entrances)), status)

    def oidc_request(self, path, query):
        auth = self.server.auth
        next_path = pxb_auth.safe_next(query.get("next", ["/"])[0])
        try:
            if path == "/login":
                if auth.session(self.headers):
                    self.redirect(auth.settings.origin + next_path)
                elif query.get("manual") == ["1"]:
                    self.login_page(next_path)
                else:
                    self.redirect(auth.settings.origin + pxb_auth.LOGIN + "?" + urlencode({"next": next_path}))
            elif path == pxb_auth.LOGIN:
                location, cookie = auth.begin(self.headers, next_path, query.get("entry", [""])[0])
                self.redirect(location, cookies=(cookie,))
            else:
                location, cookies = auth.finish(self.headers, query, path)
                self.redirect(location, cookies=cookies)
        except TenantActivationRequired as error:
            self.login_page(next_path, str(error), 403, activation_required=True)
        except LoginError as error:
            self.login_page(next_path, str(error), 400)

    def account_profile(self):
        if not self.account:
            return None
        return {"id": self.account["user_id"], "name": self.account["name"],
                "tenant": self.account["tenant_name"], "role": self.account["role"]}

    @property
    def media(self):
        return self.server.jobs.for_account(m.data_dir()) if self.server.auth else self.server.jobs

    def serve_in_workspace(self, url, handler):
        self.space = None
        team = parse_qs(url.query).get("space", [""])[0]
        try:
            if team:
                if not self.account:
                    raise Forbidden("团队工作区需要培训宝账号")
                self.space = self.server.collab.teams.access(team, self.account)
                root = self.server.collab.teams.path(self.account, team)
            elif self.account:
                root = workspace(self.server.auth.store.root, self.account["tenant_id"], self.account["user_id"])
            else:
                return self.recover_and_handle(url, handler)
            with m.use_account_data(root):
                return self.recover_and_handle(url, handler)
        except Forbidden as exc:
            self.json({"error": str(exc)}, 403)
        except (StorageError, OSError):
            self.json({"error": "工作区暂时无法读取，请检查服务器存储后重试"}, 503)

    def recover_and_handle(self, url, handler):
        if (m.data_dir() / "history-pending").is_dir():
            with LOCK:
                versions.recover()
        return handler(url)

    def claim_editor(self, video=None):
        if self.space:
            membership = self.server.collab.teams.access(self.space["id"], self.account)
            if not membership["can_edit"]:
                raise Forbidden("你可以查看和留言，请由团队编辑者修改")
            if video:
                return self.server.collab.claim(self.account, membership, video)
        return None

    def do_GET(self):
        host = self.headers.get("Host", "").lower()
        if not self.valid_host(host):
            self.json({"error": "请通过配置的工作台地址打开"}, 403)
            return
        url = urlsplit(self.path)
        path = url.path
        if path == "/api/health":
            self.json(self.server.health)
            return
        auth = self.server.auth
        self.account = None
        if not auth:
            return self.serve_in_workspace(url, self.get_workspace)
        if path in ("/login", pxb_auth.LOGIN, pxb_auth.CALLBACK, "/auth/pxb/callback"):
            return self.oidc_request(path, parse_qs(url.query, keep_blank_values=True))
        self.account = auth.session(self.headers)
        if self.account and self.headers.get("X-Studio-CSRF") and not auth.matches_page(self.headers, self.account):
            self.account = None
        if not self.account:
            if path in PAGES:
                page = "/editor" if PAGES[path] == "index.html" else "/"
                next_path = pxb_auth.safe_next(page + ("?" + url.query if url.query else ""))
                if host in self.server.https_hosts:
                    return self.oidc_request(pxb_auth.LOGIN, {"next": [next_path]})
                self.redirect(auth.settings.origin + pxb_auth.LOGIN + "?" + urlencode({"next": next_path}))
            else:
                self.json({"error": "请先使用培训宝登录"}, 401)
            return
        self.serve_in_workspace(url, self.get_workspace)

    def get_workspace(self, url):
        path = url.path
        query = parse_qs(url.query)
        try:
            if path.startswith(UI_PREFIX):
                asset = path.removeprefix(UI_PREFIX)
                if asset not in STATIC and asset != "font.ttf":
                    raise FileNotFoundError
                path = "/" + asset
            if path in collaboration.READ:
                with LOCK:
                    self.json(self.server.collab.read(path, parse_qs(url.query, keep_blank_values=True),
                                                     self.account, self.space))
            elif path.startswith("/review-asset/"):
                review = self.server.collab.reviews(self.account, query.get("team", [""])[0])
                file, mime = review.media(path.rsplit("/", 1)[-1])
                self.send_file(file, mime or "application/octet-stream", download=not mime or mime == "image/svg+xml")
            elif path == "/api/workspace":
                with LOCK:
                    folders = flow.overview(include_deleted=True)
                    changes = versions.last_changes()
                    for folder in folders:
                        for video in folder["videos"]:
                            video["change"] = changes.get(video["id"])
                    capabilities = dict(providers.capabilities())
                    capabilities["dictation_correction"] = any(capabilities.get(key) for key in providers.TEXT_ORDER)
                    self.json({"folders": folders, "providers": capabilities, "voices": providers.voice_options(),
                               "upload_limit": m.MAX_ASSET, "video_recreation_limit": m.MAX_SECONDS,
                               "course_section_limit": m.MAX_SECONDS,
                               "account": self.account_profile(), "space": self.space or PERSONAL,
                               "team_login": self.server.team_login})
            elif path == "/api/auth/members" and self.account:
                if self.account["role"] != "admin":
                    self.json({"error": "只有企业管理员可以查看成员"}, 403)
                else:
                    self.json({"members": self.server.auth.store.members(self.account["tenant_id"])})
            elif path == "/api/video-library":
                with LOCK:
                    self.json({"videos": episodes.catalog(self.media), "max_sections": m.MAX_EPISODE_CHAPTERS})
            elif path.startswith("/style-preview/"):
                match = re.fullmatch(r"/style-preview/([a-z0-9-]+)\.(mp4|jpg)", path)
                if not match or match[1] not in mg_styles.STYLES:
                    raise FileNotFoundError
                self.send_file(mg_styles.PREVIEW_DIR / (match[1]+"."+match[2]))
            elif path == "/api/template-cover":
                with LOCK:
                    folder = query.get("folder", [flow.DEFAULT])[0]
                    item = flow.read_template(folder, query["id"][0], {})
                    if not item:
                        raise FileNotFoundError
                    project = item["project"]
                    first = project["scenes"][0]
                    if opts := project.get("ppt_style"):
                        page = opts["opening"] or opts["body"]
                        first = next((s for s in project["scenes"] if s.get("ppt_page", {}).get("number") == page),
                                     next((s for s in project["scenes"] if s.get("ppt_page", {}).get("role")
                                           not in ("cover", "ending")), first))
                        if opts["mode"] != "source" and first.get("ppt_page"):
                            index = flow.scoped_index(folder, m.asset_index())
                            index.update(template_materials(item, index))
                            first = ppt_design.example(first, opts["mode"], "opening" if opts["opening"] else "body",
                                                       project["ratio"], index)
                    cover = {"ratio": project["ratio"], "scenes": [first], "captions": []}
                    if background := project.get("background"):
                        cover["background"] = background
                    self.json(cover)
            elif path == "/api/folder":
                with LOCK:
                    folder = query.get("id", [flow.DEFAULT])[0]
                    info = flow.folder_info(folder)
                    info.pop("visual_assets", None)
                    index = flow.scoped_index(folder, m.asset_index())
                    paths = set(info.get("asset_folders", ()))
                    paths.update(path for item in index.values() for path in item.get("directories", ()) if path)
                    info["directory_labels"] = {
                        part: label or "文件夹 " + hashlib.sha256(part.encode()).hexdigest()[:5]
                        for path in paths for part in path.split("/") if (label := m.display_label(part)) != part}
                    self.json({"folder": info,
                               "assets": [m.public_asset(item) for item in index.values()
                                          if m.in_library(item) or item.get("reusable") is not False],
                               "templates": template_list(index, folder)})
            elif path == "/api/role-skills":
                with LOCK:
                    folder = query.get("folder", [flow.DEFAULT])[0]
                    profiles = character_skills.index_profiles(flow.scoped_index(folder, m.asset_index()))
                    self.json({"profiles": list(profiles.values()), "markdown": character_skills.skill_index(profiles)})
            elif path.startswith("/api/asset-import/"):
                self.json(self.media.archive_status(path.removeprefix("/api/asset-import/")))
            elif path in {"/api/production", "/api/production-progress"}:
                with LOCK:
                    video = query["id"][0]
                    channel = flow.chat_channel(query.get("chat_channel", ["main"])[0])
                    file = active_project_path(video)
                    progress = ACTIVE_STEPS.get((m.data_dir(), video))
                    if progress and (progress.get("chat_channel", "main") != channel):
                        progress = None
                    if path == "/api/production-progress":
                        request_id = query.get("step_request", [""])[0]
                        result = {"progress": progress}
                        if request_id and channel == "main":
                            error = STEP_ERRORS.get(((m.data_dir(), video), flow.key(request_id)))
                            if error:
                                result["step_error"] = error
                        self.json(result)
                    else:
                        state = flow.read_chat(video, channel)
                        project = m.read_json(file)
                        self.json({"state": session_memory.public_state(state), "project": project, "folder": flow.folder_of(video),
                                   "fingerprint": fingerprint(project), "progress": progress,
                                   "change": versions.last_changes(video),
                                   "editor": self.server.collab.editor(self.account, self.space, video)})
            elif path == "/api/wan-video":
                self.json(self.media.wan(wan_project(query["project"][0]), query["folder"][0]))
            elif path == "/api/state":
                with LOCK:
                    index = m.asset_index()
                    requested = query.get("project", [None])[0]
                    requested_folder = query.get("folder", [None])[0] if not requested else None
                    if requested_folder:
                        flow.folder_info(requested_folder)
                    projects = list_projects(requested_folder)
                    if requested_folder and not projects:
                        self.claim_editor()
                        fresh, _ = flow.create_video(requested_folder, "自由剪辑", "16:9", production=False)
                        selected = fresh["id"]
                    else:
                        selected = requested or (projects[0]["id"] if projects else "demo")
                    file = project_path(selected)
                    if not file.exists():
                        self.claim_editor()
                        if selected != "demo":
                            active_project_path(selected)
                        if flow.deleted_timeline_path(selected).is_file():
                            if requested:
                                active_project_path(selected)
                            state, _ = flow.create_video(flow.DEFAULT, "自由剪辑", "16:9",
                                                         m.default_project(index), production=False)
                            selected = state["id"]
                            file = project_path(selected)
                        else:
                            m.save_json(file, m.default_project(index))
                    folder = flow.folder_of(selected)
                    index = flow.scoped_index(folder, index)
                    project = m.read_json(file)
                    self.json({"id": selected, "project": project, "projects": list_projects(folder),
                               "folder": folder, "upload_limit": m.MAX_ASSET,
                               "fingerprint": fingerprint(project),
                               "character_controls": {"actions": character_skills.ACTIONS, "faces": character_skills.FACES},
                               "assets": [m.public_asset(item) for item in index.values()],
                               "templates": template_list(index, folder),
                               "providers": providers.capabilities(), "account": self.account_profile(),
                               "space": self.space or PERSONAL,
                               "editor": self.server.collab.editor(self.account, self.space, selected)})
            elif path.startswith("/api/export/"):
                self.json(self.media.export_status(path.rsplit("/", 1)[-1]))
            elif path == "/font.ttf":
                self.send_file(m.FONT, "font/ttf")
            elif path.startswith("/media/"):
                key = path.rsplit("/", 1)[-1]
                if self.space and key not in m.team_library() and not any(
                        key in row["assets"] or key in row.get("visual_assets", {}) for row in flow.list_folders().values()):
                    raise FileNotFoundError
                item = m.find_asset(key)
                if item and item["kind"] == "字幕":
                    self.send_file(item["path"], "text/plain; charset=utf-8", download=True)
                    return
                if not item or item["kind"] not in ("图片", "音频", "视频"):
                    raise FileNotFoundError
                if query.get("thumbnail") == ["1"] and item["kind"] == "图片" and item["path"].suffix.lower() != ".svg":
                    preview = image_thumbnail(item["path"], item["path"].stat().st_mtime_ns)
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(preview)))
                    self.end_headers()
                    self.wfile.write(preview)
                    return
                self.send_file(item["path"], (m.IMAGE | m.AUDIO | m.VIDEO)[item["path"].suffix.lower()])
            elif match := re.fullmatch(r"/preview/([a-f0-9]{16})\.(mp4|jpg)", path):
                if self.media.export_status(match[1])["status"] != "done":
                    raise FileNotFoundError
                name, mime = ("video.mp4", "video/mp4") if match[2] == "mp4" else ("frame-0.jpg", "image/jpeg")
                self.send_file(m.data_dir() / "exports" / match[1] / name, mime)
            elif match := re.fullmatch(r"/export/([a-f0-9]{16})/(video\.mp4|report\.json|render\.log|subtitles\.srt)", path):
                if match[2] != "render.log" and self.media.export_status(match[1])["status"] != "done":
                    raise FileNotFoundError
                mime = "text/plain; charset=utf-8" if match[2].endswith(".log") else None
                self.send_file(m.data_dir() / "exports" / match[1] / match[2], mime, download=match[2] != "render.log")
            elif path in PAGES:
                page = (m.HERE / PAGES[path]).read_text(encoding="utf-8")
                self.html(page.replace("{{ui}}", UI_PREFIX.lstrip("/")))
            elif path[1:] in STATIC:
                self.send_file(m.HERE / path[1:])
            else:
                raise FileNotFoundError
        except FileNotFoundError:
            self.json({"error": "文件或项目不存在"}, 404)
        except Forbidden as exc:
            self.json({"error": str(exc)}, 403)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, KeyError) as exc:
            self.json({"error": str(exc)}, 400)

    def body(self, limit):
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= limit:
            raise ValueError("请求为空或文件超出大小限制")
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError("文件传输中断，请重试上传。")
        return data

    def do_POST(self):
        host = self.headers.get("Host", "").lower()
        auth = self.server.auth
        if auth:
            if not self.valid_host(host):
                self.json({"error": "请求来源与工作台地址不匹配"}, 403)
                return
            self.account = auth.session(self.headers)
            url = urlsplit(self.path)
            if url.path == "/api/auth/logout":
                if not auth.accepts_origin(self.headers) or (self.account and not auth.matches_page(self.headers, self.account)):
                    self.json({"error": "页面登录状态需要刷新，请刷新后重试"}, 403)
                    return
                self.json({"ok": True}, cookies=auth.logout(self.headers))
                return
            if not self.account:
                self.json({"error": "请先使用培训宝登录"}, 401)
                return
            if not auth.accepts_write(self.headers, self.account):
                self.json({"error": "页面登录状态需要刷新，请刷新后重试"}, 403)
                return
            self.serve_in_workspace(url, self.post_workspace)
            return
        origin = self.headers.get("Origin", "").lower()
        direct_origin = f"http://{host}" if host in self.server.http_hosts else None
        if not self.valid_host(host) or (origin != direct_origin and origin not in self.server.https_origins):
            self.json({"error": "请求来源与工作台地址不匹配"}, 403)
            return
        self.account = None
        self.serve_in_workspace(urlsplit(self.path), self.post_workspace)

    def post_workspace(self, url):
        try:
            if url.path == "/api/dictation":
                self.claim_editor()
                text = providers.dictation_text(self.body(2 * 1024 * 1024), self.headers.get_content_type())
                self.json({"text": text})
                return
            if url.path == "/api/upload":
                self.claim_editor()
                self.json(*self.post_upload(parse_qs(url.query)))
                return
            if url.path == "/api/video-import":
                self.claim_editor()
                query = parse_qs(url.query)
                name = query.get("name", [""])[0]
                folder = query.get("folder", [flow.DEFAULT])[0]
                if Path(name).suffix.lower() not in m.VIDEO:
                    raise ValueError("请选择 MP4 或 WebM 视频")
                data = self.body(m.MAX_ASSET)
                with LOCK:
                    flow.folder_info(folder)
                    self.claim_editor()
                    item = m.register_asset(name, data, "导入视频")
                    flow.add_assets(folder, [item["id"]])
                self.json(open_editable_video(folder, m.find_asset(item["id"])))
                return
            if self.headers.get_content_type() != "application/json":
                raise ValueError("需要 JSON 请求")
            limit = 16 if url.path in {"/api/save", "/api/export", "/api/range-proposal", "/api/template-save",
                                       "/api/character-action"} else 2
            result = self.mutate(url.path, json.loads(self.body(limit * 1024 * 1024)))
            accepted = url.path == "/api/production-step" and result.get("accepted")
            self.json(result, 202 if accepted else 200)
        except Forbidden as exc:
            self.json({"error": str(exc)}, 403)
        except FileNotFoundError:
            self.json({"error": "文件或项目不存在"}, 404 if self.space or url.path in collaboration.WRITE else 400)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, ImportError, subprocess.SubprocessError) as exc:
            logging.warning("Request failed at %s (%s)", url.path, type(exc).__name__)
            hint = (str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError)
                    else "无法处理输入，请检查文件格式或运行依赖")
            self.json({"error": hint}, 400)

    def post_upload(self, query):
        phase = query.get("phase", [""])[0]
        owner = (m.data_dir(), self.account["user_id"] if self.account else "")
        uploads = self.server.uploads
        if phase in ("", "start"):
            name = query.get("name", [""])[0]
            folder = query.get("folder", [flow.DEFAULT])[0]
            directory = flow.asset_directory(query.get("relative_path", [""])[0], name)
            background = query.get("background") == ["1"]
            asset_type = query.get("type", [""])[0]
            if phase == "start":
                with LOCK:
                    flow.folder_info(folder)
                size = int(query.get("size", [0])[0])
                return uploads.start(owner, (folder, name, directory, background, asset_type), size), 201
            return self.import_upload(folder, name, directory, background, asset_type, self.body(m.MAX_ASSET))
        identity = query.get("upload", [""])[0]
        if phase == "part":
            offset = int(query.get("offset", [-1])[0])
            return uploads.append(identity, owner, offset, self.body(PART_BYTES)), 200
        if phase == "finish":
            return uploads.finish(identity, owner, self.import_upload)
        if phase == "cancel":
            return uploads.cancel(identity, owner), 200
        raise ValueError("无法识别上传操作。")

    def import_upload(self, folder, name, directory, background, asset_type, data):
        with LOCK:
            flow.folder_info(folder)
        archive = Path(name).suffix.lower() == ".zip"
        if asset_type not in ("", "screenshot") or archive and asset_type:
            raise ValueError("请选择一张受支持的界面截图。")
        if archive and background:
            self.claim_editor()
            return self.media.archive(folder, data, directory), 202
        files, directories, skipped = (flow.read_asset_archive(data, directory) if archive
                                        else ([(name, data, directory)], [], 0))
        self.claim_editor()
        result = flow.import_asset_files(folder, files, directories, skipped, LOCK, archive=archive,
                                         authorize=self.claim_editor, asset_type=asset_type)
        return result, 200

    def mutate(self, path, data):
        if not isinstance(data, dict):
            raise ValueError("需要提交操作参数")
        if path in collaboration.WRITE:
            with LOCK:
                return self.server.collab.write(path, data, self.account, self.space)
        space = getattr(self, "space", None)
        if space and path not in {"/api/template", "/api/subtitles", "/api/motion-asset"}:
            self.claim_editor()
        folder = data.get("folder", flow.DEFAULT)
        if path == "/api/dictation-correct":
            return dictation_correction.correct(data.get("text"), data.get("inline", False))
        if path == "/api/voice-preview":
            return {"audio": base64.b64encode(providers.voice_preview(data.get("voice", ""))).decode("ascii")}
        if path == "/api/team-preview":
            return self.parallel_preview(data, folder)
        if path == "/api/episode":
            return episodes.create(folder, data, LOCK)
        if path == "/api/video-recreate":
            with LOCK:
                index = flow.scoped_index(folder, m.asset_index())
                source = index[m.require_asset(data["asset"], index, "视频")]
            return open_editable_video(folder, source, data.get("subtitle", ""), force=data.get("force") is True)
        if path == "/api/template-markdown":
            with LOCK:
                index = flow.scoped_index(folder, m.asset_index())
            if data.get("ppt_preview") is not None:
                shot = m.normalize_shot(data["ppt_preview"], index, set())
                phase = data.get("phase")
                if "ppt_page" not in shot or phase not in ("opening", "body", "closing"):
                    raise ValueError("请选择原稿参考页")
                options = m.ppt_options(data.get("ppt_options"))
                ratio = "9:16" if data.get("ratio") == "9:16" else "16:9"
                example = ppt_design.example(shot, options["mode"], phase, ratio, index,
                                             derived=phase == "closing" and options["closing"] == -1)
                return {"scene": example}
            if presentation := data.get("presentation"):
                source = index[m.require_asset(presentation, index, "文档")]
                if source["path"].suffix.lower() != ".pptx":
                    raise ValueError("请上传 .pptx 格式的 PowerPoint 文件")
                project, pictures, notes = pptx_templates.visual_source(source)
                with LOCK:
                    if space:
                        self.claim_editor()
                    project, additions = pptx_templates.materialize(project, pictures, index, origin=presentation)
                    if additions:
                        flow.add_visual_assets(folder, additions)
                return {"project": project, "notes": notes}
            markdown = m.string(data.get("markdown", ""), 12000)
            if master := data.get("master"):
                return {"project": template_design.import_master(master, markdown, index)}
            reference = index[m.require_asset(data["reference"], index, "图片")] if data.get("reference") else None
            documents = [m.require_asset(key, index, "文档") for key in m.entries(data.get("documents", []), 3)]
            if documents:
                sources = flow.sources(documents, index)
                if not markdown.strip() and len(sources) == 1 and index[documents[0]]["path"].suffix.lower() == ".docx":
                    markdown = sources[0]["text"]
                else:
                    sections = [f"# {item['title']}\n{item['text'][:4000]}" for item in sources]
                    markdown = "\n\n".join([markdown, *sections]).strip()[:12000]
            project, asset, notes = template_design.draft(markdown, data.get("ratio"), index, reference,
                                                          mode=data.get("mode", "native"))
            with LOCK:
                if asset:
                    flow.add_visual_assets(folder, {asset["id"]: {"title": asset["title"], "reusable": False, "tags": ["模板背景"]}})
                elif (missing := [key for key in required_assets(project) if key not in index]):
                    flow.add_assets(folder, missing)
            return {"project": project, "notes": notes}
        if path == "/api/wan-video-resume":
            return self.media.wan(wan_project(data["project"]), folder, resume=True)
        if path == "/api/wan-video":
            prompt = m.string(data["prompt"], 4000).strip()
            ratio = data["ratio"]
            seconds = data["duration"]
            if not prompt or ratio not in ("16:9", "9:16") or type(seconds) is not int or not 2 <= seconds <= 30:
                raise ValueError("请输入画面提示词、横版或竖版画幅，以及 2–30 秒的整数时长")
            reference = m.string(data.get("reference", ""), 4000).strip()
            parsed = urlsplit(reference)
            if reference and (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password):
                raise ValueError("参考图片需要可访问的 HTTPS 地址")
            request_id = data.get("request_id", "")
            if request_id and (not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9-]{16,64}", request_id)):
                raise ValueError("生成请求编号无效")
            return self.media.wan(wan_project(data["project"]), folder,
                                        spec=(prompt, ratio, seconds, reference), request_id=request_id)
        if path == "/api/folder-new":
            with LOCK:
                return flow.add_folder(data["name"])
        if path == "/api/asset-folders":
            paths = [m.string(path, 1025) for path in m.entries(data.get("directories"), 200)]
            if any(":" in path for path in paths):
                raise ValueError("素材的文件夹路径无效")
            paths = [flow.asset_directory(path + "/_", "_") for path in paths]
            with LOCK:
                self.claim_editor()
                flow.add_asset_entries(folder, (), paths)
            return {"ok": True}
        if path == "/api/asset-remove":
            with LOCK:
                self.claim_editor()
                item = flow.scoped_index(folder, m.asset_index()).get(data.get("asset"))
                if not item or item.get("library_hidden"):
                    raise ValueError("这份文件已从项目资产库移除")
                flow.remove_asset_placement(folder, item, m.string(data.get("directory", ""), 1024),
                                            m.string(data.get("name"), 180))
            return {"ok": True}
        if path == "/api/asset-screenshot":
            with LOCK:
                self.claim_editor()
                index = flow.scoped_index(folder, m.asset_index())
                asset = m.require_asset(data.get("asset"), index, "图片")
                item = index[asset]
                if not m.in_library(item) or not visual_assets.is_screenshot_source(item):
                    raise ValueError("请选择已在当前项目库中的界面截图。")
                info = chat_images.screenshot_metadata(item["path"])
                flow.add_asset_entries(folder, (), metadata={asset: info})
                return m.public_asset({**item, **info})
        if path == "/api/asset-folder-remove":
            with LOCK:
                self.claim_editor()
                flow.remove_asset_folder(folder, m.string(data.get("directory"), 1024))
            return {"ok": True}
        if path == "/api/asset-collect":
            with LOCK:
                video = flow.key(data["id"])
                self.claim_editor(video)
                if flow.folder_of(video) != folder:
                    raise ValueError("对话不属于当前项目")
                project = m.read_json(active_project_path(video))
                state = flow.read_state(video) or {}
                media = state.get("drafts", {}).get("roles", {}).get("media", {})
                candidates = set(required_assets(project))
                candidates.update(row["asset"] for row in media.get("placements", []) if row)
                candidates.update(row.get("candidate") for row in media.get("scene_requests", []))
                asset = m.string(data.get("asset"), 100)
                index = flow.scoped_index(folder, m.asset_index())
                item = index.get(asset)
                if item and item["source"] == "百炼万相" and asset not in candidates:
                    candidates.add((self.media.wan(video, folder).get("asset") or {}).get("id"))
                if not item or asset not in candidates or item["kind"] not in ("图片", "视频"):
                    raise ValueError("请选择当前视频的图片或视频素材")
                if not m.in_library(item):
                    info = {"title": item["title"], "tags": item.get("tags", []),
                            "reusable": True, "library_approved": True}
                    flow.add_visual_assets(folder, {asset: info})
                    flow.add_assets(folder, [asset])
                    item = flow.scoped_index(folder, {asset: m.find_asset(asset)})[asset]
                return m.public_asset(item)
        if path == "/api/production-new":
            with LOCK:
                template = data.get("template")
                ratio = data.get("ratio")
                if template:
                    flow.folder_info(folder)
                    index = flow.scoped_index(folder, m.asset_index())
                    selected = library(index, folder).get(flow.key(template))
                    if selected is None:
                        raise ValueError("所选模板不在当前工作区的模板库")
                    use_template_assets(folder, selected, index)
                    if not selected.get("style_pack"):
                        ratio = selected["project"]["ratio"]
                state, project = flow.create_video(folder, data["name"], ratio,
                    conversation=data.get("conversation") is True, template=template)
                versions.History().record(state["id"], project, state, getattr(self, "account", None), title="创建了视频")
                return {"state": session_memory.public_state(state), "project": project}
        if path == "/api/production-step":
            self.claim_editor(data["id"])
            return production_step(data, folder, actor=self.account, authorize=lambda: self.claim_editor(data["id"]))
        if path == "/api/conversation-rename":
            video = flow.key(data["id"])
            name = m.string(data.get("name", ""), 100).strip()
            if not name:
                raise ValueError("请输入对话名称")
            with LOCK:
                if flow.folder_of(video) != folder:
                    raise ValueError("这条对话不在当前项目")
                self.claim_editor(video)
                file = active_project_path(video)
                project = m.read_json(file)
                if project["name"] != name:
                    history = versions.History()
                    state = flow.read_state(video)
                    history.ensure(video, project, state)
                    project = {**project, "name": name}
                    m.save_json(file, project)
                    history.record(video, project, state, self.account, title="重命名对话")
                return {"name": name, "change": versions.last_changes(video)}
        if path in {"/api/conversation-delete", "/api/conversation-restore"}:
            video = flow.key(data["id"])
            deleting = path == "/api/conversation-delete"
            with LOCK:
                if space:
                    self.claim_editor(video)
                if deleting and (m.data_dir(), video) in ACTIVE_STEPS:
                    raise ValueError("请等这条对话处理完当前任务，再删除")
                flow.set_conversation_deleted(folder, video, deleting)
            return {"deleted": deleting}
        if path == "/api/chat":
            self.claim_editor(data["id"])
            return chat_turn(data, folder, self.media, actor=self.account, authorize=self.claim_editor)
        if path == "/api/save":
            with LOCK:
                video = data["id"]
                self.claim_editor(video)
                file = active_project_path(video)
                original = m.read_json(file)
                current = fingerprint(original)
                index = flow.scoped_index(flow.folder_of(video), m.asset_index())
                project = m.normalize_project(data["project"], index)
                updated = fingerprint(project)
                if updated != current:
                    if (self.space or data.get("fingerprint")) and data.get("fingerprint") != current:
                        raise ValueError("工程已在另一个页面更新，刷新后再修改")
                    history = versions.History()
                    _, state = collaboration.project_and_state(video)
                    history.ensure(video, original, state)
                    m.save_json(file, project)
                    history.record(video, project, state, self.account)
                return {"saved": True, "fingerprint": updated}
        if path == "/api/new":
            with LOCK:
                template = data.get("template")
                draft = data.get("draft")
                default_name = "未命名短片"
                title = "创建了视频"
                if template is not None:
                    item = flow.read_template(folder, template, {})
                    if not item or not (item.get("motion") or item.get("style_pack") or item.get("animated")):
                        raise ValueError("请选择可套用的视频或动效模板")
                    template = item["id"]
                    use_template_assets(folder, item, flow.scoped_index(folder, m.asset_index()))
                    title = "套用了 MG 模板" if item.get("style_pack") else "套用了动效模板"
                    if draft is None:
                        draft = (mg_style_samples.sample_project(template, data.get("ratio") or "16:9")
                                 if item.get("style_pack") else item["project"])
                        if item.get("style_pack"):
                            default_name = draft["name"]
                state, project = flow.create_video(folder, data.get("name", default_name), data.get("ratio"),
                                                    draft, production=False, conversation=bool(template),
                                                    template=template)
                versions.History().record(state["id"], project, state, getattr(self, "account", None), title=title)
                return {"id": state["id"], "project": project, "projects": list_projects(folder),
                        "fingerprint": fingerprint(project)}
        index = flow.scoped_index(folder, m.asset_index())
        if path == "/api/import":
            with LOCK:
                if data.get("kind") == "team-asset":
                    asset_id = data["id"]
                    shared = m.team_library().get(asset_id)
                    if not shared or asset_id not in index:
                        raise ValueError("请从已审核的团队共享素材中选择")
                    flow.add_asset_entries(folder, [(asset_id, None, shared["title"])])
                    return {"id": asset_id}
                original = flow.scoped_index(data["source"], m.asset_index())
                key = data["id"]
                if data.get("kind") == "template":
                    template = library(original, data["source"]).get(key)
                    if not template:
                        raise ValueError("源项目没有该模板")
                    # Old clients still send import requests. Reuse the shared template.
                    template = flow.workspace_template(template, folder)
                    use_template_assets(folder, template, index)
                    return {"id": template["id"]}
                if key not in original or not m.in_library(original[key]):
                    raise ValueError("源项目没有该素材")
                source = original[key]
                if source.get("library_approved"):
                    flow.add_visual_assets(folder, {key: {"title": source["title"], "tags": source.get("tags", []),
                                                           "reusable": True, "library_approved": True}})
                flow.add_asset_entries(folder, [(key, None, source["title"])])
                if source.get("role_id") and source.get("role_name"):
                    role = {field: source[field] for field in ("role_id", "role_name", "tags", "sha256")}
                    m.save_json(m.data_dir() / "roles" / folder / (flow.key(key.lower()) + ".json"),
                                {**role, "asset": key, "source_folder": data["source"]})
                return {"id": key}
        if path == "/api/role-candidate":
            reference = index[m.require_asset(data["reference"], index, "图片")]["path"] if data.get("reference") else None
            name, raw = providers.role_image(m.string(data["prompt"], 3000), reference)
            with LOCK:
                item = m.register_asset(name, raw, "待审人物")
                flow.add_assets(folder, [item["id"]])
                return m.public_asset(item)
        if path == "/api/role-approve":
            with LOCK:
                return flow.approve_role(folder, data["asset"], data["name"], data["tags"], index,
                                         data.get("reference", ""))
        if path == "/api/range-proposal":
            return edits.propose(data, index)
        if path == "/api/character-action":
            return edits.timeline.character_action(data, index)
        if path == "/api/motion-asset":
            return motion_assets.load(data["asset"],index)
        if path == "/api/motion-place":
            with LOCK:
                video=flow.key(data["project"])
                if flow.folder_of(video)!=folder:
                    raise ValueError("工程不属于当前项目")
                project=m.read_json(project_path(video))
                if data.get("fingerprint")!=fingerprint(project):
                    raise ValueError("工程已更新，请刷新后再插入动效")
                total=edits.timeline.duration(project)
                at=m.number(data["at"],0,max(0,total-.02))
                window=edits.timeline.picture_window_at(project,at)
                if not window:
                    raise ValueError("请把播放头移到镜头内")
                selection={"start":at,"end":window[2],"tracks":["mg"]}
                return motion_assets.place(project,motion_assets.load(data["asset"],index),selection,index)
        if path == "/api/template-use":
            with LOCK:
                item = flow.read_template(folder, data["id"], index)
                if not item:
                    raise ValueError("模板不存在或已删除")
                if data.get("revision", "") != item.get("revision", ""):
                    raise ValueError("模板已更新，请重新加载模板库")
                materials = use_template_assets(folder, item, index)
                return {"assets": [m.public_asset(row) for row in materials.values()]}
        if path == "/api/template":
            with LOCK:
                item = flow.read_template(folder, data["id"], index, ratio=data.get("ratio"))
                if not item:
                    raise ValueError("模板不存在或已删除")
                if data.get("detail") is True:
                    details = {key: item[key] for key in ("text_fields", "image_slot", "text_slots") if key in item}
                    if item.get("animated"):
                        details["text_fields"] = [layer["id"] for shot in item["project"]["scenes"]
                                                  for layer in shot["layers"] if layer["type"] == "text"]
                    return {**flow.template_summary(item), "project": item["project"], **details}
                return item["project"]
        if path == "/api/template-save":
            with LOCK:
                if data.get("id"):
                    index.update(template_materials(flow.read_template(folder, data["id"], index), index))
                return flow.save_template(folder, data["name"], data["project"], index,
                                          template=data.get("id"), revision=data.get("revision"))
        if path == "/api/template-delete":
            with LOCK:
                flow.archive_template(folder, data["id"], index, data.get("revision"))
                return {"deleted": True}
        if path == "/api/subtitles":
            asset = m.require_asset(data["asset"], index, "字幕")
            return m.read_srt(index[asset]["path"])
        if path == "/api/generate":
            refs = []
            templates = library(index, folder)
            for key in dict.fromkeys(m.entries(data.get("refs", []), 8)):
                if key in templates:
                    refs.append({**templates[key], "kind": "模板"})
                elif key in index and index[key]["kind"] in ("文档", "图片"):
                    refs.append(index[key])
                else:
                    raise ValueError("生成草稿可引用图片、标准文档和模板")
            prompt = m.string(data["prompt"], 4000).strip()
            if not prompt and not refs:
                raise ValueError("请先输入想法或引用素材")
            return providers.draft_with_provider(prompt, data.get("provider", "auto"), data.get("ratio"), refs, index)
        if path == "/api/speech":
            raw = providers.tts(data["text"])
            with LOCK:
                item = m.register_asset("生成配音.mp3", raw, "语音接口")
                flow.add_assets(folder, [item["id"]])
                return m.public_asset(item)
        if path == "/api/export":
            project = m.normalize_project(data["project"], index)
            video = data.get("id")
            if not video:
                return self.media.export(project, index, release_version())
            with LOCK:
                file = active_project_path(video)
                state = flow.read_state(video)
                if state and state["stage"] != "edit":
                    raise ValueError("请在对话中完成制作确认后再渲染")
                if state and state.get("visual_review"):
                    raise ValueError("请先处理对话中的画面要求。")
                if state and state.get("guided_course"):
                    flow.require_course_requirements(state)
                job = self.media.export(project, index, release_version())
                if (state and state["folder"] == folder and state["stage"] == "edit" and m.read_json(file) == project):
                    record_preview(state, job, self.account)
                return job
        if path == "/api/production-render":
            with LOCK:
                file = active_project_path(data["id"])
                state = flow.read_state(data["id"])
                if not state or state["folder"] != folder or state["stage"] != "edit":
                    raise ValueError("完成审核后才能生成视频预览")
                if state.get("visual_review"):
                    raise ValueError("请先处理对话中的画面要求。")
                if state.get("guided_course"):
                    flow.require_course_requirements(state)
                if (m.data_dir(), state["id"]) in ACTIVE_STEPS:
                    raise ValueError("请等待本对话当前操作完成")
                if state.get("preview"):
                    try:
                        current = self.media.export_status(state["preview"])
                    except FileNotFoundError:
                        pass
                    else:
                        if current["status"] in jobs.ACTIVE:
                            return {"id": state["preview"], **current}
                project = m.normalize_project(m.read_json(file), index)
                job = self.media.export(project, index, release_version(), scope=state["id"])
                record_preview(state, job, self.account)
                return job
        raise ValueError("接口不存在")

    def parallel_preview(self, data, folder):
        if not self.space:
            raise ValueError("此入口用于团队视频")
        video, key = flow.key(data["id"]), flow.key(data["request_id"])
        channel = flow.chat_channel(data.get("chat_channel", "main"))
        text = m.string(data["text"], 4000).strip()
        if not text:
            raise ValueError("请描述想改什么")
        with LOCK:
            project, main = collaboration.project_and_state(video)
            state = main if channel == "main" else flow.read_chat(video, channel)
            if state["folder"] != folder or state["stage"] != "edit":
                raise ValueError("请选择一份已经可以编辑的视频")
            history = versions.History()
            before = history.ensure(video, project, main)
            index = flow.scoped_index(folder, m.asset_index())
            refs = m.entries(data.get("refs", []), 12)
            templates = library(index, folder, applied=state.get("template"))
            if any(not isinstance(ref, str) or ref not in index and ref not in templates for ref in refs):
                raise ValueError("引用素材不属于当前项目")
        try:
            recall = session_memory.Recall(state, versions.context_messages(state, state.get("messages", [])), index, text)
            proposal = edits.propose_chat(project, text, data.get("scope"), index, refs, templates, folder,
                                          preferences=recall.notes[:10], conversation=recall.context(6000))
            reply = chat.answer("已生成修改预览，可对照后应用。", {"kind": "video-edit", **proposal,
                                "base": fingerprint(project), "base_video": video, "base_version": before})
        except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
            reply = chat.answer(str(exc) if isinstance(exc, ValueError) else "无法生成修改预览，请检查素材或接口。",
                                error=True)
        with LOCK:
            self.claim_editor()
            current_project, main = collaboration.project_and_state(video)
            current = main if channel == "main" else flow.read_chat(video, channel)
            messages = current.setdefault("messages", [])
            duplicate = next((row for row in messages if row["id"] == key), None)
            if duplicate and duplicate.get("author_id") != self.account["user_id"]:
                raise ValueError("这条消息已存在")
            if not duplicate:
                author = {**collaboration.who(self.account), "before_version": before, "after_version": before}
                messages.extend([{**author, "role": "user", "id": key, "text": text, "refs": refs},
                                 {**author, **assistant_line(reply, key)}])
                m.save_json(flow.chat_path(video, channel), current)
            return {"state": session_memory.public_state(current), "project": current_project, "assets": [],
                    "change": versions.last_changes(video)}


def studio_ready(port):
    expected = service_health(pxb_auth.Settings.from_environment(configured_public_origin()))
    client = HTTPConnection(LOOPBACK, port, timeout=.8)
    try:
        client.request("GET", "/api/health")
        response = client.getresponse()
        return response.status == 200 and json.loads(response.read(1024)) == expected
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        client.close()


def find_open_target(ports):
    for port in ports:
        try:
            listener = StudioServer((LOOPBACK, port), StudioHandler)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(exc, "winerror", None) not in (10013, 10048):
                raise
            if studio_ready(port):
                return None, port
        else:
            return listener, listener.server_port
    raise OSError("指定端口被占用，且没有可访问的工作台。可去掉 --port 自动寻找可用端口。")


def open_workbench(port):
    url = f"http://{LOOPBACK}:{port}/"
    print(f"工作台已就绪：{url}", flush=True)
    if not webbrowser.open(url):
        print("请在浏览器中打开上面的工作台地址。", flush=True)


def load_env_file(config_path=None):
    path = config_path if config_path is not None else m.HERE / ".env"
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        if config_path is not None:
            raise
        return
    except UnicodeError:
        raise OSError(f"请用 UTF-8 保存配置文件 {path}") from None

    values = {}
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, raw_value = line.partition("=")
        key = key.strip()
        error = f"配置文件 {path} 第 {number} 行格式错误，请使用 KEY=VALUE"
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or "\0" in raw_value:
            raise OSError(error)
        value = raw_value.lstrip()
        if value.startswith(("'", '"')):
            value, closing_quote, trailing = value[1:].partition(value[0])
            if not closing_quote or (trailing.strip() and not trailing.lstrip().startswith("#")):
                raise OSError(error)
        else:
            value = re.split(r"[ \t]+#", raw_value, maxsplit=1)[0].strip()
        values[key] = value

    for key, value in values.items():
        os.environ.setdefault(key, value)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, help="指定监听端口。使用 --open 时默认自动处理端口占用。")
    parser.add_argument("--host", choices=(LOOPBACK, "0.0.0.0"), default=LOOPBACK,
                        help="默认监听本机。容器使用 0.0.0.0。")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--env-file", type=Path, help="配置文件路径，默认读取 server.py 同目录的 .env。")
    args = parser.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port 需要是 0 到 65535 的整数")
    if args.open and args.host != LOOPBACK:
        parser.error("--open 只能从本机打开工作台")
    try:
        load_env_file(args.env_file)
        if not args.open:
            with StudioServer((args.host, START_PORT if args.port is None else args.port), StudioHandler) as server:
                print(f"http://{LOOPBACK}:{server.server_port}/", flush=True)
                server.serve_forever()
            return

        ports = [args.port] if args.port is not None else [*range(START_PORT, START_PORT + 5), 0]
        listener, port = find_open_target(ports)
        if listener is None:
            open_workbench(port)
            return
        with listener:
            worker = threading.Thread(target=listener.serve_forever, daemon=True)
            worker.start()
            try:
                if not studio_ready(port):
                    raise OSError(f"浏览器打开前的本机自检失败。工作台端口为 {port}。")
                open_workbench(port)
                worker.join()
            finally:
                listener.shutdown()
                worker.join()
    except (OSError, webbrowser.Error) as exc:
        raise SystemExit(f"启动工作台失败：{exc}") from exc
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
