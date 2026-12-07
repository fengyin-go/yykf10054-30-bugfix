"""诊断案件证据链的持久化仓库。

与通用模块的 ``modules`` JSON 表共用同一个 SQLite 文件，但使用独立的
``diagnosis_cases`` 表：每个案件一个 JSON 文档，来源只追加、快照与回执不可变。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from app.store import store

TABLE = "diagnosis_cases"


class DiagnosisCaseRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else store.path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute(
                f"CREATE TABLE IF NOT EXISTS {TABLE} ("
                "code TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )
            db.commit()

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def get(self, code: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                f"SELECT payload FROM {TABLE} WHERE code=?", (code,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                f"SELECT payload FROM {TABLE} ORDER BY updated_at DESC"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def upsert(self, case: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(case, ensure_ascii=False)
        with closing(self.connect()) as db:
            db.execute(
                f"INSERT INTO {TABLE}(code, payload, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(code) DO UPDATE SET payload=excluded.payload, "
                "updated_at=excluded.updated_at",
                (case["code"], payload, case.get("updated_at", "")),
            )
            db.commit()
        return case

    def delete(self, code: str) -> None:
        with closing(self.connect()) as db:
            db.execute(f"DELETE FROM {TABLE} WHERE code=?", (code,))
            db.commit()


diagnosis_repository = DiagnosisCaseRepository()
