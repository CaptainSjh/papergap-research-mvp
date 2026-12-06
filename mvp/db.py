"""SQLite persistence for the PaperGap Research MVP.

Only the Python standard library is used.  All list/dict payloads are stored as
JSON text so the MVP can stay migration-free for JSON payloads while still
adding real columns for fields that the API and tests need to query.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone

import crypto

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA secure_delete=ON;

CREATE TABLE IF NOT EXISTS app_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspaces (
  token TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  last_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  token TEXT NOT NULL,
  direction_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'empty',
  stale_reason TEXT NOT NULL DEFAULT '',
  analysis_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS papers (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  filename TEXT NOT NULL,
  stored_name TEXT,
  title TEXT,
  authors TEXT NOT NULL DEFAULT '',
  year INTEGER,
  venue TEXT NOT NULL DEFAULT '',
  doi TEXT NOT NULL DEFAULT '',
  abstract TEXT NOT NULL DEFAULT '',
  source_type TEXT NOT NULL DEFAULT 'pdf',
  size_bytes INTEGER NOT NULL DEFAULT 0,
  title_norm TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  pages_enc BLOB,
  path TEXT,
  page_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',
  error TEXT,
  sha256 TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id TEXT NOT NULL,
  page_no INTEGER NOT NULL,
  text TEXT NOT NULL,
  FOREIGN KEY(paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  page_no INTEGER NOT NULL,
  sentence TEXT NOT NULL,
  cue TEXT NOT NULL,
  gap_type TEXT NOT NULL,
  strength TEXT NOT NULL,
  keyword TEXT,
  keywords_json TEXT NOT NULL DEFAULT '[]',
  author_stated INTEGER NOT NULL DEFAULT 0,
  char_start INTEGER,
  char_end INTEGER,
  quote_hash TEXT,
  locatable INTEGER NOT NULL DEFAULT 1,
  locatable_reason TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS gaps (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  title TEXT NOT NULL,
  keyword TEXT,
  type TEXT NOT NULL,
  confidence TEXT NOT NULL,
  strength TEXT NOT NULL,
  rationale TEXT NOT NULL,
  possible_direction TEXT NOT NULL,
  formal INTEGER NOT NULL,
  author_stated INTEGER NOT NULL DEFAULT 0,
  cross_papers INTEGER NOT NULL DEFAULT 0,
  why TEXT NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  paper_ids_json TEXT NOT NULL DEFAULT '[]',
  evidence_count INTEGER NOT NULL DEFAULT 0,
  rank INTEGER,
  top5 INTEGER NOT NULL DEFAULT 0,
  selected INTEGER NOT NULL DEFAULT 0,
  user_note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS topics (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  gap_id TEXT NOT NULL,
  title TEXT NOT NULL,
  question TEXT NOT NULL,
  method TEXT NOT NULL,
  data TEXT NOT NULL,
  feasibility TEXT NOT NULL,
  risk TEXT NOT NULL,
  feasibility_level TEXT,
  risk_level TEXT,
  feasibility_data_json TEXT NOT NULL DEFAULT '{}',
  feasibility_method_json TEXT NOT NULL DEFAULT '{}',
  feasibility_time_json TEXT NOT NULL DEFAULT '{}',
  feasibility_capability_json TEXT NOT NULL DEFAULT '{}',
  risks_json TEXT NOT NULL DEFAULT '{}',
  angle TEXT,
  evidence_ids_json TEXT NOT NULL DEFAULT '[]',
  selected INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(gap_id) REFERENCES gaps(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS arguments (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  topic_id TEXT NOT NULL,
  gap_id TEXT,
  fields_json TEXT NOT NULL DEFAULT '{}',
  edited INTEGER NOT NULL DEFAULT 0,
  edited_at TEXT,
  edit_history_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
  FOREIGN KEY(topic_id) REFERENCES topics(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS outlines (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  sections_json TEXT NOT NULL DEFAULT '[]',
  payload_json TEXT NOT NULL DEFAULT '{}',
  stale INTEGER NOT NULL DEFAULT 0,
  stale_reason TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_papers_project ON papers(project_id);
CREATE INDEX IF NOT EXISTS idx_pages_paper ON pages(paper_id);
CREATE INDEX IF NOT EXISTS idx_evidence_project ON evidence(project_id);
CREATE INDEX IF NOT EXISTS idx_evidence_paper ON evidence(paper_id);
CREATE INDEX IF NOT EXISTS idx_gaps_project ON gaps(project_id);
CREATE INDEX IF NOT EXISTS idx_topics_project ON topics(project_id);
CREATE INDEX IF NOT EXISTS idx_topics_gap ON topics(gap_id);
CREATE INDEX IF NOT EXISTS idx_arguments_project ON arguments(project_id);
CREATE INDEX IF NOT EXISTS idx_outlines_project ON outlines(project_id);
"""


ARGUMENT_EDITABLE_FIELDS = (
    "background", "gap", "question", "method", "data", "contribution", "risk", "notes",
)
OUTLINE_STALE_REASON_ARGUMENT = "论证卡已更新，请重新生成提纲"
MAX_EDIT_HISTORY = 100
MIGRATION_FAILED_MESSAGE = (
    "数据迁移失败：请检查磁盘空间/目录写权限/系统 openssl；服务未启动；原文件保留。"
)
FEASIBILITY_DIMENSIONS = ("data", "method", "time", "capability")
RISK_DIMENSIONS = ("technical", "data", "ethics", "time")

# Columns that must be encrypted at rest.  Schema/IDs/timestamps/counters and
# generic labels (status, type, confidence, page numbers, hashes) stay plaintext
# on purpose so SQLite can still index/join them.
SENSITIVE_COLUMNS = {
    "projects": ("name", "direction_json", "stale_reason", "analysis_json"),
    "papers": (
        "filename", "stored_name", "title", "authors", "venue", "doi",
        "abstract", "title_norm", "metadata_json",
    ),
    "evidence": (
        "sentence", "cue", "keyword", "keywords_json", "locatable_reason",
    ),
    "gaps": (
        "title", "keyword", "rationale", "possible_direction", "why",
        "evidence_json", "paper_ids_json", "user_note",
    ),
    "topics": (
        "title", "question", "method", "data", "feasibility", "risk",
        "feasibility_data_json", "feasibility_method_json",
        "feasibility_time_json", "feasibility_capability_json", "risks_json",
        "angle", "evidence_ids_json",
    ),
    "arguments": ("fields_json", "edit_history_json"),
    "outlines": ("sections_json", "payload_json", "stale_reason"),
}


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id(prefix):
    return prefix + uuid.uuid4().hex


def _json_load(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _json_dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def normalize_title(value):
    """Normalize a title for duplicate detection and preserved-edit matching."""
    text = unicodedata.normalize("NFKC", value or "").lower()
    text = re.sub(r"[^\w㐀-鿿]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def title_similarity(left, right):
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _parse_year(value):
    if value in (None, ""):
        return None
    try:
        year = int(str(value).strip()[:4])
    except (TypeError, ValueError):
        return None
    if 1900 <= year <= 2100:
        return year
    return None


class Database:
    def __init__(self, data_dir, crypto_manager=None):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.db_path = os.path.join(self.data_dir, "app.db")
        self.crypto = crypto_manager or crypto.CryptoManager(self.data_dir)
        self.init()

    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=ON")
        return conn

    def init(self):
        conn = self.connect()
        migrated = False
        try:
            conn.executescript(SCHEMA)
            self._verify_key(conn, create=False)
            migrated = self._migrate(conn)
            self._verify_key(conn, create=True)
            conn.commit()
        finally:
            conn.close()
        if migrated:
            self._compact()

    # -- encryption helpers ----------------------------------------------
    def enc_text(self, value):
        if value is None or value == "":
            return value
        return self.crypto.encrypt_text(str(value))

    def dec_text(self, value):
        if value is None:
            return None
        return self.crypto.decrypt_text(str(value))

    def dump_json(self, value):
        return self.crypto.encrypt_text(_json_dump(value))

    def load_json(self, value, default):
        if value is None or value == "":
            return default
        return _json_load(self.crypto.decrypt_text(str(value)), default)

    def _verify_key(self, conn, create=True):
        row = conn.execute(
            "SELECT value FROM app_meta WHERE key='key_check'"
        ).fetchone()
        if row:
            try:
                value = self.dec_text(row["value"])
            except crypto.CryptoError:
                raise crypto.CryptoError(
                    "key_mismatch",
                    "当前数据密钥无法解密已有数据（密钥检查失败）。请恢复原来的 "
                    "PAPERGAP_DATA_KEY 或 .pg_key；密钥丢失时数据无法恢复。",
                )
            if value != crypto.KEY_CHECK_VALUE:
                raise crypto.CryptoError(
                    "key_mismatch",
                    "数据密钥检查值不匹配。请恢复原来的密钥；不会以错误密钥继续运行。",
                )
        elif create:
            conn.execute(
                "INSERT INTO app_meta (key,value) VALUES ('key_check',?)",
                (self.crypto.encrypt_text(crypto.KEY_CHECK_VALUE),),
            )

    def _compact(self):
        """Remove stale plaintext remnants after the one-time migration."""
        conn = self.connect()
        try:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            try:
                conn.execute("VACUUM")
            except sqlite3.Error:
                pass
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
        finally:
            conn.close()

    @staticmethod
    def _table_columns(conn, table):
        return {row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)}

    def _add_column(self, conn, table, column, definition):
        if column not in self._table_columns(conn, table):
            conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, definition))

    def _migrate(self, conn):
        """Add new columns/tables without losing data created by earlier MVPs."""
        argument_columns = self._table_columns(conn, "arguments")
        if "edited_at" not in argument_columns:
            conn.execute("ALTER TABLE arguments ADD COLUMN edited_at TEXT")
        if "edit_history_json" not in argument_columns:
            conn.execute(
                "ALTER TABLE arguments ADD COLUMN edit_history_json TEXT NOT NULL DEFAULT '[]'"
            )
        outline_columns = self._table_columns(conn, "outlines")
        if "stale" not in outline_columns:
            conn.execute("ALTER TABLE outlines ADD COLUMN stale INTEGER NOT NULL DEFAULT 0")
        if "stale_reason" not in outline_columns:
            conn.execute(
                "ALTER TABLE outlines ADD COLUMN stale_reason TEXT NOT NULL DEFAULT ''"
            )

        # v0.8: project stale reason.
        self._add_column(conn, "projects", "stale_reason", "TEXT NOT NULL DEFAULT ''")

        # v0.8: paper metadata / dedupe / source type.
        self._add_column(conn, "papers", "authors", "TEXT NOT NULL DEFAULT ''")
        self._add_column(conn, "papers", "year", "INTEGER")
        self._add_column(conn, "papers", "venue", "TEXT NOT NULL DEFAULT ''")
        self._add_column(conn, "papers", "doi", "TEXT NOT NULL DEFAULT ''")
        self._add_column(conn, "papers", "abstract", "TEXT NOT NULL DEFAULT ''")
        self._add_column(conn, "papers", "source_type", "TEXT NOT NULL DEFAULT 'pdf'")
        self._add_column(conn, "papers", "size_bytes", "INTEGER NOT NULL DEFAULT 0")
        self._add_column(conn, "papers", "title_norm", "TEXT NOT NULL DEFAULT ''")
        self._add_column(conn, "papers", "metadata_json", "TEXT NOT NULL DEFAULT '{}'")

        # v0.9: whole-document pages ciphertext.
        self._add_column(conn, "papers", "pages_enc", "BLOB")

        # v0.8: evidence localization.
        self._add_column(conn, "evidence", "char_start", "INTEGER")
        self._add_column(conn, "evidence", "char_end", "INTEGER")
        self._add_column(conn, "evidence", "quote_hash", "TEXT")
        self._add_column(conn, "evidence", "locatable", "INTEGER NOT NULL DEFAULT 1")
        self._add_column(
            conn, "evidence", "locatable_reason", "TEXT NOT NULL DEFAULT ''"
        )

        # v0.8: four-dimensional feasibility and risk matrix.
        self._add_column(
            conn, "topics", "feasibility_data_json", "TEXT NOT NULL DEFAULT '{}'"
        )
        self._add_column(
            conn, "topics", "feasibility_method_json", "TEXT NOT NULL DEFAULT '{}'"
        )
        self._add_column(
            conn, "topics", "feasibility_time_json", "TEXT NOT NULL DEFAULT '{}'"
        )
        self._add_column(
            conn, "topics", "feasibility_capability_json", "TEXT NOT NULL DEFAULT '{}'"
        )
        self._add_column(conn, "topics", "risks_json", "TEXT NOT NULL DEFAULT '{}'")

        # Backfill workspaces from any pre-v0.8 projects.
        conn.execute(
            "INSERT OR IGNORE INTO workspaces (token, created_at, last_seen)"
            " SELECT token, MIN(created_at), MAX(updated_at) FROM projects"
            " WHERE token IS NOT NULL AND token != '' GROUP BY token"
        )
        self._backfill_papers(conn)
        self._backfill_evidence(conn)
        fields_changed = self._migrate_field_encryption(conn)
        pages_changed = self._migrate_pages_encryption(conn)
        return fields_changed or pages_changed

    def _backfill_papers(self, conn):
        rows = conn.execute(
            "SELECT id, title, filename, title_norm, size_bytes, path, metadata_json"
            " FROM papers"
        ).fetchall()
        for row in rows:
            updates = []
            values = []
            title = self.dec_text(row["title"]) or os.path.splitext(
                self.dec_text(row["filename"]) or ""
            )[0]
            if not row["title_norm"]:
                updates.append("title_norm=?")
                values.append(self.enc_text(normalize_title(title)))
            if not row["size_bytes"] and row["path"]:
                try:
                    size = os.path.getsize(row["path"])
                except OSError:
                    size = 0
                if size:
                    updates.append("size_bytes=?")
                    values.append(size)
            metadata_plain = self.dec_text(row["metadata_json"]) or ""
            if not metadata_plain or metadata_plain == "{}":
                updates.append("metadata_json=?")
                values.append(self.dump_json({"title": title, "extracted": "migration"}))
            if updates:
                values.append(row["id"])
                conn.execute(
                    "UPDATE papers SET %s WHERE id=?" % ", ".join(updates), values
                )

    def _pages_map_from_row(self, conn, paper_id, cache):
        if paper_id in cache:
            return cache[paper_id]
        row = conn.execute(
            "SELECT pages_enc, page_count FROM papers WHERE id=?", (paper_id,)
        ).fetchone()
        pages = []
        if row and row["pages_enc"]:
            try:
                raw = self.crypto.decrypt_bytes(bytes(row["pages_enc"]))
                loaded = json.loads(raw.decode("utf-8"))
                if isinstance(loaded, list):
                    pages = loaded
            except crypto.CryptoError:
                raise
            except (ValueError, UnicodeDecodeError):
                pages = []
        if not pages:
            rows = conn.execute(
                "SELECT page_no,text FROM pages WHERE paper_id=? ORDER BY page_no ASC",
                (paper_id,),
            ).fetchall()
            pages = [dict(r) for r in rows]
        cache[paper_id] = pages
        return pages

    def _backfill_evidence(self, conn):
        rows = conn.execute(
            "SELECT e.id, e.paper_id, e.page_no, e.sentence, e.char_start,"
            " e.char_end, e.quote_hash, e.locatable, p.text"
            " FROM evidence e LEFT JOIN pages p"
            " ON p.paper_id=e.paper_id AND p.page_no=e.page_no"
            " WHERE e.quote_hash IS NULL OR e.quote_hash=''"
        ).fetchall()
        import hashlib

        page_cache = {}
        for row in rows:
            sentence = self.dec_text(row["sentence"]) or ""
            quote_hash = hashlib.sha256(sentence.encode("utf-8")).hexdigest()
            locatable = 1
            reason = ""
            start = None
            end = None
            page_text = row["text"] or ""
            if not page_text:
                pages = self._pages_map_from_row(conn, row["paper_id"], page_cache)
                page = next(
                    (p for p in pages if int(p.get("page_no", 0)) == int(row["page_no"])),
                    None,
                )
                page_text = (page or {}).get("text") or ""
            if page_text and sentence:
                pattern = r"\s+".join(
                    re.escape(part) for part in re.split(r"\s+", sentence) if part
                )
                match = re.search(pattern, page_text) if pattern else None
                if match:
                    start, end = match.start(), match.end()
                elif sentence in page_text:
                    start = page_text.find(sentence)
                    end = start + len(sentence)
                else:
                    locatable = 0
                    reason = "该句未能在对应页原文中精确定位（可能因换行/空白差异）。"
            else:
                locatable = 0
                reason = "缺少对应页文本，无法定位。"
            conn.execute(
                "UPDATE evidence SET quote_hash=?, char_start=?, char_end=?,"
                " locatable=?, locatable_reason=? WHERE id=?",
                (quote_hash, start, end, locatable, reason, row["id"]),
            )

    def _migrate_field_encryption(self, conn):
        changed = False
        for table, columns in SENSITIVE_COLUMNS.items():
            rows = conn.execute(
                "SELECT id,%s FROM %s" % (",".join(columns), table)
            ).fetchall()
            for row in rows:
                updates = []
                values = []
                for column in columns:
                    value = row[column]
                    if isinstance(value, str) and value and not crypto.CryptoManager.is_encrypted_text(value):
                        updates.append("%s=?" % column)
                        values.append(self.crypto.encrypt_text(value))
                if updates:
                    values.append(row["id"])
                    conn.execute(
                        "UPDATE %s SET %s WHERE id=?" % (table, ", ".join(updates)),
                        values,
                    )
                    changed = True
        return changed

    def _migrate_pages_encryption(self, conn):
        rows = conn.execute(
            "SELECT id FROM papers WHERE pages_enc IS NULL"
        ).fetchall()
        changed = False
        for row in rows:
            paper_id = row["id"]
            pages = conn.execute(
                "SELECT page_no,text FROM pages WHERE paper_id=? ORDER BY page_no ASC",
                (paper_id,),
            ).fetchall()
            if not pages:
                continue
            payload = _json_dump([dict(p) for p in pages]).encode("utf-8")
            blob = self.crypto.encrypt_bytes(payload)
            conn.execute(
                "UPDATE papers SET pages_enc=? WHERE id=?", (sqlite3.Binary(blob), paper_id)
            )
            conn.execute("DELETE FROM pages WHERE paper_id=?", (paper_id,))
            changed = True
        return changed

    def _decrypt_project_row(self, row):
        project = dict(row)
        for key in ("name", "direction_json", "stale_reason", "analysis_json"):
            if key in project:
                project[key] = self.dec_text(project[key])
        return project

    def _decrypt_paper_row(self, row):
        paper = dict(row)
        paper.pop("pages_enc", None)
        for key in ("filename", "stored_name", "title", "authors", "venue", "doi",
                    "abstract", "title_norm", "metadata_json"):
            if key in paper:
                paper[key] = self.dec_text(paper[key])
        return paper

    def _decrypt_evidence_row(self, row):
        evidence = dict(row)
        for key in ("sentence", "cue", "keyword", "keywords_json",
                    "locatable_reason", "filename", "paper_title"):
            if key in evidence:
                evidence[key] = self.dec_text(evidence[key])
        return evidence

    def _decrypt_gap_row(self, row):
        gap = dict(row)
        for key in ("title", "keyword", "rationale", "possible_direction", "why",
                    "evidence_json", "paper_ids_json", "user_note"):
            if key in gap:
                gap[key] = self.dec_text(gap[key])
        return gap

    def _decrypt_topic_row(self, row):
        topic = dict(row)
        for key in ("title", "question", "method", "data", "feasibility", "risk",
                    "feasibility_data_json", "feasibility_method_json",
                    "feasibility_time_json", "feasibility_capability_json",
                    "risks_json", "angle", "evidence_ids_json"):
            if key in topic:
                topic[key] = self.dec_text(topic[key])
        return topic

    def _decrypt_argument_row(self, row):
        argument = dict(row)
        for key in ("fields_json", "edit_history_json"):
            if key in argument:
                argument[key] = self.dec_text(argument[key])
        return argument

    def _decrypt_outline_row(self, row):
        outline = dict(row)
        for key in ("sections_json", "payload_json", "stale_reason"):
            if key in outline:
                outline[key] = self.dec_text(outline[key])
        return outline

    # -- workspaces -------------------------------------------------------
    def create_workspace(self, token):
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO workspaces (token, created_at, last_seen)"
                " VALUES (?,?,?)",
                (token, ts, ts),
            )
            conn.commit()
        finally:
            conn.close()

    def ensure_workspace(self, token):
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO workspaces (token, created_at, last_seen)"
                " VALUES (?,?,?)",
                (token, ts, ts),
            )
            conn.execute("UPDATE workspaces SET last_seen=? WHERE token=?", (ts, token))
            conn.commit()
        finally:
            conn.close()

    def get_workspace(self, token):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM workspaces WHERE token=?", (token,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def touch_workspace(self, token):
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE workspaces SET last_seen=? WHERE token=?", (now_iso(), token)
            )
            conn.commit()
        finally:
            conn.close()

    def count_active_projects(self, token):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM projects WHERE token=? AND deleted_at IS NULL",
                (token,),
            ).fetchone()
            return int(row["n"])
        finally:
            conn.close()

    def workspace_project_ids(self, token):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT id FROM projects WHERE token=? AND deleted_at IS NULL",
                (token,),
            ).fetchall()
            return [row["id"] for row in rows]
        finally:
            conn.close()

    # -- projects ---------------------------------------------------------
    def create_project(self, token, name):
        pid = new_id("prj_")
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO projects (id,name,token,direction_json,status,stale_reason,"
                "analysis_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    pid, self.enc_text(name), token, self.dump_json({}), "empty", "",
                    self.dump_json({}), ts, ts,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return self.get_project_row(pid, token)

    def list_projects(self, token):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT p.*,"
                " (SELECT COUNT(*) FROM papers x WHERE x.project_id=p.id) AS paper_count,"
                " (SELECT COUNT(*) FROM gaps x WHERE x.project_id=p.id AND x.formal=1) AS formal_count,"
                " (SELECT COUNT(*) FROM evidence x WHERE x.project_id=p.id) AS evidence_count"
                " FROM projects p WHERE p.token=? AND p.deleted_at IS NULL"
                " ORDER BY p.updated_at DESC, p.created_at DESC",
                (token,),
            ).fetchall()
            result = []
            for row in rows:
                item = self._decrypt_project_row(row)
                item["direction"] = _json_load(item.pop("direction_json", "{}"), {})
                item["analysis"] = _json_load(item.pop("analysis_json", "{}"), {})
                result.append(item)
            return result
        finally:
            conn.close()

    def get_project_row(self, project_id, token=None):
        conn = self.connect()
        try:
            if token is None:
                row = conn.execute(
                    "SELECT * FROM projects WHERE id=? AND deleted_at IS NULL",
                    (project_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM projects WHERE id=? AND token=? AND deleted_at IS NULL",
                    (project_id, token),
                ).fetchone()
            return self._decrypt_project_row(row) if row else None
        finally:
            conn.close()

    def update_project(self, project_id, token, name=None, direction=None):
        updates = []
        values = []
        if name is not None:
            updates.append("name=?")
            values.append(self.enc_text(name))
        if direction is not None:
            updates.append("direction_json=?")
            values.append(self.dump_json(direction))
        if not updates:
            return self.get_project_row(project_id, token)
        updates.append("updated_at=?")
        values.append(now_iso())
        values.extend([project_id, token])
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE projects SET %s WHERE id=? AND token=? AND deleted_at IS NULL"
                % ", ".join(updates),
                values,
            )
            conn.commit()
        finally:
            conn.close()
        return self.get_project_row(project_id, token)

    def mark_project_status(self, project_id, status, stale_reason=None):
        conn = self.connect()
        try:
            if stale_reason is None:
                conn.execute(
                    "UPDATE projects SET status=?, updated_at=? WHERE id=?",
                    (status, now_iso(), project_id),
                )
            else:
                conn.execute(
                    "UPDATE projects SET status=?, stale_reason=?, updated_at=? WHERE id=?",
                    (status, self.enc_text(stale_reason), now_iso(), project_id),
                )
            conn.commit()
        finally:
            conn.close()

    def mark_project_stale(self, project_id, reason):
        self.mark_project_status(project_id, "needs_reanalysis", reason)

    def has_derived_results(self, project_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT (SELECT COUNT(*) FROM evidence WHERE project_id=?) AS ev,"
                " (SELECT COUNT(*) FROM gaps WHERE project_id=?) AS gaps,"
                " (SELECT COUNT(*) FROM topics WHERE project_id=?) AS topics,"
                " (SELECT COUNT(*) FROM arguments WHERE project_id=?) AS args,"
                " (SELECT COUNT(*) FROM outlines WHERE project_id=?) AS outs",
                (project_id, project_id, project_id, project_id, project_id),
            ).fetchone()
            return any(int(row[key] or 0) for key in ("ev", "gaps", "topics", "args", "outs"))
        finally:
            conn.close()

    def delete_project(self, project_id, token):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT id FROM projects WHERE id=? AND token=? AND deleted_at IS NULL",
                (project_id, token),
            ).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM projects WHERE id=? AND token=?", (project_id, token))
            conn.commit()
            return True
        finally:
            conn.close()

    # -- papers / pages ---------------------------------------------------
    def add_paper(self, project_id, filename, title, sha256, status="pending",
                  error=None, stored_name=None, path=None, page_count=0,
                  paper_id=None, authors="", year=None, venue="", doi="",
                  abstract="", source_type="pdf", size_bytes=0, metadata=None):
        paper_id = paper_id or new_id("paper_")
        title = title or os.path.splitext(filename or "")[0] or "未命名文献"
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO papers (id,project_id,filename,stored_name,title,authors,year,"
                "venue,doi,abstract,source_type,size_bytes,title_norm,metadata_json,path,"
                "page_count,status,error,sha256,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    paper_id, project_id, self.enc_text(filename),
                    self.enc_text(stored_name), self.enc_text(title),
                    self.enc_text((authors or "")[:1000]), _parse_year(year),
                    self.enc_text((venue or "")[:300]),
                    self.enc_text((doi or "")[:200]),
                    self.enc_text((abstract or "")[:5000]), source_type or "pdf",
                    int(size_bytes or 0), self.enc_text(normalize_title(title)),
                    self.dump_json(metadata or {}), path, int(page_count or 0), status,
                    error, sha256, now_iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return paper_id

    def update_paper_parse(self, paper_id, page_count, status, error=None):
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE papers SET page_count=?, status=?, error=? WHERE id=?",
                (page_count, status, error, paper_id),
            )
            conn.commit()
        finally:
            conn.close()

    def update_paper_metadata(self, paper_id, fields):
        allowed = {
            "title": 500, "authors": 1000, "venue": 300, "doi": 200, "abstract": 5000,
        }
        updates = []
        values = []
        for key, limit in allowed.items():
            if key in fields:
                value = fields.get(key)
                value = "" if value is None else str(value).strip()[:limit]
                updates.append("%s=?" % key)
                values.append(self.enc_text(value))
                if key == "title":
                    updates.append("title_norm=?")
                    values.append(self.enc_text(normalize_title(value)))
        if "year" in fields:
            updates.append("year=?")
            values.append(_parse_year(fields.get("year")))
        if not updates:
            return False
        values.append(paper_id)
        conn = self.connect()
        try:
            cur = conn.execute(
                "UPDATE papers SET %s WHERE id=?" % ", ".join(updates), values
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def merge_paper_metadata(self, paper_id, incoming):
        """Fill only empty metadata fields on an existing paper (never overwrite)."""
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM papers WHERE id=?", (paper_id,)
            ).fetchone()
            if not row:
                return False
            paper = self._decrypt_paper_row(row)
            fields = {}
            for key in ("authors", "venue", "doi", "abstract", "title"):
                if not (paper.get(key) or "").strip() and (incoming.get(key) or "").strip():
                    fields[key] = incoming[key]
            if paper.get("year") in (None, "") and incoming.get("year"):
                fields["year"] = incoming["year"]
            if fields:
                self.update_paper_metadata(paper_id, fields)
            return True
        finally:
            conn.close()

    def upgrade_metadata_paper(self, paper_id, path, filename, stored_name,
                               page_count, size_bytes, sha256, pages, metadata,
                               title=None):
        """Turn a metadata-only entry into a full-text paper after a merge."""
        ts = now_iso()
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT title FROM papers WHERE id=?", (paper_id,)
            ).fetchone()
            if not row:
                return False
            title = title or self.dec_text(row["title"])
            conn.execute(
                "UPDATE papers SET path=?, filename=?, stored_name=?, page_count=?,"
                " size_bytes=?, sha256=?, status='parsed', error=NULL, source_type='pdf',"
                " title=?, title_norm=?, metadata_json=? WHERE id=?",
                (
                    path, self.enc_text(filename), self.enc_text(stored_name),
                    int(page_count or 0), int(size_bytes or 0), sha256,
                    self.enc_text(title), self.enc_text(normalize_title(title)),
                    self.dump_json(metadata or {}), paper_id,
                ),
            )
            self._write_pages_conn(conn, paper_id, pages)
            conn.execute("UPDATE projects SET updated_at=? WHERE id=("
                         "SELECT project_id FROM papers WHERE id=?)", (ts, paper_id))
            conn.commit()
            return True
        finally:
            conn.close()

    def _write_pages_conn(self, conn, paper_id, pages):
        payload = _json_dump(
            [{"page_no": int(p["page_no"]), "text": p.get("text") or ""} for p in pages]
        ).encode("utf-8")
        blob = self.crypto.encrypt_bytes(payload)
        conn.execute(
            "UPDATE papers SET pages_enc=?, page_count=? WHERE id=?",
            (sqlite3.Binary(blob), len(pages), paper_id),
        )
        conn.execute("DELETE FROM pages WHERE paper_id=?", (paper_id,))

    def save_pages(self, paper_id, pages):
        conn = self.connect()
        try:
            self._write_pages_conn(conn, paper_id, pages)
            conn.commit()
        finally:
            conn.close()

    def list_papers(self, project_id):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM papers WHERE project_id=? ORDER BY created_at ASC, id ASC",
                (project_id,),
            ).fetchall()
            return [self._decrypt_paper_row(r) for r in rows]
        finally:
            conn.close()

    def get_paper(self, project_id, paper_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM papers WHERE id=? AND project_id=?",
                (paper_id, project_id),
            ).fetchone()
            return self._decrypt_paper_row(row) if row else None
        finally:
            conn.close()

    def get_pages(self, paper_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT pages_enc FROM papers WHERE id=?", (paper_id,)
            ).fetchone()
            if row and row["pages_enc"]:
                try:
                    raw = self.crypto.decrypt_bytes(bytes(row["pages_enc"]))
                    pages = json.loads(raw.decode("utf-8"))
                    if isinstance(pages, list):
                        return [
                            {"page_no": int(p.get("page_no", 0)),
                             "text": p.get("text") or ""}
                            for p in pages
                        ]
                    raise ValueError("pages payload is not a list")
                except crypto.CryptoError:
                    raise
                except (ValueError, UnicodeDecodeError):
                    raise crypto.CryptoError(
                        "decryption_failed",
                        "逐页文本密文解析失败，数据可能已损坏。请恢复备份或重新上传该文献；"
                        "不会回退为明文读取。",
                    )
            rows = conn.execute(
                "SELECT page_no,text FROM pages WHERE paper_id=? ORDER BY page_no ASC",
                (paper_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def find_paper_by_hash(self, project_id, sha256):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM papers WHERE project_id=? AND sha256=?",
                (project_id, sha256),
            ).fetchone()
            return self._decrypt_paper_row(row) if row else None
        finally:
            conn.close()

    def find_paper_by_doi(self, project_id, doi):
        doi_norm = (doi or "").strip().lower()
        if not doi_norm:
            return None
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM papers WHERE project_id=? ORDER BY created_at ASC, id ASC",
                (project_id,),
            ).fetchall()
            for row in rows:
                paper = self._decrypt_paper_row(row)
                if (paper.get("doi") or "").strip().lower() == doi_norm:
                    return paper
            return None
        finally:
            conn.close()

    def project_usage(self, project_id):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT size_bytes, path, page_count FROM papers WHERE project_id=?",
                (project_id,),
            ).fetchall()
        finally:
            conn.close()
        size = 0
        pages = 0
        for row in rows:
            pages += int(row["page_count"] or 0)
            bytes_value = int(row["size_bytes"] or 0)
            if not bytes_value and row["path"]:
                try:
                    bytes_value = os.path.getsize(row["path"])
                except OSError:
                    bytes_value = 0
            size += bytes_value
        return {"size_bytes": size, "page_count": pages}

    def delete_paper(self, project_id, paper_id):
        """Delete a paper and its evidence while preserving other results.

        Returns a dict with counts and metadata used by the API deletion receipt.
        """
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM papers WHERE id=? AND project_id=?", (paper_id, project_id)
            ).fetchone()
            if not row:
                return None
            paper = self._decrypt_paper_row(row)
            project_row = conn.execute(
                "SELECT analysis_json FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            had_analysis = bool(self.load_json(
                project_row["analysis_json"] if project_row else "", {}
            ))
            evidence_count = conn.execute(
                "SELECT COUNT(*) AS n FROM evidence WHERE paper_id=?", (paper_id,)
            ).fetchone()["n"]
            removed_parsed = paper.get("status") == "parsed"
            conn.execute("DELETE FROM papers WHERE id=? AND project_id=?", (paper_id, project_id))

            valid_rows = conn.execute(
                "SELECT id, paper_id FROM evidence WHERE project_id=?", (project_id,)
            ).fetchall()
            valid_ids = {r["id"] for r in valid_rows}
            paper_ids = {r["paper_id"] for r in valid_rows}
            gap_rows = conn.execute(
                "SELECT id, evidence_json, paper_ids_json, selected FROM gaps"
                " WHERE project_id=?", (project_id,)
            ).fetchall()
            for gap in gap_rows:
                old_ids = self.load_json(gap["evidence_json"], [])
                kept = [eid for eid in old_ids if eid in valid_ids]
                if not kept:
                    conn.execute("DELETE FROM topics WHERE project_id=? AND gap_id=?",
                                 (project_id, gap["id"]))
                    conn.execute("DELETE FROM arguments WHERE project_id=? AND gap_id=?",
                                 (project_id, gap["id"]))
                    conn.execute("DELETE FROM gaps WHERE id=?", (gap["id"],))
                    continue
                kept_papers = []
                for eid in kept:
                    ev = next((r for r in valid_rows if r["id"] == eid), None)
                    if ev and ev["paper_id"] not in kept_papers:
                        kept_papers.append(ev["paper_id"])
                formal = 1 if len(kept_papers) >= 2 else 0
                conn.execute(
                    "UPDATE gaps SET evidence_json=?, paper_ids_json=?, evidence_count=?,"
                    " cross_papers=?, formal=?, top5=CASE WHEN ?=1 THEN top5 ELSE 0 END,"
                    " selected=CASE WHEN ?=1 THEN selected ELSE 0 END WHERE id=?",
                    (
                        self.dump_json(kept), self.dump_json(kept_papers), len(kept),
                        len(kept_papers), formal, formal, formal, gap["id"],
                    ),
                )
                if not formal:
                    conn.execute("DELETE FROM topics WHERE project_id=? AND gap_id=?",
                                 (project_id, gap["id"]))
                    conn.execute("DELETE FROM arguments WHERE project_id=? AND gap_id=?",
                                 (project_id, gap["id"]))
            topic_rows = conn.execute(
                "SELECT id, evidence_ids_json FROM topics WHERE project_id=?", (project_id,)
            ).fetchall()
            for topic in topic_rows:
                ids = self.load_json(topic["evidence_ids_json"], [])
                kept = [eid for eid in ids if eid in valid_ids]
                conn.execute(
                    "UPDATE topics SET evidence_ids_json=? WHERE id=?",
                    (self.dump_json(kept), topic["id"]),
                )
            argument_rows = conn.execute(
                "SELECT id, fields_json FROM arguments WHERE project_id=?", (project_id,)
            ).fetchall()
            for argument in argument_rows:
                fields = self.load_json(argument["fields_json"], {})
                refs = fields.get("references")
                if isinstance(refs, list):
                    fields["references"] = [
                        ref for ref in refs
                        if not isinstance(ref, dict) or ref.get("paper_id") in paper_ids
                    ]
                    conn.execute(
                        "UPDATE arguments SET fields_json=? WHERE id=?",
                        (self.dump_json(fields), argument["id"]),
                    )
            outline_rows = conn.execute(
                "SELECT id, sections_json, payload_json FROM outlines WHERE project_id=?",
                (project_id,),
            ).fetchall()
            for outline in outline_rows:
                sections = self.load_json(outline["sections_json"], [])
                filtered = []
                removed_any = False
                for section in sections:
                    old_ids = section.get("evidence_ids") or []
                    kept = [eid for eid in old_ids if eid in valid_ids]
                    if len(kept) != len(old_ids):
                        removed_any = True
                    section = dict(section)
                    section["evidence_ids"] = kept
                    filtered.append(section)
                payload = self.load_json(outline["payload_json"], {})
                payload["sections"] = filtered
                conn.execute(
                    "UPDATE outlines SET sections_json=?, payload_json=?, stale=?,"
                    " stale_reason=? WHERE id=?",
                    (
                        self.dump_json(filtered), self.dump_json(payload),
                        1 if removed_any else 0,
                        self.enc_text("文献已删除，部分证据已失效" if removed_any else ""),
                        outline["id"],
                    ),
                )

            if removed_parsed and (had_analysis or valid_ids or evidence_count):
                conn.execute(
                    "UPDATE projects SET status='needs_reanalysis', stale_reason=?,"
                    " updated_at=? WHERE id=?",
                    (self.enc_text(
                        "文献已变更，结果待重算：已删除《%s》"
                        % (paper.get("filename") or paper.get("title") or "未命名")
                    ), now_iso(), project_id),
                )
            else:
                remaining = conn.execute(
                    "SELECT COUNT(*) AS n FROM papers WHERE project_id=? AND status='parsed'",
                    (project_id,),
                ).fetchone()["n"]
                status = None
                if not remaining:
                    status = "empty"
                elif removed_parsed:
                    status = "papers_ready"
                if status:
                    conn.execute(
                        "UPDATE projects SET status=?, updated_at=? WHERE id=?",
                        (status, now_iso(), project_id),
                    )
                else:
                    conn.execute(
                        "UPDATE projects SET updated_at=? WHERE id=?", (now_iso(), project_id)
                    )
            conn.commit()
            return {
                "paper_id": paper_id,
                "filename": paper.get("filename") or "",
                "was_parsed": removed_parsed,
                "deleted_evidence": int(evidence_count or 0),
            }
        finally:
            conn.close()

    # -- analysis ---------------------------------------------------------
    def save_analysis(self, project_id, evidence_rows, gaps, analysis_meta):
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute("DELETE FROM evidence WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM outlines WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM arguments WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM topics WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM gaps WHERE project_id=?", (project_id,))
            for ev in evidence_rows:
                conn.execute(
                    "INSERT INTO evidence (id,project_id,paper_id,page_no,sentence,cue,"
                    "gap_type,strength,keyword,keywords_json,author_stated,char_start,"
                    "char_end,quote_hash,locatable,locatable_reason,created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ev["id"], project_id, ev["paper_id"], ev["page_no"],
                        self.enc_text(ev["sentence"]), self.enc_text(ev["cue"]),
                        ev["gap_type"], ev["strength"],
                        self.enc_text(ev.get("keyword")),
                        self.dump_json(ev.get("keywords") or []),
                        1 if ev.get("author_stated") else 0,
                        ev.get("char_start"), ev.get("char_end"),
                        ev.get("quote_hash"),
                        1 if ev.get("locatable", True) else 0,
                        self.enc_text(ev.get("locatable_reason") or ""), ts,
                    ),
                )
            for gap in gaps:
                conn.execute(
                    "INSERT INTO gaps (id,project_id,title,keyword,type,confidence,strength,rationale,"
                    "possible_direction,formal,author_stated,cross_papers,why,evidence_json,paper_ids_json,"
                    "evidence_count,rank,top5,selected,user_note,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        gap["id"], project_id, self.enc_text(gap["title"]),
                        self.enc_text(gap["keyword"]), gap["type"],
                        gap["confidence"], gap["strength"],
                        self.enc_text(gap["rationale"]),
                        self.enc_text(gap["possible_direction"]),
                        1 if gap["formal"] else 0,
                        1 if gap.get("author_stated") else 0, gap["cross_papers"],
                        self.enc_text(gap["why"]), self.dump_json(gap["evidence_ids"]),
                        self.dump_json(gap.get("paper_ids") or []), gap["evidence_count"],
                        gap.get("rank"), 1 if gap.get("top5") else 0, 0, "", ts,
                    ),
                )
            conn.execute(
                "UPDATE projects SET status=?, stale_reason='', analysis_json=?, updated_at=?"
                " WHERE id=?",
                (analysis_meta.get("status", "analyzed"), self.dump_json(analysis_meta),
                 ts, project_id),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def set_analysis_json(self, project_id, analysis_meta):
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE projects SET analysis_json=?, updated_at=? WHERE id=?",
                (self.dump_json(analysis_meta), now_iso(), project_id),
            )
            conn.commit()
        finally:
            conn.close()

    def project_counts(self, project_id):
        conn = self.connect()
        try:
            counts = {}
            for table in ("papers", "evidence", "gaps", "topics", "arguments", "outlines"):
                counts[table] = int(conn.execute(
                    "SELECT COUNT(*) AS n FROM %s WHERE project_id=?" % table,
                    (project_id,),
                ).fetchone()["n"])
            counts["pages"] = int(conn.execute(
                "SELECT COALESCE(SUM(page_count),0) AS n FROM papers WHERE project_id=?",
                (project_id,),
            ).fetchone()["n"])
            return counts
        finally:
            conn.close()

    def load_evidence(self, project_id):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT e.*, p.filename, p.title AS paper_title, p.page_count,"
                " p.source_type "
                "FROM evidence e JOIN papers p ON p.id=e.paper_id "
                "WHERE e.project_id=? ORDER BY p.created_at ASC, p.id ASC, e.page_no ASC, e.id ASC",
                (project_id,),
            ).fetchall()
            result = []
            for row in rows:
                ev = self._decrypt_evidence_row(row)
                ev["keywords"] = _json_load(ev.pop("keywords_json", "[]"), [])
                ev["author_stated"] = bool(ev.get("author_stated"))
                ev["locatable"] = bool(ev.get("locatable", 1))
                result.append(ev)
            return result
        finally:
            conn.close()

    def load_gaps(self, project_id):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM gaps WHERE project_id=? ORDER BY formal DESC,"
                " CASE WHEN rank IS NULL THEN 9999 ELSE rank END ASC,"
                " evidence_count DESC, id ASC",
                (project_id,),
            ).fetchall()
            result = []
            for row in rows:
                gap = self._decrypt_gap_row(row)
                gap["formal"] = bool(gap["formal"])
                gap["author_stated"] = bool(gap["author_stated"])
                gap["top5"] = bool(gap["top5"])
                gap["selected"] = bool(gap["selected"])
                gap["evidence_ids"] = _json_load(gap.pop("evidence_json", "[]"), [])
                gap["paper_ids"] = _json_load(gap.pop("paper_ids_json", "[]"), [])
                result.append(gap)
            # Titles are encrypted; the old SQL title sort is replaced by a
            # deterministic Python sort after decryption.
            result.sort(key=lambda g: (
                0 if g["formal"] else 1,
                g["rank"] if g.get("rank") is not None else 9999,
                -int(g.get("evidence_count") or 0),
                g.get("title") or "",
            ))
            return result
        finally:
            conn.close()

    def get_gap(self, project_id, gap_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM gaps WHERE project_id=? AND id=?", (project_id, gap_id)
            ).fetchone()
            if not row:
                return None
            gap = self._decrypt_gap_row(row)
            gap["formal"] = bool(gap["formal"])
            gap["author_stated"] = bool(gap["author_stated"])
            gap["top5"] = bool(gap["top5"])
            gap["selected"] = bool(gap["selected"])
            gap["evidence_ids"] = _json_load(gap.pop("evidence_json", "[]"), [])
            gap["paper_ids"] = _json_load(gap.pop("paper_ids_json", "[]"), [])
            return gap
        finally:
            conn.close()

    def restore_gap_state(self, project_id, state):
        """Apply preserved selected/user_note flags to gaps of a fresh analysis."""
        if not state:
            return 0
        conn = self.connect()
        try:
            applied = 0
            for gap_id, flags in state.items():
                conn.execute(
                    "UPDATE gaps SET selected=?, user_note=? WHERE project_id=? AND id=?",
                    (1 if flags.get("selected") else 0,
                     self.enc_text(flags.get("user_note") or ""),
                     project_id, gap_id),
                )
                applied += 1
            conn.commit()
            return applied
        finally:
            conn.close()

    # -- selections / topics ---------------------------------------------
    def update_gap(self, project_id, gap_id, selected=None, note=None):
        updates = []
        values = []
        if selected is not None:
            updates.append("selected=?")
            values.append(1 if selected else 0)
        if note is not None:
            updates.append("user_note=?")
            values.append(self.enc_text(note))
        if not updates:
            return False
        values.extend([project_id, gap_id])
        conn = self.connect()
        try:
            cur = conn.execute(
                "UPDATE gaps SET %s WHERE project_id=? AND id=?" % ", ".join(updates),
                values,
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def _topic_values(self, topic, project_id, selected, ts):
        return (
            topic["id"], project_id, topic["gap_id"],
            self.enc_text(topic["title"]), self.enc_text(topic["question"]),
            self.enc_text(topic["method"]), self.enc_text(topic["data"]),
            self.enc_text(topic["feasibility"]), self.enc_text(topic["risk"]),
            topic.get("feasibility_level"), topic.get("risk_level"),
            self.dump_json(topic.get("feasibility_matrix", {}).get("data") or {}),
            self.dump_json(topic.get("feasibility_matrix", {}).get("method") or {}),
            self.dump_json(topic.get("feasibility_matrix", {}).get("time") or {}),
            self.dump_json(topic.get("feasibility_matrix", {}).get("capability") or {}),
            self.dump_json(topic.get("risk_matrix") or {}),
            self.enc_text(topic.get("angle")),
            self.dump_json(topic.get("evidence_ids") or []),
            selected, ts,
        )

    TOPIC_INSERT_SQL = (
        "INSERT INTO topics (id,project_id,gap_id,title,question,method,data,feasibility,"
        "risk,feasibility_level,risk_level,feasibility_data_json,feasibility_method_json,"
        "feasibility_time_json,feasibility_capability_json,risks_json,angle,"
        "evidence_ids_json,selected,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )

    def replace_topics(self, project_id, topics, selected_gap_ids):
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute("DELETE FROM outlines WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM arguments WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM topics WHERE project_id=?", (project_id,))
            conn.execute("UPDATE gaps SET selected=0 WHERE project_id=?", (project_id,))
            for gid in selected_gap_ids:
                conn.execute(
                    "UPDATE gaps SET selected=1 WHERE project_id=? AND id=?",
                    (project_id, gid),
                )
            for topic in topics:
                conn.execute(
                    self.TOPIC_INSERT_SQL,
                    self._topic_values(topic, project_id, 0, ts),
                )
            conn.execute(
                "UPDATE projects SET status='topics_ready', updated_at=? WHERE id=?",
                (ts, project_id),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save_preserved_topics(self, project_id, topics):
        """Insert topics after a re-analysis without deleting gaps/arguments."""
        if not topics:
            return 0
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute("DELETE FROM topics WHERE project_id=?", (project_id,))
            for topic in topics:
                conn.execute(
                    self.TOPIC_INSERT_SQL,
                    self._topic_values(topic, project_id, 0, ts),
                )
            conn.commit()
            return len(topics)
        finally:
            conn.close()

    def _row_to_topic(self, row):
        topic = self._decrypt_topic_row(row)
        topic["selected"] = bool(topic["selected"])
        topic["evidence_ids"] = _json_load(topic.pop("evidence_ids_json", "[]"), [])
        return topic

    def _matrix_from_row(self, topic, prefix, dimensions):
        matrix = {}
        for dim in dimensions:
            raw = topic.get("%s%s_json" % (prefix, dim))
            value = _json_load(raw, {}) if isinstance(raw, str) else (raw or {})
            matrix[dim] = value if isinstance(value, dict) else {}
        return matrix

    def _decorate_topic(self, topic):
        matrix = self._matrix_from_row(topic, "feasibility_", FEASIBILITY_DIMENSIONS)
        raw_risks = topic.get("risks_json")
        risks = _json_load(raw_risks, {}) if isinstance(raw_risks, str) else (raw_risks or {})
        if not isinstance(risks, dict):
            risks = {}
        fallback_level = topic.get("feasibility_level") or "中"
        fallback_note = topic.get("feasibility") or ""
        level_map = {"高": "high", "中": "medium", "低": "low"}
        for dim in FEASIBILITY_DIMENSIONS:
            if not matrix.get(dim):
                matrix[dim] = {
                    "level": level_map.get(fallback_level, "medium"),
                    "note": fallback_note or "旧版本数据：仅有综合可行性等级。",
                    "legacy": True,
                }
        if not risks:
            risk_level = topic.get("risk_level") or "中"
            note = topic.get("risk") or ""
            for dim in RISK_DIMENSIONS:
                risks[dim] = {
                    "level": level_map.get(risk_level, "medium"),
                    "note": note or "旧版本数据：仅有综合风险等级。",
                    "legacy": True,
                }
        topic["feasibility_matrix"] = matrix
        topic["risk_matrix"] = risks
        topic.pop("feasibility_data_json", None)
        topic.pop("feasibility_method_json", None)
        topic.pop("feasibility_time_json", None)
        topic.pop("feasibility_capability_json", None)
        topic.pop("risks_json", None)
        return topic

    def load_topics(self, project_id):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM topics WHERE project_id=? ORDER BY gap_id ASC, created_at ASC, id ASC",
                (project_id,),
            ).fetchall()
            return [self._decorate_topic(self._row_to_topic(row)) for row in rows]
        finally:
            conn.close()

    def get_topic(self, project_id, topic_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM topics WHERE project_id=? AND id=?", (project_id, topic_id)
            ).fetchone()
            if not row:
                return None
            return self._decorate_topic(self._row_to_topic(row))
        finally:
            conn.close()

    def _mark_outline_stale(self, conn, project_id, reason):
        conn.execute(
            "UPDATE outlines SET stale=1, stale_reason=?, updated_at=? WHERE project_id=?",
            (self.enc_text(reason), now_iso(), project_id),
        )

    def save_argument(self, project_id, topic_id, gap_id, fields, edited=False):
        ts = now_iso()
        conn = self.connect()
        try:
            existing = conn.execute(
                "SELECT id FROM arguments WHERE project_id=?", (project_id,)
            ).fetchone()
            if existing:
                arg_id = existing["id"]
                conn.execute(
                    "UPDATE arguments SET topic_id=?, gap_id=?, fields_json=?, edited=?,"
                    " edited_at=?, edit_history_json=?, updated_at=? WHERE id=?",
                    (
                        topic_id, gap_id, self.dump_json(fields), 1 if edited else 0,
                        ts if edited else None, self.dump_json([]), ts, arg_id,
                    ),
                )
            else:
                arg_id = new_id("arg_")
                conn.execute(
                    "INSERT INTO arguments (id,project_id,topic_id,gap_id,fields_json,edited,"
                    "edited_at,edit_history_json,created_at,updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (arg_id, project_id, topic_id, gap_id, self.dump_json(fields),
                     1 if edited else 0, ts if edited else None, self.dump_json([]),
                     ts, ts),
                )
            self._mark_outline_stale(conn, project_id, OUTLINE_STALE_REASON_ARGUMENT)
            conn.execute("UPDATE topics SET selected=0 WHERE project_id=?", (project_id,))
            conn.execute(
                "UPDATE topics SET selected=1 WHERE project_id=? AND id=?",
                (project_id, topic_id),
            )
            conn.execute(
                "UPDATE projects SET status='argument_ready', updated_at=? WHERE id=?",
                (ts, project_id),
            )
            conn.commit()
            return arg_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save_preserved_argument(self, project_id, argument):
        """Restore an edited argument card after re-analysis."""
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute("DELETE FROM arguments WHERE project_id=?", (project_id,))
            arg_id = argument.get("id") or new_id("arg_")
            conn.execute(
                "INSERT INTO arguments (id,project_id,topic_id,gap_id,fields_json,edited,"
                "edited_at,edit_history_json,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    arg_id, project_id, argument["topic_id"], argument.get("gap_id"),
                    self.dump_json(argument.get("fields") or {}),
                    1 if argument.get("edited") else 0,
                    argument.get("edited_at"),
                    self.dump_json(argument.get("edit_history") or []),
                    argument.get("created_at") or ts, ts,
                ),
            )
            conn.execute("UPDATE topics SET selected=0 WHERE project_id=?", (project_id,))
            conn.execute(
                "UPDATE topics SET selected=1 WHERE project_id=? AND id=?",
                (project_id, argument["topic_id"]),
            )
            conn.commit()
            return arg_id
        finally:
            conn.close()

    def update_argument_fields(self, project_id, fields):
        ts = now_iso()
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT id,fields_json,edit_history_json FROM arguments WHERE project_id=?",
                (project_id,),
            ).fetchone()
            if not row:
                return False
            old_fields = self.load_json(row["fields_json"], {})
            changed = [
                key for key in ARGUMENT_EDITABLE_FIELDS
                if key in fields and old_fields.get(key) != fields.get(key)
            ]
            if not changed:
                return True
            history = self.load_json(row["edit_history_json"], [])
            if not isinstance(history, list):
                history = []
            history.append({"at": ts, "action": "edit", "fields": changed})
            history = history[-MAX_EDIT_HISTORY:]
            conn.execute(
                "UPDATE arguments SET fields_json=?, edited=1, edited_at=?,"
                " edit_history_json=?, updated_at=? WHERE id=?",
                (self.dump_json(fields), ts, self.dump_json(history), ts, row["id"]),
            )
            self._mark_outline_stale(conn, project_id, OUTLINE_STALE_REASON_ARGUMENT)
            conn.execute(
                "UPDATE projects SET status='argument_ready', updated_at=? WHERE id=?",
                (ts, project_id),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def load_argument(self, project_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM arguments WHERE project_id=? ORDER BY created_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if not row:
                return None
            arg = self._decrypt_argument_row(row)
            fields = _json_load(arg.pop("fields_json", "{}"), {})
            history = _json_load(arg.pop("edit_history_json", "[]"), [])
            for meta_key in ("edited", "edited_at", "edit_history"):
                fields.pop(meta_key, None)
            arg.update(fields)
            arg["edited"] = bool(arg["edited"])
            arg["edited_at"] = arg.get("edited_at") or None
            arg["edit_history"] = history if isinstance(history, list) else []
            return arg
        finally:
            conn.close()

    def save_outline(self, project_id, payload, stale=False, stale_reason=""):
        ts = now_iso()
        conn = self.connect()
        try:
            outline_id = new_id("outline_")
            conn.execute("DELETE FROM outlines WHERE project_id=?", (project_id,))
            conn.execute(
                "INSERT INTO outlines (id,project_id,sections_json,payload_json,"
                "stale,stale_reason,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (
                    outline_id, project_id,
                    self.dump_json(payload.get("sections") or []),
                    self.dump_json(payload), 1 if stale else 0,
                    self.enc_text(stale_reason or ""), ts, ts,
                ),
            )
            conn.execute(
                "UPDATE projects SET status='outline_ready', updated_at=? WHERE id=?",
                (ts, project_id),
            )
            conn.commit()
            return outline_id
        finally:
            conn.close()

    def save_preserved_outline(self, project_id, payload, stale, stale_reason):
        ts = now_iso()
        conn = self.connect()
        try:
            conn.execute("DELETE FROM outlines WHERE project_id=?", (project_id,))
            conn.execute(
                "INSERT INTO outlines (id,project_id,sections_json,payload_json,"
                "stale,stale_reason,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (
                    new_id("outline_"), project_id,
                    self.dump_json(payload.get("sections") or []),
                    self.dump_json(payload), 1 if stale else 0,
                    self.enc_text(stale_reason or ""), ts, ts,
                ),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def update_outline_sections(self, project_id, sections):
        """Persist user-edited outline sections.

        Editing does not clear a stale flag: only regenerating the outline
        re-bases it on the current argument. This keeps the "待重算" signal
        honest while preserving the user's section edits.
        """
        ts = now_iso()
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT id,payload_json FROM outlines WHERE project_id=? ORDER BY created_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if not row:
                return False
            payload = self.load_json(row["payload_json"], {})
            payload["sections"] = sections
            payload["edited"] = True
            payload["edited_at"] = ts
            conn.execute(
                "UPDATE outlines SET sections_json=?, payload_json=?, updated_at=? WHERE id=?",
                (self.dump_json(sections), self.dump_json(payload), ts, row["id"]),
            )
            conn.execute(
                "UPDATE projects SET status='outline_ready', updated_at=? WHERE id=?",
                (ts, project_id),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def load_outline(self, project_id):
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM outlines WHERE project_id=? ORDER BY created_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if not row:
                return None
            row = self._decrypt_outline_row(row)
            payload = _json_load(row["payload_json"], {})
            payload["sections"] = _json_load(row["sections_json"], [])
            payload["id"] = row["id"]
            payload["created_at"] = row["created_at"]
            payload["updated_at"] = row["updated_at"]
            payload["stale"] = bool(row["stale"])
            payload["stale_reason"] = row["stale_reason"] or ""
            return payload
        finally:
            conn.close()

    # -- deletion ---------------------------------------------------------
    def delete_analysis(self, project_id):
        conn = self.connect()
        try:
            counts = {}
            for table in ("evidence", "gaps", "topics", "arguments", "outlines"):
                counts[table] = int(conn.execute(
                    "SELECT COUNT(*) AS n FROM %s WHERE project_id=?" % table,
                    (project_id,),
                ).fetchone()["n"])
            conn.execute("DELETE FROM outlines WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM arguments WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM topics WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM gaps WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM evidence WHERE project_id=?", (project_id,))
            conn.execute(
                "UPDATE projects SET status='papers_ready', stale_reason='',"
                " analysis_json=?, updated_at=? WHERE id=?",
                (self.dump_json({}), now_iso(), project_id),
            )
            conn.commit()
            return counts
        finally:
            conn.close()

    def delete_workspace_projects(self, token):
        project_ids = self.workspace_project_ids(token)
        counts = {
            "projects": 0, "papers": 0, "pages": 0, "evidence": 0,
            "gaps": 0, "topics": 0, "arguments": 0, "outlines": 0,
        }
        conn = self.connect()
        try:
            for pid in project_ids:
                for table in ("papers", "pages", "evidence", "gaps", "topics",
                              "arguments", "outlines"):
                    if table == "pages":
                        value = conn.execute(
                            "SELECT COALESCE(SUM(page_count),0) AS n FROM papers"
                            " WHERE project_id=?", (pid,)
                        ).fetchone()["n"]
                    else:
                        value = conn.execute(
                            "SELECT COUNT(*) AS n FROM %s WHERE project_id=?" % table,
                            (pid,),
                        ).fetchone()["n"]
                    counts[table] += int(value or 0)
                conn.execute("DELETE FROM projects WHERE id=?", (pid,))
                counts["projects"] += 1
            conn.commit()
        finally:
            conn.close()
        return {"project_ids": project_ids, "counts": counts}

    # -- one-time PDF migration -------------------------------------------
    def _remove_partial_ciphertext(self, path):
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _walk_error(_exc):
        # os.walk ignores permission errors by default; a migration must not
        # silently leave plaintext files behind because a subtree is unreadable.
        raise crypto.CryptoError("migration_failed", MIGRATION_FAILED_MESSAGE)

    def migrate_pdf_files(self):
        """Encrypt legacy plaintext PDFs to ``.pdf.enc`` and update DB paths.

        Any crypto failure is surfaced as ``migration_failed``.  The original
        plaintext file is kept and the server must abort startup instead of
        serving plaintext.
        """
        files_root = os.path.join(self.data_dir, "files")
        report = {"migrated": 0, "plaintext_removed": 0, "parts_removed": 0}
        if not os.path.isdir(files_root):
            return report
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT id,path FROM papers WHERE path IS NOT NULL AND path != ''"
            ).fetchall()
            for row in rows:
                old_path = row["path"]
                if not isinstance(old_path, str) or not old_path:
                    continue
                if old_path.endswith(".pdf.enc"):
                    continue
                if not old_path.lower().endswith(".pdf") or not os.path.isfile(old_path):
                    continue
                enc_path = old_path + ".enc"
                try:
                    self.crypto.encrypt_file(old_path, enc_path)
                    self.crypto.decrypt_file(enc_path)
                except crypto.CryptoError:
                    self._remove_partial_ciphertext(enc_path)
                    raise crypto.CryptoError(
                        "migration_failed", MIGRATION_FAILED_MESSAGE
                    )
                try:
                    conn.execute(
                        "UPDATE papers SET path=? WHERE id=?", (enc_path, row["id"])
                    )
                    conn.commit()
                except sqlite3.Error:
                    self._remove_partial_ciphertext(enc_path)
                    raise crypto.CryptoError(
                        "migration_failed", MIGRATION_FAILED_MESSAGE
                    )
                try:
                    os.remove(old_path)
                    report["plaintext_removed"] += 1
                except OSError:
                    raise crypto.CryptoError(
                        "migration_failed", MIGRATION_FAILED_MESSAGE
                    )
                report["migrated"] += 1
        finally:
            conn.close()

        # Cover orphan files not referenced by a DB row and stale upload parts.
        for dirpath, _dirnames, filenames in os.walk(
            files_root, onerror=self._walk_error
        ):
            for name in filenames:
                path = os.path.join(dirpath, name)
                if name.startswith(".tmp-") or name.endswith(".part"):
                    try:
                        os.remove(path)
                        report["parts_removed"] += 1
                    except OSError:
                        raise crypto.CryptoError(
                            "migration_failed", MIGRATION_FAILED_MESSAGE
                        )
                    continue
                if not name.lower().endswith(".pdf"):
                    continue
                enc_path = path + ".enc"
                if not os.path.isfile(enc_path):
                    try:
                        self.crypto.encrypt_file(path, enc_path)
                    except crypto.CryptoError:
                        self._remove_partial_ciphertext(enc_path)
                        raise crypto.CryptoError(
                            "migration_failed", MIGRATION_FAILED_MESSAGE
                        )
                    report["migrated"] += 1
                else:
                    try:
                        self.crypto.decrypt_file(enc_path)
                    except crypto.CryptoError:
                        raise crypto.CryptoError(
                            "migration_failed", MIGRATION_FAILED_MESSAGE
                        )
                try:
                    os.remove(path)
                    report["plaintext_removed"] += 1
                except OSError:
                    raise crypto.CryptoError(
                        "migration_failed", MIGRATION_FAILED_MESSAGE
                    )
        for dirpath, _dirnames, filenames in os.walk(
            files_root, onerror=self._walk_error
        ):
            for name in filenames:
                if name.lower().endswith(".pdf"):
                    raise crypto.CryptoError(
                        "migration_failed", MIGRATION_FAILED_MESSAGE
                    )
        return report

    # -- assembly ---------------------------------------------------------
    def project_payload(self, project_id, token):
        row = self.get_project_row(project_id, token)
        if not row:
            return None
        project = dict(row)
        project["direction"] = _json_load(project.pop("direction_json", "{}"), {})
        project["analysis"] = _json_load(project.pop("analysis_json", "{}"), {})
        project["stale_reason"] = project.get("stale_reason") or ""
        project["papers"] = self.list_papers(project_id)
        for paper in project["papers"]:
            paper["has_file"] = bool(
                paper.get("path") and os.path.isfile(paper["path"])
            )
            paper.pop("path", None)
            paper.pop("stored_name", None)
        evidence = self.load_evidence(project_id)
        project["evidence"] = evidence
        evidence_by_id = {e["id"]: e for e in evidence}
        gaps = self.load_gaps(project_id)
        for gap in gaps:
            gap["evidence"] = [
                evidence_by_id[eid] for eid in gap.get("evidence_ids", [])
                if eid in evidence_by_id
            ]
            gap["evidence_count"] = len(gap["evidence"])
        project["gaps"] = gaps
        topics = self.load_topics(project_id)
        for topic in topics:
            topic["evidence"] = [
                evidence_by_id[eid] for eid in topic.get("evidence_ids", [])
                if eid in evidence_by_id
            ]
        project["topics"] = topics
        project["argument"] = self.load_argument(project_id)
        outline = self.load_outline(project_id)
        if outline:
            for section in outline.get("sections", []):
                section["evidence"] = [
                    evidence_by_id[eid] for eid in section.get("evidence_ids", [])
                    if eid in evidence_by_id
                ]
        project["outline"] = outline
        formal = [g for g in gaps if g["formal"]]
        hypotheses = [g for g in gaps if not g["formal"]]
        usage = self.project_usage(project_id)
        project["stats"] = {
            "paper_count": len(project["papers"]),
            "parsed_paper_count": len([p for p in project["papers"] if p["status"] == "parsed"]),
            "metadata_paper_count": len([p for p in project["papers"] if p["source_type"] == "metadata"]),
            "evidence_count": len(evidence),
            "formal_count": len(formal),
            "hypothesis_count": len(hypotheses),
            "selected_gap_count": len([g for g in gaps if g["selected"]]),
            "topic_count": len(topics),
            "total_pages": usage["page_count"],
            "total_size_bytes": usage["size_bytes"],
        }
        return project

    def paper_payload(self, project_id, paper_id, token):
        project = self.get_project_row(project_id, token)
        if not project:
            return None
        paper = self.get_paper(project_id, paper_id)
        if not paper:
            return None
        paper["pages"] = self.get_pages(paper_id)
        paper["has_file"] = bool(paper.get("path") and os.path.isfile(paper["path"]))
        return paper
