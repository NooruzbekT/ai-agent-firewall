from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from aff.gateway.domain.entities.audit_event import AuditAnchor

_UNREADABLE = AuditAnchor(seq=0, hash="", at=datetime.fromtimestamp(0, UTC), mac="")


class FileAuditAnchorStore:
    """Якоря — JSON-строки в append-only файле; читается последняя завершённая строка.

    Строка без перевода строки в конце — недописанная при сбое: пропускается, а не считается
    порчей.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    async def latest(self) -> AuditAnchor | None:
        return await asyncio.to_thread(self._read_latest)

    async def append(self, anchor: AuditAnchor) -> None:
        await asyncio.to_thread(self._append, anchor)

    def _read_latest(self) -> AuditAnchor | None:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        complete = text if text.endswith("\n") else text.rpartition("\n")[0]
        last = next((line for line in reversed(complete.splitlines()) if line.strip()), None)
        if last is None:
            return None
        try:
            data = json.loads(last)
            return AuditAnchor(
                seq=int(data["seq"]),
                hash=str(data["hash"]),
                at=datetime.fromisoformat(data["at"]),
                mac=str(data["mac"]),
            )
        except (ValueError, TypeError, KeyError):
            # Испорченный якорь — не «якоря нет»: иначе порча файла отключала бы сверку.
            return _UNREADABLE

    def _append(self, anchor: AuditAnchor) -> None:
        line = json.dumps(
            {
                "seq": anchor.seq,
                "hash": anchor.hash,
                "at": anchor.at.astimezone(UTC).isoformat(timespec="microseconds"),
                "mac": anchor.mac,
            }
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a+b") as fh:
            fh.seek(0, os.SEEK_END)
            torn = False
            if fh.tell() > 0:
                fh.seek(-1, os.SEEK_END)
                torn = fh.read(1) != b"\n"
            fh.write((("\n" if torn else "") + line + "\n").encode())
            fh.flush()
            os.fsync(fh.fileno())
