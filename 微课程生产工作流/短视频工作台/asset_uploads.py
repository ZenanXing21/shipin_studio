"""Assemble bounded per-file uploads across multiple HTTP requests."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from threading import Lock
from time import monotonic
from typing import BinaryIO

import model as m


PART_BYTES = 4 * 1024 * 1024
IDLE_SECONDS = 900


@dataclass
class Upload:
    owner: tuple[Path, str]
    target: tuple[str, str, str, bool]
    size: int
    file: BinaryIO | None
    updated: float
    received: int = 0
    completing: bool = False
    result: tuple[dict, int] | None = None


class AssetUploads:
    def __init__(self):
        self.lock = Lock()
        self.uploads = {}

    def remove(self, identity):
        upload = self.uploads.pop(identity)
        if upload.file is not None:
            upload.file.close()

    def expire(self, now):
        for identity, upload in list(self.uploads.items()):
            if not upload.completing and upload.updated + IDLE_SECONDS < now:
                self.remove(identity)

    def get(self, identity, owner):
        now = monotonic()
        self.expire(now)
        upload = self.uploads.get(identity)
        if upload is None or upload.owner != owner:
            raise ValueError("上传已失效，请重新添加文件。")
        upload.updated = now
        return upload

    def start(self, owner, target, size):
        if not 0 < size <= m.MAX_ASSET:
            raise ValueError("请求为空或文件超出大小限制")
        with self.lock:
            now = monotonic()
            self.expire(now)
            if sum(item.file is not None and item.owner == owner for item in self.uploads.values()) >= 12:
                raise ValueError("还有多份文件正在上传，请等当前上传完成后再重试。")
            identity = m.uid()
            self.uploads[identity] = Upload(owner, target, size, TemporaryFile(), now)
        return {"upload": identity, "part_size": PART_BYTES}

    def append(self, identity, owner, offset, data):
        with self.lock:
            upload = self.get(identity, owner)
            if upload.completing or upload.file is None:
                raise ValueError("该文件已进入导入阶段。")
            end = offset + len(data)
            if not data or not 0 <= offset <= upload.received or end > upload.size:
                raise ValueError("文件分段的位置或大小无效，请重试上传。")
            upload.file.seek(offset)
            if offset < upload.received:
                if end > upload.received or upload.file.read(len(data)) != data:
                    raise ValueError("文件分段与已收到的数据不一致，请重试上传。")
            else:
                try:
                    upload.file.write(data)
                    upload.file.flush()
                except OSError:
                    upload.file.seek(upload.received)
                    upload.file.truncate()
                    raise
                upload.received = end
            return {"received": upload.received}

    def finish(self, identity, owner, import_file):
        with self.lock:
            upload = self.get(identity, owner)
            if upload.result is not None:
                return upload.result
            if upload.completing:
                raise ValueError("该文件正在导入，请稍候。")
            if upload.received != upload.size:
                raise ValueError("文件分段尚未收齐，请重试上传。")
            upload.completing = True
        try:
            upload.file.seek(0)
            result = import_file(*upload.target, upload.file.read())
        except Exception:
            with self.lock:
                upload.completing = False
                upload.updated = monotonic()
            raise
        with self.lock:
            upload.result = result
            upload.file.close()
            upload.file = None
            upload.completing = False
            upload.updated = monotonic()
        return result

    def cancel(self, identity, owner):
        with self.lock:
            upload = self.get(identity, owner)
            if not upload.completing and upload.result is None:
                self.remove(identity)
        return {"ok": True}

    def close(self):
        with self.lock:
            for identity in list(self.uploads):
                if not self.uploads[identity].completing:
                    self.remove(identity)
