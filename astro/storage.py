"""SQLite 持久化层：分析记录、照片/平移、亮斑坐标、来源标记。

数据库路径由环境变量 ``ASTRO_DB`` 或 ``create_app(db_path=...)`` 决定；
Docker Compose 中挂载到 ``/data/astro.db``。
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS photos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    dx          INTEGER NOT NULL DEFAULT 0,
    dy          INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS spots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    photo_id    INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    x           INTEGER NOT NULL,
    y           INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS markings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id  INTEGER NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    source_kind  TEXT NOT NULL CHECK (source_kind IN ('D','S')),
    source_x     INTEGER NOT NULL,
    source_y     INTEGER NOT NULL,
    decision     TEXT NOT NULL CHECK (decision IN ('required','excluded')),
    evidence     TEXT NOT NULL DEFAULT 'manual'
                 CHECK (evidence IN ('dark','starmap','manual')),
    note         TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (analysis_id, source_kind, source_x, source_y)
);

CREATE INDEX IF NOT EXISTS idx_photos_analysis ON photos(analysis_id, seq);
CREATE INDEX IF NOT EXISTS idx_spots_photo ON spots(photo_id, seq);
CREATE INDEX IF NOT EXISTS idx_markings_analysis ON markings(analysis_id);
"""


class Storage:
    """对 SQLite 的薄封装；每个方法使用短连接。"""

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)

    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.db() as conn:
            conn.executescript(SCHEMA)

    # ---------- 写入 ----------

    def create_analysis(
        self,
        title: str,
        photos: List[Dict[str, Any]],
        note: str = "",
    ) -> int:
        """创建一份分析及其照片、亮斑。

        ``photos`` 每项：``{"name": str, "dx": int, "dy": int,
        "spots": [{"x": int, "y": int}, ...]}``，顺序即照片顺序，
        第 0 张为首张基准（平移强制为 0）。
        """
        with self.db() as conn:
            cur = conn.execute(
                "INSERT INTO analyses(title, note) VALUES (?, ?)",
                (title, note),
            )
            analysis_id = int(cur.lastrowid)
            for p_seq, photo in enumerate(photos):
                dx = 0 if p_seq == 0 else int(photo["dx"])
                dy = 0 if p_seq == 0 else int(photo["dy"])
                p_cur = conn.execute(
                    "INSERT INTO photos(analysis_id, seq, name, dx, dy) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (analysis_id, p_seq, photo.get("name", "") or "", dx, dy),
                )
                photo_id = int(p_cur.lastrowid)
                for s_seq, spot in enumerate(photo["spots"]):
                    conn.execute(
                        "INSERT INTO spots(analysis_id, photo_id, seq, x, y) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            analysis_id,
                            photo_id,
                            s_seq,
                            int(spot["x"]),
                            int(spot["y"]),
                        ),
                    )
            return analysis_id

    def upsert_marking(
        self,
        analysis_id: int,
        source_kind: str,
        source_x: int,
        source_y: int,
        decision: str,
        evidence: str = "manual",
        note: str = "",
    ) -> int:
        """新增或更新某个来源的标记（同一来源只保留一条）。"""
        with self.db() as conn:
            conn.execute(
                """
                INSERT INTO markings(
                    analysis_id, source_kind, source_x, source_y,
                    decision, evidence, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(analysis_id, source_kind, source_x, source_y)
                DO UPDATE SET
                    decision = excluded.decision,
                    evidence = excluded.evidence,
                    note = excluded.note,
                    updated_at = datetime('now','localtime')
                """,
                (
                    analysis_id, source_kind, int(source_x), int(source_y),
                    decision, evidence, note,
                ),
            )
            row = conn.execute(
                "SELECT id FROM markings WHERE analysis_id=? "
                "AND source_kind=? AND source_x=? AND source_y=?",
                (analysis_id, source_kind, int(source_x), int(source_y)),
            ).fetchone()
            return int(row["id"])

    def delete_marking(self, analysis_id: int, marking_id: int) -> bool:
        with self.db() as conn:
            cur = conn.execute(
                "DELETE FROM markings WHERE id=? AND analysis_id=?",
                (marking_id, analysis_id),
            )
            return cur.rowcount > 0

    def clear_markings(self, analysis_id: int) -> int:
        with self.db() as conn:
            cur = conn.execute(
                "DELETE FROM markings WHERE analysis_id=?", (analysis_id,)
            )
            return int(cur.rowcount)

    def delete_analysis(self, analysis_id: int) -> bool:
        with self.db() as conn:
            cur = conn.execute(
                "DELETE FROM analyses WHERE id=?", (analysis_id,)
            )
            return cur.rowcount > 0

    # ---------- 读取 ----------

    def list_analyses(self) -> List[Dict[str, Any]]:
        with self.db() as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.title, a.note, a.created_at,
                       (SELECT COUNT(*) FROM photos p WHERE p.analysis_id=a.id)
                           AS photo_count,
                       (SELECT COUNT(*) FROM spots s WHERE s.analysis_id=a.id)
                           AS spot_count,
                       (SELECT COUNT(*) FROM markings m WHERE m.analysis_id=a.id)
                           AS marking_count
                FROM analyses a
                ORDER BY a.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_analysis(self, analysis_id: int) -> Optional[Dict[str, Any]]:
        with self.db() as conn:
            row = conn.execute(
                "SELECT * FROM analyses WHERE id=?", (analysis_id,)
            ).fetchone()
            if row is None:
                return None
            data = dict(row)

            photo_rows = conn.execute(
                "SELECT * FROM photos WHERE analysis_id=? ORDER BY seq, id",
                (analysis_id,),
            ).fetchall()
            photos: List[Dict[str, Any]] = []
            for pr in photo_rows:
                photo = dict(pr)
                spot_rows = conn.execute(
                    "SELECT * FROM spots WHERE photo_id=? ORDER BY seq, id",
                    (photo["id"],),
                ).fetchall()
                photo["spots"] = [dict(s) for s in spot_rows]
                photos.append(photo)
            data["photos"] = photos

            marking_rows = conn.execute(
                "SELECT * FROM markings WHERE analysis_id=? ORDER BY id",
                (analysis_id,),
            ).fetchall()
            data["markings"] = [dict(m) for m in marking_rows]
            return data
