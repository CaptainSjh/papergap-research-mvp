#!/usr/bin/env python3
"""PaperGap Research MVP server.

Python 3.9 standard library only.  Serves the local web UI and a small JSON API.
PDF text extraction is delegated to the macOS PDFKit helper compiled from
tools/pdftext.swift.  The analysis itself is local and deterministic; no
external LLM, API, CDN, or network request is made.

Run:
    python3 mvp/server.py --port 8765 --data-dir mvp/data
"""

from __future__ import annotations

import argparse
import cgi
import difflib
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import crypto
import db
import engine
import tls

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
SAMPLE_DIR = os.path.join(BASE_DIR, "samples")
TOOLS_DIR = os.path.join(BASE_DIR, "tools")
BIN_DIR = os.path.join(BASE_DIR, "bin")
HELPER_SRC = os.path.join(TOOLS_DIR, "pdftext.swift")
HELPER_BIN = os.path.join(BIN_DIR, "pdftext")

APP_VERSION = "mvp-0.9.2"
MAX_PAPERS = 30
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PROJECT_BYTES = 300 * 1024 * 1024
MAX_PROJECT_PAGES = 1500
MAX_PROJECTS = 20
MAX_REQUEST_BYTES = 1600 * 1024 * 1024
WORKSPACE_TOKEN_RE = re.compile(r"^ws_[A-Za-z0-9_-]{20,80}$")
PROJECT_NAME_LIMIT = 80
DEFAULT_ANALYSIS_TIMEOUT_SECONDS = 15 * 60
try:
    ANALYSIS_TIMEOUT_SECONDS = max(
        1, int(os.environ.get("PAPERGAP_ANALYSIS_TIMEOUT_SECONDS", "900"))
    )
except ValueError:
    ANALYSIS_TIMEOUT_SECONDS = DEFAULT_ANALYSIS_TIMEOUT_SECONDS

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
YEAR_RE = re.compile(r"\b(19[7-9]\d|20[0-2]\d)\b")
BACKUP_NOTE = "本地 MVP 不保留备份，删除后在应用内无法恢复。"
THIRD_PARTY_NOTE = "数据仅保存在本机；未接入第三方服务，无第三方日志需要删除。"

DIRECTION_FIELDS = ("interest", "advisor", "data", "method", "time")
ARGUMENT_EDITABLE = (
    "background", "gap", "question", "method", "data", "contribution", "risk", "notes",
)

_parser_lock = threading.Lock()
_parser_state = {"checked": False, "available": False, "error": ""}


class ApiError(Exception):
    def __init__(self, status, code, message, extra=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}


def now_display():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def clean_name(value, fallback="未命名选题项目"):
    value = (value or "").strip()
    if not value:
        return fallback
    value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
    return value[:PROJECT_NAME_LIMIT]


def clean_direction(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ApiError(400, "invalid_direction", "方向设定必须是 JSON 对象。")
    direction = {}
    for field in DIRECTION_FIELDS:
        value = raw.get(field, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ApiError(400, "invalid_direction", "方向设定字段必须是文本。")
        direction[field] = value.strip()[:600]
    return direction


def new_workspace_token():
    return "ws_" + secrets.token_urlsafe(32)


def workspace_anon_id(token):
    return "ws-anon-" + hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:10]


def public_error_text(value):
    """Strip absolute local paths from user-visible diagnostics."""
    text = str(value or "")
    for prefix in (BASE_DIR, os.path.expanduser("~")):
        if prefix:
            text = text.replace(prefix, "~" if prefix == os.path.expanduser("~") else "<mvp>")
    return text


def redact_path(value, path):
    text = public_error_text(value)
    if path:
        try:
            text = text.replace(os.path.abspath(path), "<upload>")
        except (TypeError, ValueError):
            pass
    return text


def safe_io_error(exc):
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return public_error_text(exc)


def log_exception(data_dir=None):
    """Log a traceback with local absolute paths redacted."""
    text = public_error_text(traceback.format_exc())
    if data_dir:
        try:
            text = text.replace(os.path.abspath(data_dir), "<data-dir>")
        except (TypeError, ValueError):
            pass
    sys.stderr.write(text)


def generation_info(token):
    parser = ensure_parser()
    return {
        "app_version": APP_VERSION,
        "engine_version": engine.ENGINE_VERSION,
        "parser": "macOS PDFKit（系统自带）" if parser.get("available") else "不可用",
        "model": engine.MODEL_EXPORT_LABEL,
        "generated_at": now_display(),
        "workspace": workspace_anon_id(token),
    }


def _looks_like_authors(line):
    if not (2 <= len(line) <= 220):
        return False
    if re.search(r"[。；;]$", line):
        return False
    if len(re.findall(r"[A-Za-z]+", line)) > 16:
        return False
    if re.search(
        r"https?://|@|doi|abstract|摘要|\b(?:has|have|is|are|was|were|we|this|"
        r"these|learning|models?|methods?|research|paper)\b",
        line, re.I,
    ):
        return False
    parts = [part.strip() for part in re.split(r"\s*(?:,|、|，| and |&)\s*", line) if part.strip()]
    if not (2 <= len(parts) <= 30):
        return False
    latin_parts = 0
    cjk_parts = 0
    for part in parts:
        if re.match(r"^[A-Z][A-Za-z.\-']*(?:\s+[A-Z][A-Za-z.\-']*){0,3}$", part):
            latin_parts += 1
        elif re.match(r"^[㐀-鿿·]{2,6}$", part):
            cjk_parts += 1
    return latin_parts >= 2 or cjk_parts >= 2


def _clean_abstract(value):
    value = re.sub(r"\s+", " ", value or "").strip()
    value = re.sub(r"^(?:abstract|摘要)\s*[:：]?\s*", "", value, flags=re.I)
    return value[:4000]


def extract_metadata(pages, filename):
    """Best-effort metadata extraction from the first page and filename.

    Empty fields stay empty: the MVP never invents authors, years, venues, DOIs
    or abstracts that are not present in the PDF text.
    """
    page_text = ""
    if pages:
        page_text = pages[0].get("text") or ""
    lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    title = ""
    title_index = -1
    for index, line in enumerate(lines[:12]):
        if len(line) < 8 or len(line) > 300:
            continue
        if re.match(r"^(?:page|第\s*\d+\s*页|\d+)$", line, re.I):
            continue
        title = line
        title_index = index
        break
    if not title:
        title = os.path.splitext(os.path.basename(filename or ""))[0].strip()
    metadata = {
        "title": title[:500],
        "authors": "",
        "year": None,
        "venue": "",
        "doi": "",
        "abstract": "",
        "extracted": bool(title_index >= 0),
        "source": "first_page" if title_index >= 0 else "filename",
    }
    if title_index >= 0:
        header_lines = lines[title_index + 1:title_index + 7]
        for line in header_lines:
            if not metadata["authors"] and _looks_like_authors(line):
                metadata["authors"] = line[:1000]
            if not metadata["venue"] and re.search(
                r"journal|conference|proceedings|transactions|学报|期刊|会议|研讨会",
                line, re.I,
            ) and len(line) <= 300:
                metadata["venue"] = line[:300]
    search_text = "\n".join(lines[:25]) or page_text
    doi_match = DOI_RE.search(search_text)
    if doi_match:
        metadata["doi"] = doi_match.group(1).rstrip(".,;)")[:200]
    year_match = YEAR_RE.search(search_text)
    if year_match:
        metadata["year"] = int(year_match.group(1))
    abstract_match = re.search(
        r"(?is)(?:^|\n)\s*(?:abstract|摘要)\s*[:：]?\s*(.{60,4000}?)"
        r"(?=\n\s*(?:keywords?|index terms|1[\.\s]+introduction|introduction|"
        r"关键词|关键字|引言|1\s*引言)|\Z)",
        page_text,
    )
    if abstract_match:
        metadata["abstract"] = _clean_abstract(abstract_match.group(1))
    return metadata


# -- in-memory analysis jobs / workspace concurrency ----------------------
_analysis_jobs = {}
_analysis_jobs_lock = threading.Lock()
_analysis_job_locks = {}
_analysis_job_locks_lock = threading.Lock()


def workspace_analysis_lock(token):
    with _analysis_job_locks_lock:
        return _analysis_job_locks.setdefault(token, threading.Lock())


def start_job(project_id, total_papers):
    job = {
        "state": "running",
        "stage": "preparing",
        "progress": 0,
        "eta_seconds": 0,
        "processed_papers": 0,
        "total_papers": int(total_papers or 0),
        "partial": False,
        "message": "正在准备分析",
        "started_at": now_display(),
        "finished_at": "",
        "_started_mono": time.monotonic(),
        "_updated_mono": time.monotonic(),
    }
    with _analysis_jobs_lock:
        _analysis_jobs[project_id] = job
    return job


def update_job(project_id, **fields):
    with _analysis_jobs_lock:
        job = _analysis_jobs.get(project_id)
        if not job:
            return
        job.update(fields)
        job["_updated_mono"] = time.monotonic()
        if job.get("state") in ("done", "error", "cancelled"):
            job["finished_at"] = now_display()


def finish_job(project_id, state, message="", partial=False):
    update_job(
        project_id, state=state, progress=100 if state == "done" else 0,
        partial=partial, message=message or "",
    )


def public_job(project_id):
    with _analysis_jobs_lock:
        job = _analysis_jobs.get(project_id)
        if not job:
            return {
                "state": "idle", "stage": "", "progress": 0, "eta_seconds": 0,
                "processed_papers": 0, "total_papers": 0, "partial": False,
                "message": "当前没有分析任务", "started_at": "", "finished_at": "",
            }
        return {key: value for key, value in job.items() if not key.startswith("_")}


def summarize_derived_for_reset(payload):
    """Describe derived results that a re-analysis would reset."""
    evidence = payload.get("evidence") or []
    gaps = payload.get("gaps") or []
    topics = payload.get("topics") or []
    selected = [g for g in gaps if g.get("selected")]
    argument = payload.get("argument")
    outline = payload.get("outline")
    items = []
    if evidence or gaps:
        items.append(
            "现有分析结果：证据 %d 条、缺口 %d 条" % (len(evidence), len(gaps))
        )
    if selected:
        items.append("已勾选缺口 %d 条" % len(selected))
    if topics:
        items.append("候选选题 %d 个" % len(topics))
    if argument:
        items.append("论证卡（重新分析后需重新生成）")
    if outline:
        items.append("综述提纲（重新分析后需重新生成）")
    summary = {
        "evidence_count": len(evidence),
        "gap_count": len(gaps),
        "selected_gap_count": len(selected),
        "topic_count": len(topics),
        "argument": bool(argument),
        "outline": bool(outline),
    }
    return {
        "needs_confirmation": bool(items),
        "reset_items": items,
        "reset_summary": summary,
        "preserve_items": [
            "缺口勾选与备注（按归一化标题/关键词/类型匹配回填）",
            "已编辑论证卡（按选题标题与缺口匹配回填字段、编辑时间与历史）",
            "仍有效的综述提纲章节（失效证据会被剔除并标记过期）",
        ],
        "preserve_edits_default": True,
    }


def summarize_topics_reset(payload):
    """Describe downstream results that regenerating topics would clear."""
    argument = payload.get("argument")
    outline = payload.get("outline")
    items = []
    if argument:
        items.append("论证卡（重新生成选题后需重新生成）")
    if outline:
        items.append("综述提纲（重新生成选题后需重新生成）")
    summary = {
        "argument": bool(argument),
        "outline": bool(outline),
    }
    return {
        "needs_confirmation": bool(items),
        "reset_items": items,
        "reset_summary": summary,
    }


def clean_outline_sections(raw, existing_sections, valid_evidence_ids):
    if not isinstance(raw, list) or not raw:
        raise ApiError(400, "invalid_outline", "提纲章节必须是非空数组。")
    if len(raw) > 40:
        raise ApiError(400, "invalid_outline", "提纲章节最多 40 节。")
    cleaned = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ApiError(400, "invalid_outline", "第 %d 节格式无效。" % (index + 1))
        title = item.get("title")
        claim = item.get("claim")
        if not isinstance(title, str) or not title.strip():
            raise ApiError(400, "invalid_outline", "第 %d 节标题不能为空。" % (index + 1))
        if not isinstance(claim, str) or not claim.strip():
            raise ApiError(400, "invalid_outline", "第 %d 节论点不能为空。" % (index + 1))
        if "evidence_ids" in item:
            evidence_ids = item.get("evidence_ids")
            if not isinstance(evidence_ids, list) or not all(
                isinstance(eid, str) for eid in evidence_ids
            ):
                raise ApiError(
                    400, "invalid_outline", "第 %d 节证据 ID 必须是字符串数组。" % (index + 1)
                )
            evidence_ids = list(dict.fromkeys(evidence_ids))
        else:
            base = existing_sections[index] if index < len(existing_sections) else {}
            evidence_ids = list(base.get("evidence_ids") or [])
        unknown = [eid for eid in evidence_ids if eid not in valid_evidence_ids]
        if unknown:
            raise ApiError(
                400, "invalid_outline",
                "第 %d 节引用了不存在的证据，请刷新后重试。" % (index + 1),
            )
        cleaned.append({
            "title": title.strip()[:200],
            "claim": claim.strip()[:4000],
            "evidence_ids": evidence_ids,
        })
    return cleaned


def workspace_token_from(headers):
    token = (headers.get("X-Workspace-Token") or "").strip()
    if token:
        return token
    cookie = headers.get("Cookie")
    if cookie:
        parsed = SimpleCookie()
        try:
            parsed.load(cookie)
        except Exception:
            return ""
        morsel = parsed.get("pg_workspace")
        if morsel:
            return morsel.value
    return ""


SAMPLE_DOCS = [
    (
        "Temporal Graph Learning under Distribution Shift.pdf",
        [
            [
                "Dynamic graph neural networks: a survey",
                "Graph representation learning has become a central tool for temporal link prediction.",
                "Most dynamic graph models assume that the relation between structure and labels is stable over time.",
                "This assumption is convenient for offline evaluation, but it is rarely checked on non-stationary data.",
            ],
            [
                "Current dynamic graph models",
                "A key limitation is the lack of robustness under temporal distribution shift.",
                "Future work should evaluate dynamic graph models under temporal distribution shift.",
                "Existing benchmarks rarely cover long-horizon non-stationary graphs.",
            ],
        ],
    ),
    (
        "Robustness of Temporal Graph Representation Learning.pdf",
        [
            [
                "Robustness of Temporal Graph Representation Learning",
                "Graph representation learning remains fragile under temporal distribution shift.",
                "The scarcity of long-horizon benchmarks limits progress on robustness evaluation.",
                "Most reported gains rely on random splits rather than chronological splits.",
            ],
            [
                "Evaluation protocol",
                "We identify an underexplored gap in robustness evaluation for temporal graph learning.",
                "Existing methods fail to preserve accuracy when the drift is abrupt.",
                "A reproducible benchmark should report failures, not only average accuracy.",
            ],
        ],
    ),
    (
        "Temporal Distribution Shift in Graph Representation Learning.pdf",
        [
            [
                "Temporal Distribution Shift in Graph Representation Learning",
                "Temporal graph learning has advanced quickly, but evaluation practice lags behind.",
                "We identify an underexplored gap in temporal distribution shift for graph representation learning.",
                "Current methods lack robustness guarantees under temporal distribution shift.",
                "Therefore, claims about deployment readiness should be treated with caution.",
            ],
        ],
    ),
    (
        "Low-Resource Multimodal Alignment - A Benchmark.pdf",
        [
            [
                "Low-Resource Multimodal Alignment: A Benchmark",
                "Multimodal alignment has improved for high-resource languages.",
                "A major limitation is the lack of multimodal data in low-resource languages.",
                "Future work should build multilingual multimodal benchmarks with documented licensing.",
                "Data collection must also respect community consent and annotation quality.",
            ],
        ],
    ),
]


def _pdf_escape(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_text_pdf(pages):
    """Build a small, valid text-layer PDF using only the standard library.

    The generated PDF uses Helvetica and is intentionally plain. It is a demo
    fixture, not a replacement for a real PDF library.
    """
    page_texts = []
    for lines in pages:
        content_lines = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
        for index, line in enumerate(lines):
            if index:
                content_lines.append("T*")
            content_lines.append("(%s) Tj" % _pdf_escape(line))
        content_lines.append("ET")
        page_texts.append(("\n".join(content_lines) + "\n").encode("latin-1", "replace"))

    count = len(page_texts)
    object_count = 3 + 2 * count
    objects = [None] * (object_count + 1)
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join("%d 0 R" % (4 + 2 * i) for i in range(count))
    objects[2] = ("<< /Type /Pages /Count %d /Kids [%s] >>" % (count, kids)).encode("ascii")
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    for index, content in enumerate(page_texts):
        page_id = 4 + 2 * index
        content_id = 5 + 2 * index
        objects[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % content_id
        ).encode("ascii")
        objects[content_id] = (
            b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n"
            + content + b"endstream"
        )
    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    out = bytearray(header)
    offsets = {}
    for obj_id in range(1, object_count + 1):
        offsets[obj_id] = len(out)
        out.extend(("%d 0 obj\n" % obj_id).encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_at = len(out)
    out.extend(("xref\n0 %d\n" % (object_count + 1)).encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, object_count + 1):
        out.extend(("%010d 00000 n \n" % offsets[obj_id]).encode("ascii"))
    out.extend(
        ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
         % (object_count + 1, xref_at)).encode("ascii")
    )
    return bytes(out)


def ensure_samples():
    """Create deterministic demo PDFs on first run if they are absent."""
    os.makedirs(SAMPLE_DIR, exist_ok=True)
    for filename, pages in SAMPLE_DOCS:
        path = os.path.join(SAMPLE_DIR, filename)
        if os.path.exists(path) and os.path.getsize(path) > 100:
            continue
        with open(path, "wb") as handle:
            handle.write(build_text_pdf(pages))


def ensure_parser():
    """Compile/validate the PDFKit helper once. Never raises."""
    with _parser_lock:
        if _parser_state["checked"]:
            return dict(_parser_state)
        _parser_state["checked"] = True
        if sys.platform != "darwin":
            _parser_state["error"] = "PDF 解析仅支持 macOS（PDFKit/Swift）。"
            return dict(_parser_state)
        if not os.path.exists(HELPER_SRC):
            _parser_state["error"] = "缺少 PDFKit 解析源码 tools/pdftext.swift。"
            return dict(_parser_state)
        need_build = True
        if os.path.exists(HELPER_BIN) and os.access(HELPER_BIN, os.X_OK):
            need_build = os.path.getmtime(HELPER_BIN) < os.path.getmtime(HELPER_SRC)
        if need_build:
            os.makedirs(BIN_DIR, exist_ok=True)
            base_cmd = [HELPER_SRC, "-o", HELPER_BIN, "-framework", "PDFKit"]
            commands = []
            swiftc = shutil.which("swiftc")
            if swiftc:
                commands.append([swiftc] + base_cmd)
            xcrun = shutil.which("xcrun") or "/usr/bin/xcrun"
            if os.path.exists(xcrun):
                commands.append([xcrun, "swiftc"] + base_cmd)
            if not commands:
                _parser_state["error"] = "PDF 解析组件编译失败：找不到 swiftc 或 xcrun。"
                return dict(_parser_state)
            last_detail = ""
            built = False
            for cmd in commands:
                try:
                    proc = subprocess.run(
                        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=150, cwd=BASE_DIR,
                    )
                except Exception as exc:
                    last_detail = str(exc)
                    continue
                if proc.returncode == 0:
                    built = True
                    break
                last_detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
            if not built:
                _parser_state["error"] = (
                    "PDF 解析组件编译失败（需要 macOS + Swift/PDFKit）：%s"
                    % (last_detail[-500:] or "swiftc 编译失败")
                )
                return dict(_parser_state)
        _parser_state["available"] = True
        _parser_state["error"] = ""
        return dict(_parser_state)


def parse_pdf(path):
    """Return (pages, status, error).  Never fabricates page text."""
    parser = ensure_parser()
    if not parser.get("available"):
        return [], "error", parser.get("error") or "PDF 解析组件不可用。"
    try:
        proc = subprocess.run(
            [HELPER_BIN, path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
    except subprocess.TimeoutExpired:
        return [], "error", "PDF 解析超时。请换一份文件或联系维护者。"
    except Exception as exc:
        return [], "error", "PDF 解析失败：%s" % redact_path(exc, path)
    stderr = (proc.stderr or b"").decode("utf-8", "replace").strip()
    if proc.returncode == 3:
        return [], "encrypted", "PDF 已加密：首版不支持加密文献。请解除密码后重新上传。"
    if proc.returncode == 4:
        return [], "no_text", (
            "未检测到可复制文本层。首版不支持 OCR；请换一份文本层 PDF，"
            "或先使用具备文字识别能力的工具处理后再上传。"
        )
    if proc.returncode != 0:
        if proc.returncode == 2:
            try:
                with open(path, "rb") as handle:
                    head = handle.read(4 * 1024 * 1024)
                if b"/Encrypt" in head:
                    return [], "encrypted", (
                        "PDF 已加密：首版不支持加密文献。请解除密码后重新上传。"
                    )
            except OSError:
                pass
        detail = stderr or "PDFKit 无法打开该文件"
        return [], "error", (
            "PDF 解析失败：文件可能损坏或格式不受支持。%s"
            % redact_path(detail[:300], path)
        )
    raw = (proc.stdout or b"").decode("utf-8", "replace")
    matches = list(re.finditer(r"(?m)^---PAGE (\d+)---\s*$", raw))
    pages = []
    for index, match in enumerate(matches):
        page_no = int(match.group(1))
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
        text = raw[start:end].strip()
        if text.startswith("\n"):
            text = text[1:]
        pages.append({"page_no": page_no, "text": text})
    if not pages:
        return [], "no_text", (
            "未读取到任何页面文本。首版不支持 OCR，请提供可复制文本的 PDF。"
        )
    if sum(len(p["text"].strip()) for p in pages) < 20:
        return [], "no_text", (
            "PDF 页面几乎没有可复制文本（可能是扫描件）。首版不支持 OCR，"
            "请换一份文本层 PDF。"
        )
    return pages, "parsed", None


def sanitize_filename(value, fallback="document.pdf"):
    value = os.path.basename((value or "").replace("\\", "/")).strip()
    value = re.sub(r"[\x00-\x1f\x7f]", "", value)
    if not value:
        value = fallback
    return value[:180]


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def looks_like_pdf(path):
    try:
        with open(path, "rb") as handle:
            head = handle.read(2048)
        return b"%PDF-" in head
    except OSError:
        return False


def safe_export_name(project_name, suffix):
    base = re.sub(r"[\\/:*?\"<>|\s]+", "_", project_name or "PaperGap").strip("._")
    if not base:
        base = "PaperGap"
    return "%s_%s_%s.md" % (base[:50], suffix, datetime.now().strftime("%Y%m%d"))


def capture_preserved_state(database, project_id):
    """Snapshot user-editable derived state before an analysis replaces it."""
    return {
        "gaps": database.load_gaps(project_id),
        "topics": database.load_topics(project_id),
        "argument": database.load_argument(project_id),
        "outline": database.load_outline(project_id),
        "evidence_ids": {ev["id"] for ev in database.load_evidence(project_id)},
    }


def match_old_gaps(old_gaps, new_gaps):
    """Map old gap ids to new gap rows by keyword/type then normalized title."""
    mapping = {}
    used = set()
    for old in old_gaps:
        candidates = [g for g in new_gaps if g["id"] not in used]
        chosen = None
        exact = [
            g for g in candidates
            if g.get("keyword") == old.get("keyword") and g.get("type") == old.get("type")
        ]
        if exact:
            chosen = exact[0]
        else:
            same_title = [
                g for g in candidates
                if db.normalize_title(g.get("title")) == db.normalize_title(old.get("title"))
            ]
            if same_title:
                chosen = same_title[0]
            else:
                best_score = 0.0
                best_gap = None
                for gap in candidates:
                    score = db.title_similarity(gap.get("title"), old.get("title"))
                    if score > best_score:
                        best_score, best_gap = score, gap
                if best_score >= 0.85:
                    chosen = best_gap
        if chosen:
            mapping[old["id"]] = chosen
            used.add(chosen["id"])
    return mapping


def restore_preserved_state(database, project_id, direction, old_state):
    """Re-apply user edits after a re-analysis and report what was restored."""
    summary = {
        "applied": True,
        "gap_selections": 0,
        "gap_notes": 0,
        "topics_restored": 0,
        "argument": "none",
        "outline": "none",
        "unmatched_gaps": [],
        "messages": [],
    }
    if not old_state:
        summary["applied"] = False
        return summary
    new_gaps = database.load_gaps(project_id)
    mapping = match_old_gaps(old_state["gaps"], new_gaps)
    old_gap_by_id = {gap["id"]: gap for gap in old_state["gaps"]}
    gap_state = {}
    for old_gap in old_state["gaps"]:
        new_gap = mapping.get(old_gap["id"])
        if not new_gap:
            if old_gap.get("selected") or (old_gap.get("user_note") or "").strip():
                summary["unmatched_gaps"].append(old_gap.get("title") or old_gap["id"])
            continue
        if old_gap.get("selected") or (old_gap.get("user_note") or "").strip():
            selected = bool(old_gap.get("selected")) and bool(new_gap.get("formal"))
            gap_state[new_gap["id"]] = {
                "selected": selected,
                "user_note": old_gap.get("user_note") or "",
            }
            if selected:
                summary["gap_selections"] += 1
            if (old_gap.get("user_note") or "").strip():
                summary["gap_notes"] += 1
    if gap_state:
        database.restore_gap_state(project_id, gap_state)
    if summary["unmatched_gaps"]:
        summary["messages"].append(
            "以下旧缺口未能在新结果中匹配，备注/勾选未回填：%s"
            % "；".join(summary["unmatched_gaps"][:5])
        )

    topics_restored = []
    if old_state["topics"]:
        evidence_by_id = {ev["id"]: ev for ev in database.load_evidence(project_id)}
        generated_gap_ids = set()
        for old_topic in old_state["topics"]:
            old_gap = old_gap_by_id.get(old_topic.get("gap_id"))
            new_gap = mapping.get(old_gap["id"]) if old_gap else None
            if not new_gap or not new_gap.get("formal"):
                continue
            if new_gap["id"] in generated_gap_ids:
                continue
            generated_gap_ids.add(new_gap["id"])
            topics_restored.extend(
                engine.generate_topics(new_gap, evidence_by_id, direction or {})
            )
        if topics_restored:
            database.save_preserved_topics(project_id, topics_restored)
            summary["topics_restored"] = len(topics_restored)

    if old_state["argument"]:
        old_argument = old_state["argument"]
        old_topic = next(
            (t for t in old_state["topics"] if t["id"] == old_argument.get("topic_id")),
            None,
        )
        old_gap = old_gap_by_id.get(old_topic.get("gap_id")) if old_topic else None
        new_gap = mapping.get(old_gap["id"]) if old_gap else None
        new_topics = [
            topic for topic in database.load_topics(project_id)
            if new_gap and topic["gap_id"] == new_gap["id"]
        ] if new_gap else []
        if new_topics:
            chosen = None
            for topic in new_topics:
                if db.title_similarity(
                    topic.get("title"), old_argument.get("topic_title") or ""
                ) >= 0.9:
                    chosen = topic
                    break
            chosen = chosen or new_topics[0]
            fields = {
                key: old_argument.get(key)
                for key in (
                    "background", "gap", "question", "method", "data",
                    "contribution", "risk", "notes", "references", "generated_at",
                    "topic_title",
                )
            }
            fields["topic_id"] = chosen["id"]
            fields["gap_id"] = new_gap["id"]
            database.save_preserved_argument(project_id, {
                "id": old_argument.get("id"),
                "topic_id": chosen["id"],
                "gap_id": new_gap["id"],
                "fields": fields,
                "edited": old_argument.get("edited"),
                "edited_at": old_argument.get("edited_at"),
                "edit_history": old_argument.get("edit_history") or [],
                "created_at": old_argument.get("created_at"),
            })
            summary["argument"] = "restored"
        else:
            summary["argument"] = "unmatched"
            summary["messages"].append("旧论证卡未能在新结果中匹配，未回填。")

    if old_state["outline"]:
        old_outline = old_state["outline"]
        valid_ids = {ev["id"] for ev in database.load_evidence(project_id)}
        sections = []
        removed_any = False
        for section in old_outline.get("sections") or []:
            old_ids = section.get("evidence_ids") or []
            kept = [eid for eid in old_ids if eid in valid_ids]
            if len(kept) != len(old_ids):
                removed_any = True
            sections.append({
                "title": section.get("title") or "",
                "claim": section.get("claim") or "",
                "evidence_ids": kept,
            })
        if sections:
            stale = removed_any or bool(old_outline.get("stale"))
            reason = (
                "重算后部分证据已失效，请重新生成提纲"
                if removed_any else (old_outline.get("stale_reason") or "")
            )
            database.save_preserved_outline(project_id, {
                "gap_id": old_outline.get("gap_id"),
                "topic_id": old_outline.get("topic_id"),
                "evidence_note": old_outline.get("evidence_note") or "",
                "sections": sections,
                "edited": old_outline.get("edited"),
                "edited_at": old_outline.get("edited_at"),
            }, stale=stale, stale_reason=reason)
            summary["outline"] = "restored"
        else:
            summary["outline"] = "unmatched"

    if summary["argument"] == "restored":
        database.mark_project_status(project_id, "argument_ready")
    elif summary["topics_restored"]:
        database.mark_project_status(project_id, "topics_ready")
    elif summary["outline"] == "restored":
        database.mark_project_status(project_id, "outline_ready")
    return summary


def analyze_project(database, project_id, direction, job_update=None,
                    preserve_edits=True):
    """Run the deterministic engine and persist one complete analysis.

    ``job_update`` receives in-memory progress fields for
    ``GET /api/projects/{id}/analyze/status``. The 15-minute hard deadline is
    checked per paper and per page; completed evidence is always saved.
    """
    project = database.get_project_row(project_id)
    if not project:
        raise ApiError(404, "not_found", "项目不存在。")
    papers = database.list_papers(project_id)
    parsed = [p for p in papers if p["status"] == "parsed"]
    if not parsed:
        raise ApiError(
            400, "no_parsed_papers",
            "没有可分析的文献。请先上传并成功解析至少 1 篇文本层 PDF。",
        )
    old_state = capture_preserved_state(database, project_id) if preserve_edits else None
    total = len(parsed)
    deadline = time.monotonic() + ANALYSIS_TIMEOUT_SECONDS
    evidence_rows = []
    timed_out = False
    processed = 0

    def report(stage, progress, processed_count=processed, partial=False,
               message="", eta_seconds=0):
        if job_update:
            job_update(
                stage=stage,
                progress=max(0, min(100, int(progress))),
                processed_papers=int(processed_count),
                total_papers=total,
                partial=bool(partial),
                message=message,
                eta_seconds=int(eta_seconds),
            )

    report("extracting", 5, 0, message="正在抽取证据句")
    for index, paper in enumerate(parsed, start=1):
        if time.monotonic() > deadline:
            timed_out = True
            break
        pages = database.get_pages(paper["id"])
        state = {}
        evidence_rows.extend(
            engine.extract_evidence(paper, pages, deadline=deadline, state=state)
        )
        processed = index
        if state.get("timed_out"):
            timed_out = True
        elapsed = max(0.001, time.monotonic() - (deadline - ANALYSIS_TIMEOUT_SECONDS))
        remaining = total - index
        eta = int(elapsed / index * remaining) if index and remaining else 0
        report(
            "extracting", 5 + int(65 * index / max(1, total)), processed,
            partial=timed_out, message="已处理 %d/%d 篇文献" % (processed, total),
            eta_seconds=eta,
        )
        if timed_out:
            break

    report("grouping", 75, processed, partial=timed_out, message="正在归纳缺口")
    gaps = engine.group_evidence(evidence_rows, project_id)
    formal_count = len([g for g in gaps if g["formal"]])
    hypothesis_count = len([g for g in gaps if not g["formal"]])
    partial_reason = ""
    if timed_out:
        partial_reason = (
            "分析达到 %d 秒硬超时，已保留已完成部分（%d/%d 篇）。"
            "可重试；未处理文献不会被伪造为证据。"
            % (ANALYSIS_TIMEOUT_SECONDS, processed, total)
        )
    analysis_meta = {
        "analyzed_at": now_display(),
        "paper_count": processed if timed_out else len(parsed),
        "total_paper_count": len(parsed),
        "evidence_count": len(evidence_rows),
        "formal_count": formal_count,
        "hypothesis_count": hypothesis_count,
        "status": "analyzed" if evidence_rows else "analyzed_no_evidence",
        "ruleset": engine.RULESET_VERSION,
        "engine": engine.MODEL_LABEL,
        "engine_version": engine.ENGINE_VERSION,
        "no_evidence": not bool(evidence_rows),
        "no_formal_gap": not bool(formal_count),
        "partial": bool(timed_out),
        "partial_reason": partial_reason,
    }
    report("saving", 90, processed, partial=timed_out, message="正在保存分析结果")
    database.save_analysis(project_id, evidence_rows, gaps, analysis_meta)
    if preserve_edits and old_state is not None:
        preserved = restore_preserved_state(
            database, project_id, direction, old_state
        )
        analysis_meta["preserved_edits"] = preserved
        database.set_analysis_json(project_id, analysis_meta)
    report(
        "done", 100, processed, partial=timed_out,
        message=partial_reason or "分析完成",
    )
    return analysis_meta


def generate_demo(database, token, name=None):
    try:
        ensure_samples()
    except Exception as exc:
        raise ApiError(
            500, "samples_missing",
            "示例文献生成失败：%s。请检查 mvp/samples 写权限。"
            % public_error_text(exc),
        )
    samples = sorted(
        f for f in os.listdir(SAMPLE_DIR)
        if f.lower().endswith(".pdf")
    ) if os.path.isdir(SAMPLE_DIR) else []
    if not samples:
        raise ApiError(
            500, "samples_missing",
            "示例文献不可用：mvp/samples 下没有 PDF。请查看 README。",
        )
    project = database.create_project(token, clean_name(name or "示例项目：时序图学习的鲁棒性"))
    project_id = project["id"]
    project_files = os.path.join(database.data_dir, "files", project_id)
    os.makedirs(project_files, exist_ok=True)
    parsed_count = 0
    try:
        for sample_name in samples:
            src = os.path.join(SAMPLE_DIR, sample_name)
            paper_id = db.new_id("paper_")
            temp_path = os.path.join(
                project_files, "upload_%s.part" % secrets.token_hex(8)
            )
            dst = os.path.join(project_files, paper_id + ".pdf.enc")
            try:
                shutil.copyfile(src, temp_path)
                os.chmod(temp_path, 0o600)
                plaintext_size = os.path.getsize(temp_path)
                sha = file_sha256(temp_path)
                pages, status, error = parse_pdf(temp_path)
                database.crypto.encrypt_file(temp_path, dst)
            finally:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            metadata = extract_metadata(pages, sample_name)
            database.add_paper(
                project_id,
                sample_name,
                metadata["title"] or os.path.splitext(sample_name)[0],
                sha,
                status=status,
                error=error,
                stored_name=sample_name,
                path=dst,
                page_count=len(pages),
                paper_id=paper_id,
                authors=metadata["authors"],
                year=metadata["year"],
                venue=metadata["venue"],
                doi=metadata["doi"],
                abstract=metadata["abstract"],
                source_type="pdf",
                size_bytes=plaintext_size,
                metadata={"extracted": metadata.get("extracted"), "sample": True},
            )
            if status == "parsed":
                database.save_pages(paper_id, pages)
                parsed_count += 1
        if not parsed_count:
            raise ApiError(
                500, "samples_unreadable",
                "示例文献无法解析，请确认 macOS PDFKit 组件可用。",
            )
        direction = {
            "interest": "时序图学习在分布漂移下的鲁棒性",
            "advisor": "图表示学习与可靠机器学习",
            "data": "公开时序图基准（使用前核验许可与版本）",
            "method": "跨场景对照实验与消融",
            "time": "8 周",
        }
        database.update_project(project_id, token, direction=direction)
        analyze_project(database, project_id, direction)
        payload = database.project_payload(project_id, token)
        formal_gaps = [g for g in payload.get("gaps", []) if g["formal"]]
        if formal_gaps:
            _generate_topics_for_project(database, project_id, None, limit=2)
            payload = database.project_payload(project_id, token)
            topics = database.load_topics(project_id)
            if topics:
                gap = next((g for g in formal_gaps if g["id"] == topics[0]["gap_id"]), formal_gaps[0])
                evidence_by_id = {e["id"]: e for e in payload.get("evidence", [])}
                fields = engine.build_argument(gap, topics[0], evidence_by_id)
                database.save_argument(project_id, topics[0]["id"], gap["id"], fields)
                payload = database.project_payload(project_id, token)
                outline = engine.build_outline(payload, evidence_by_id)
                if outline:
                    database.save_outline(project_id, outline)
        return database.project_payload(project_id, token)
    except Exception:
        # Never leave a half-created demo project behind.
        try:
            database.delete_project(project_id, token)
        except Exception:
            pass
        try:
            shutil.rmtree(project_files)
        except Exception:
            pass
        raise


def _generate_topics_for_project(database, project_id, gap_ids, limit=None):
    payload = database.project_payload(
        project_id,
        database.get_project_row(project_id)["token"],
    )
    gaps = payload.get("gaps") or []
    if gap_ids:
        selected = [g for g in gaps if g["id"] in gap_ids]
    else:
        selected = [g for g in gaps if g["selected"]]
        if not selected:
            selected = [g for g in gaps if g["formal"]]
    selected = [g for g in selected if g["formal"]]
    if limit:
        selected = selected[:limit]
    if not selected:
        raise ApiError(
            400, "no_formal_gap",
            "当前没有正式缺口，无法生成正式选题。请补充文献或查看待验证假设。",
        )
    evidence_by_id = {e["id"]: e for e in payload.get("evidence", [])}
    topics = []
    for gap in selected:
        topics.extend(engine.generate_topics(gap, evidence_by_id, payload.get("direction") or {}))
    database.replace_topics(project_id, topics, [g["id"] for g in selected])
    return topics


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, database, tls_state=None):
        self.database = database
        self.tls_state = tls_state
        self.scheme = "https" if tls_state else "http"
        super().__init__(address, handler)


class Handler(BaseHTTPRequestHandler):
    # Derive the wire-level Server header from APP_VERSION so the two cannot drift.
    server_version = "PaperGapMVP/" + APP_VERSION.split("-", 1)[1]
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def handle_one_request(self):
        # Keep-alive reuses this handler instance for every request on the
        # socket. Workspace identity is per request: never inherit the token
        # parsed for the previous request.
        self._workspace_token = None
        self._workspace_new = False
        super().handle_one_request()

    def _workspace(self):
        token = getattr(self, "_workspace_token", None)
        if token:
            return token
        supplied = workspace_token_from(self.headers)
        new = False
        if not supplied:
            token = new_workspace_token()
            self.server.database.create_workspace(token)
            new = True
        else:
            if not WORKSPACE_TOKEN_RE.match(supplied):
                raise ApiError(
                    401, "invalid_workspace",
                    "工作区链接无效或已失效。请新建工作区，或回到首页重新开始。",
                )
            if not self.server.database.get_workspace(supplied):
                raise ApiError(
                    401, "invalid_workspace",
                    "工作区链接无效或已失效。请新建工作区，或回到首页重新开始。",
                )
            token = supplied
            self.server.database.touch_workspace(token)
        self._workspace_token = token
        self._workspace_new = new
        return token

    def _send(self, status, body_bytes, content_type, extra_headers=None, download=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body_bytes)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        token = getattr(self, "_workspace_token", "")
        if token:
            self.send_header("X-Workspace-Token", token)
            cookie = (
                "pg_workspace=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
                % token
            )
            if self.server.tls_state:
                cookie += "; Secure"
            self.send_header("Set-Cookie", cookie)
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body_bytes)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status, value, extra_headers=None):
        self._send(
            status, json_bytes(value),
            "application/json; charset=utf-8", extra_headers=extra_headers,
        )

    def _error(self, error):
        body = {"error": {"code": error.code, "message": error.message}}
        for key in ("retry_after", "limit"):
            if key in error.extra:
                body["error"][key] = error.extra[key]
        body.update(error.extra)
        self.close_connection = True
        self._json(error.status, body)

    def _read_json(self, required=False):
        length = self.headers.get("Content-Length")
        if not length:
            if required:
                raise ApiError(400, "invalid_json", "请求缺少内容。")
            return {}
        try:
            length = int(length)
        except ValueError:
            raise ApiError(400, "invalid_json", "Content-Length 无效。")
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            raise ApiError(413, "body_too_large", "请求体过大。")
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid_json", "请求 JSON 无效。")
        if not isinstance(value, dict):
            raise ApiError(400, "invalid_json", "请求 JSON 必须是对象。")
        return value

    def _project(self, project_id):
        token = self._workspace()
        row = self.server.database.get_project_row(project_id, token)
        if not row:
            raise ApiError(404, "project_not_found", "项目不存在，或不属于当前匿名工作区。")
        return row

    def _payload(self, project_id):
        token = self._workspace()
        payload = self.server.database.project_payload(project_id, token)
        if not payload:
            raise ApiError(404, "project_not_found", "项目不存在，或不属于当前匿名工作区。")
        payload.pop("token", None)
        return payload

    def _workspace_link(self, token):
        host = (self.headers.get("Host") or "").strip()
        if not host:
            host = "%s:%s" % self.server.server_address[:2]
        return "%s://%s/#workspace=%s" % (
            self.server.scheme, host, quote(token, safe=""),
        )

    def _projects_payload(self, token):
        projects = self.server.database.list_projects(token)
        for project in projects:
            project.pop("token", None)
            project.pop("deleted_at", None)
        return projects

    @staticmethod
    def _deletion_receipt(scope, counts):
        return {
            "deleted": counts,
            "scope": scope,
            "backup_note": BACKUP_NOTE,
            "third_party_note": THIRD_PARTY_NOTE,
        }

    @staticmethod
    def _receipt_fields(receipt):
        return {
            key: receipt[key]
            for key in ("deleted", "scope", "backup_note", "third_party_note")
        }

    # -- HTTP methods -----------------------------------------------------
    def _crypto_error(self, exc):
        self._error(ApiError(exc.status, exc.code, exc.message))

    def do_GET(self):
        try:
            self._dispatch_get()
        except ApiError as exc:
            self._error(exc)
        except crypto.CryptoError as exc:
            self._crypto_error(exc)
        except Exception:
            log_exception(self.server.database.data_dir)
            self._error(ApiError(500, "internal_error", "服务处理失败，请重试。"))

    def do_POST(self):
        try:
            self._dispatch_post()
        except ApiError as exc:
            self._error(exc)
        except crypto.CryptoError as exc:
            self._crypto_error(exc)
        except Exception:
            log_exception(self.server.database.data_dir)
            self._error(ApiError(500, "internal_error", "服务处理失败，请重试。"))

    def do_PATCH(self):
        try:
            self._dispatch_patch()
        except ApiError as exc:
            self._error(exc)
        except crypto.CryptoError as exc:
            self._crypto_error(exc)
        except Exception:
            log_exception(self.server.database.data_dir)
            self._error(ApiError(500, "internal_error", "服务处理失败，请重试。"))

    def do_DELETE(self):
        try:
            self._dispatch_delete()
        except ApiError as exc:
            self._error(exc)
        except crypto.CryptoError as exc:
            self._crypto_error(exc)
        except Exception:
            log_exception(self.server.database.data_dir)
            self._error(ApiError(500, "internal_error", "服务处理失败，请重试。"))

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain; charset=utf-8", {
            "Allow": "GET, POST, PATCH, DELETE, OPTIONS",
        })

    # -- routing ----------------------------------------------------------
    def _segments(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        return path, [s for s in path.strip("/").split("/") if s], parse_qs(parsed.query)

    def _dispatch_get(self):
        path, seg, query = self._segments()
        if path == "/api/health":
            parser = ensure_parser()
            self._json(200, {
                "ok": True,
                "service": "PaperGap Research MVP",
                "version": APP_VERSION,
                "ruleset": engine.RULESET_VERSION,
                "engine": engine.MODEL_LABEL,
                "engine_version": engine.ENGINE_VERSION,
                "pdf_parser_available": bool(parser.get("available")),
                "pdf_parser_error": public_error_text(parser.get("error") or ""),
                "analysis_timeout_seconds": ANALYSIS_TIMEOUT_SECONDS,
                "limits": {
                    "max_papers": MAX_PAPERS,
                    "max_file_bytes": MAX_FILE_BYTES,
                    "max_project_bytes": MAX_PROJECT_BYTES,
                    "max_project_pages": MAX_PROJECT_PAGES,
                    "max_projects": MAX_PROJECTS,
                },
                "tls": bool(self.server.tls_state),
                "scheme": self.server.scheme,
                "tls_cert": (
                    self.server.tls_state.cert_info
                    if self.server.tls_state else None
                ),
                **self.server.database.crypto.health_info(),
                "phase2": False,
            })
            return
        if path == "/api/workspace":
            token = self._workspace()
            self._json(200, {
                "token": token,
                "link": self._workspace_link(token),
            })
            return
        if path == "/api/projects":
            token = self._workspace()
            self._json(200, {"projects": self._projects_payload(token)})
            return
        if len(seg) == 5 and seg[:2] == ["api", "projects"] and seg[3] == "analyze" \
                and seg[4] == "status":
            self._project(seg[2])
            job = public_job(seg[2])
            response = dict(job)
            response["job"] = job
            self._json(200, response)
            return
        if len(seg) == 6 and seg[:2] == ["api", "projects"] \
                and seg[3] == "papers" and seg[5] == "file":
            self._paper_file(seg[2], seg[4])
            return
        if len(seg) == 7 and seg[:2] == ["api", "projects"] \
                and seg[3] == "papers" and seg[5] == "pages":
            self._paper_page(seg[2], seg[4], seg[6])
            return
        if len(seg) == 3 and seg[:2] == ["api", "projects"]:
            self._project(seg[2])
            self._json(200, self._payload(seg[2]))
            return
        if len(seg) == 5 and seg[:2] == ["api", "projects"] and seg[3] == "papers":
            self._project(seg[2])
            paper = self.server.database.paper_payload(seg[2], seg[4], self._workspace())
            if not paper:
                raise ApiError(404, "paper_not_found", "文献不存在。")
            paper.pop("path", None)
            paper.pop("stored_name", None)
            self._json(200, paper)
            return
        if len(seg) == 4 and seg[:2] == ["api", "projects"] and seg[3] == "export":
            self._export(seg[2], query)
            return
        if path.startswith("/api/"):
            raise ApiError(404, "not_found", "API 路径不存在。")
        self._static(path)

    def _dispatch_post(self):
        path, seg, query = self._segments()
        if path == "/api/workspace/new":
            self._read_json()
            token = new_workspace_token()
            self.server.database.create_workspace(token)
            self._workspace_token = token
            self._workspace_new = True
            self._json(200, {"token": token, "projects": []})
            return
        if path == "/api/workspace/attach":
            body = self._read_json(required=True)
            token = str(body.get("token") or "").strip()
            if not WORKSPACE_TOKEN_RE.match(token) or not self.server.database.get_workspace(token):
                raise ApiError(
                    401, "invalid_workspace",
                    "工作区链接无效或已失效。请新建工作区，或回到首页重新开始。",
                )
            self._workspace_token = token
            self._workspace_new = False
            self.server.database.touch_workspace(token)
            self._json(200, {
                "token": token,
                "projects": self._projects_payload(token),
            })
            return
        if path == "/api/projects":
            body = self._read_json()
            name = clean_name(body.get("name"))
            direction = clean_direction(body.get("direction"))
            token = self._workspace()
            if self.server.database.count_active_projects(token) >= MAX_PROJECTS:
                raise ApiError(
                    429, "project_limit",
                    "当前工作区已有 %d 个活跃项目（上限 %d 个）。请先删除不再需要的项目，"
                    "再新建项目。" % (MAX_PROJECTS, MAX_PROJECTS),
                    extra={"limit": MAX_PROJECTS},
                )
            row = self.server.database.create_project(token, name)
            if direction:
                self.server.database.update_project(row["id"], token, direction=direction)
            payload = self._payload(row["id"])
            payload["workspace_token"] = token
            self._json(201, payload)
            return
        if path == "/api/demo":
            body = self._read_json()
            token = self._workspace()
            if self.server.database.count_active_projects(token) >= MAX_PROJECTS:
                raise ApiError(
                    429, "project_limit",
                    "当前工作区已有 %d 个活跃项目（上限 %d 个）。请先删除不再需要的项目，"
                    "再创建示例项目。" % (MAX_PROJECTS, MAX_PROJECTS),
                    extra={"limit": MAX_PROJECTS},
                )
            payload = generate_demo(self.server.database, token, body.get("name"))
            payload.pop("token", None)
            payload["workspace_token"] = token
            self._json(201, payload)
            return
        if len(seg) == 5 and seg[:2] == ["api", "projects"] \
                and seg[3] == "papers" and seg[4] == "metadata":
            project = self._project(seg[2])
            self._import_metadata(project)
            return
        if len(seg) == 4 and seg[:2] == ["api", "projects"]:
            project = self._project(seg[2])
            action = seg[3]
            if action == "papers":
                self._upload(project)
                return
            if action == "analyze":
                self._analyze(project)
                return
            if action == "topics":
                body = self._read_json()
                gap_ids = body.get("gap_ids")
                if gap_ids is not None:
                    if not isinstance(gap_ids, list) or not all(isinstance(x, str) for x in gap_ids):
                        raise ApiError(400, "invalid_gap_ids", "gap_ids 必须是字符串数组。")
                    gap_ids = list(dict.fromkeys(gap_ids))
                    if not (1 <= len(gap_ids) <= 3):
                        raise ApiError(400, "invalid_gap_ids", "请选择 1–3 条正式缺口。")
                payload = self._payload(project["id"])
                gaps_by_id = {g["id"]: g for g in payload.get("gaps", [])}
                if gap_ids:
                    chosen = [gaps_by_id.get(gid) for gid in gap_ids]
                    if any(g is None for g in chosen):
                        raise ApiError(404, "gap_not_found", "所选缺口不存在，请刷新后重试。")
                    if any(not g["formal"] for g in chosen):
                        raise ApiError(
                            400, "hypothesis_not_selectable",
                            "待验证假设证据不足，不能生成正式选题。请补充文献形成正式缺口。",
                        )
                reset = summarize_topics_reset(payload)
                if reset["needs_confirmation"] and body.get("confirm_reset") is not True:
                    raise ApiError(
                        409, "needs_confirmation",
                        "项目已有论证卡或综述提纲。重新生成选题会清空这些下游成果：%s。"
                        "请确认后携带 confirm_reset=true 重试。"
                        % "；".join(reset["reset_items"]),
                        extra={
                            "needs_confirmation": True,
                            "confirm_field": "confirm_reset",
                            "reset_items": reset["reset_items"],
                            "reset_summary": reset["reset_summary"],
                        },
                    )
                _generate_topics_for_project(self.server.database, project["id"], gap_ids)
                self._json(200, self._payload(project["id"]))
                return
            if action == "argument":
                self._create_argument(project)
                return
            if action == "outline":
                # Consume/discard the body so the keep-alive connection stays in sync.
                self._read_json()
                payload = self._payload(project["id"])
                evidence_by_id = {e["id"]: e for e in payload.get("evidence", [])}
                outline = engine.build_outline(payload, evidence_by_id)
                if not outline:
                    raise ApiError(
                        400, "no_outline_evidence",
                        "当前没有可用于生成提纲的缺口证据。请先完成分析。",
                    )
                self.server.database.save_outline(project["id"], outline)
                self._json(200, self._payload(project["id"]))
                return
        if len(seg) == 3 and seg[:2] == ["api", "projects"] and seg[2] == "export":
            raise ApiError(405, "method_not_allowed", "导出请使用 GET。")
        if path.startswith("/api/"):
            raise ApiError(404, "not_found", "API 路径不存在。")
        raise ApiError(405, "method_not_allowed", "Method Not Allowed")

    def _dispatch_patch(self):
        path, seg, query = self._segments()
        if len(seg) == 3 and seg[:2] == ["api", "projects"]:
            body = self._read_json(required=True)
            name = None
            direction = None
            if "name" in body:
                name = clean_name(body.get("name"))
            if "direction" in body:
                direction = clean_direction(body.get("direction"))
            if name is None and direction is None:
                raise ApiError(400, "nothing_to_update", "没有可更新的字段。")
            project_row = self._project(seg[2])
            direction_changed = False
            if direction is not None:
                try:
                    old_direction = json.loads(project_row.get("direction_json") or "{}")
                except ValueError:
                    old_direction = {}
                direction_changed = any(
                    (old_direction.get(field) or "").strip() != (direction.get(field) or "").strip()
                    for field in DIRECTION_FIELDS
                )
            self.server.database.update_project(
                seg[2], self._workspace(), name=name, direction=direction
            )
            if direction_changed and self.server.database.has_derived_results(seg[2]):
                self.server.database.mark_project_stale(
                    seg[2], "研究方向已修改，当前结果待重算"
                )
            self._json(200, self._payload(seg[2]))
            return
        if len(seg) == 5 and seg[:2] == ["api", "projects"] and seg[3] == "papers":
            project = self._project(seg[2])
            paper = self.server.database.get_paper(project["id"], seg[4])
            if not paper:
                raise ApiError(404, "paper_not_found", "文献不存在。")
            body = self._read_json(required=True)
            fields = {}
            for key in ("title", "authors", "year", "venue", "doi", "abstract"):
                if key in body:
                    value = body.get(key)
                    if value is not None and not isinstance(value, (str, int)):
                        raise ApiError(400, "invalid_metadata", "元数据字段类型无效。")
                    fields[key] = value
            if "title" in fields and not str(fields.get("title") or "").strip():
                raise ApiError(400, "invalid_metadata", "标题不能为空。")
            if "year" in fields and fields.get("year") not in (None, ""):
                try:
                    year = int(str(fields["year"]).strip())
                except (TypeError, ValueError):
                    raise ApiError(400, "invalid_metadata", "年份必须是四位数字。")
                if not (1900 <= year <= 2100):
                    raise ApiError(400, "invalid_metadata", "年份必须在 1900–2100 之间。")
            if not fields:
                raise ApiError(400, "nothing_to_update", "没有可更新的元数据字段。")
            self.server.database.update_paper_metadata(paper["id"], fields)
            payload = self._payload(project["id"])
            payload["updated_paper_id"] = paper["id"]
            self._json(200, payload)
            return
        if len(seg) == 5 and seg[:2] == ["api", "projects"] and seg[3] == "gaps":
            body = self._read_json(required=True)
            self._project(seg[2])
            selected = body.get("selected") if "selected" in body else None
            note = body.get("note") if "note" in body else None
            if selected is not None and not isinstance(selected, bool):
                raise ApiError(400, "invalid_selected", "selected 必须是布尔值。")
            if note is not None:
                if not isinstance(note, str):
                    raise ApiError(400, "invalid_note", "备注必须是文本。")
                note = note.strip()[:1000]
            if selected is None and note is None:
                raise ApiError(400, "nothing_to_update", "没有可更新的字段。")
            ok = self.server.database.update_gap(
                seg[2], seg[4], selected=selected, note=note
            )
            if not ok:
                raise ApiError(404, "gap_not_found", "缺口不存在。")
            self._json(200, self._payload(seg[2]))
            return
        if len(seg) == 4 and seg[:2] == ["api", "projects"] and seg[3] == "outline":
            body = self._read_json(required=True)
            self._project(seg[2])
            outline = self.server.database.load_outline(seg[2])
            if not outline:
                raise ApiError(
                    400, "outline_missing",
                    "还没有综述提纲。请先生成提纲，再编辑章节。",
                )
            evidence_rows = self.server.database.load_evidence(seg[2])
            valid_ids = {ev["id"] for ev in evidence_rows}
            sections = clean_outline_sections(
                body.get("sections"), outline.get("sections") or [], valid_ids
            )
            ok = self.server.database.update_outline_sections(seg[2], sections)
            if not ok:
                raise ApiError(404, "outline_missing", "综述提纲不存在，请刷新后重试。")
            self._json(200, self._payload(seg[2]))
            return
        if len(seg) == 4 and seg[:2] == ["api", "projects"] and seg[3] == "argument":
            body = self._read_json(required=True)
            self._project(seg[2])
            argument = self.server.database.load_argument(seg[2])
            if not argument:
                raise ApiError(400, "argument_missing", "还没有论证卡，请先生成。")
            fields = {
                "topic_id": argument.get("topic_id"),
                "topic_title": argument.get("topic_title", ""),
                "gap_id": argument.get("gap_id"),
                "background": argument.get("background", ""),
                "gap": argument.get("gap", ""),
                "question": argument.get("question", ""),
                "method": argument.get("method", ""),
                "data": argument.get("data", ""),
                "contribution": argument.get("contribution", ""),
                "risk": argument.get("risk", ""),
                "references": argument.get("references", []),
                "notes": argument.get("notes", ""),
                "generated_at": argument.get("generated_at", ""),
            }
            for field in ARGUMENT_EDITABLE:
                if field in body:
                    if not isinstance(body[field], str):
                        raise ApiError(400, "invalid_argument", "论证卡字段必须是文本。")
                    fields[field] = body[field].strip()[:8000]
            self.server.database.update_argument_fields(seg[2], fields)
            self._json(200, self._payload(seg[2]))
            return
        if path.startswith("/api/"):
            raise ApiError(404, "not_found", "API 路径不存在。")
        raise ApiError(405, "method_not_allowed", "Method Not Allowed")

    def _dispatch_delete(self):
        path, seg, query = self._segments()
        if path == "/api/workspace":
            token = self._workspace()
            result = self.server.database.delete_workspace_projects(token)
            files_removed = 0
            for project_id in result["project_ids"]:
                files_dir = os.path.join(
                    self.server.database.data_dir, "files", project_id
                )
                if os.path.isdir(files_dir):
                    files_removed += sum(
                        len(files) for _, _, files in os.walk(files_dir)
                    )
                    shutil.rmtree(files_dir, ignore_errors=True)
            counts = dict(result["counts"])
            counts["files"] = files_removed
            receipt = self._deletion_receipt(
                "当前工作区的全部项目：项目记录、PDF 文件、逐页文本、证据、缺口、"
                "候选选题、论证卡与综述提纲", counts,
            )
            response = {"ok": True, "deletion_receipt": receipt}
            response.update(self._receipt_fields(receipt))
            self._json(200, response)
            return
        if len(seg) == 4 and seg[:2] == ["api", "projects"] and seg[3] == "analysis":
            project = self._project(seg[2])
            counts = self.server.database.delete_analysis(project["id"])
            counts.update({"projects": 0, "papers": 0, "pages": 0, "files": 0})
            payload = self._payload(project["id"])
            receipt = self._deletion_receipt(
                "本次分析结果：证据、缺口、候选选题、论证卡、综述提纲；"
                "保留文献与方向设定", counts,
            )
            payload["deletion_receipt"] = receipt
            payload.update(self._receipt_fields(receipt))
            self._json(200, payload)
            return
        if len(seg) == 3 and seg[:2] == ["api", "projects"]:
            project = self._project(seg[2])
            counts = self.server.database.project_counts(seg[2])
            files_dir = os.path.join(self.server.database.data_dir, "files", seg[2])
            files_removed = 0
            if os.path.isdir(files_dir):
                files_removed = sum(len(files) for _, _, files in os.walk(files_dir))
            ok = self.server.database.delete_project(seg[2], self._workspace())
            if not ok:
                raise ApiError(404, "project_not_found", "项目不存在。")
            shutil.rmtree(files_dir, ignore_errors=True)
            counts["files"] = files_removed
            receipt = self._deletion_receipt(
                "项目“%s”：项目记录、PDF、逐页文本、证据、缺口、选题、论证卡、提纲"
                % (project.get("name") or "未命名项目"), counts,
            )
            response = {
                "ok": True,
                "deleted_project_id": seg[2],
                "deletion_receipt": receipt,
            }
            response.update(self._receipt_fields(receipt))
            self._json(200, response)
            return
        if len(seg) == 5 and seg[:2] == ["api", "projects"] and seg[3] == "papers":
            project = self._project(seg[2])
            paper = self.server.database.get_paper(project["id"], seg[4])
            if not paper:
                raise ApiError(404, "paper_not_found", "文献不存在。")
            info = self.server.database.delete_paper(project["id"], seg[4])
            if info is None:
                raise ApiError(404, "paper_not_found", "文献不存在。")
            if paper.get("path"):
                try:
                    os.remove(paper["path"])
                except OSError:
                    pass
            counts = {
                "projects": 0,
                "papers": 1,
                "pages": int(paper.get("page_count") or 0),
                "evidence": int(info.get("deleted_evidence") or 0),
                "gaps": 0,
                "topics": 0,
                "arguments": 0,
                "outlines": 0,
                "files": 1 if paper.get("path") else 0,
            }
            payload = self._payload(project["id"])
            receipt = self._deletion_receipt(
                "文献“%s”及其证据；保留其余文献与结果，项目标记为待重算"
                % (paper.get("filename") or paper.get("title") or "未命名文献"),
                counts,
            )
            payload["deletion_receipt"] = receipt
            payload.update(self._receipt_fields(receipt))
            payload["paper_deletion"] = {
                "paper_id": paper["id"],
                "was_parsed": bool(info.get("was_parsed")),
            }
            self._json(200, payload)
            return
        if path.startswith("/api/"):
            raise ApiError(404, "not_found", "API 路径不存在。")
        raise ApiError(405, "method_not_allowed", "Method Not Allowed")

    # -- analysis ---------------------------------------------------------
    def _analyze(self, project):
        body = self._read_json()
        current = self._payload(project["id"])
        reset = summarize_derived_for_reset(current)
        if reset["needs_confirmation"] and body.get("confirm_reset") is not True:
            raise ApiError(
                409, "needs_confirmation",
                "项目已有分析或选题等派生结果。重新分析会重算这些内容：%s。"
                "默认会尽量保留你的缺口勾选/备注、已编辑论证卡与仍有效的提纲章节；"
                "请确认后携带 confirm_reset=true 重试。"
                % "；".join(reset["reset_items"]),
                extra={
                    "needs_confirmation": True,
                    "confirm_field": "confirm_reset",
                    "reset_items": reset["reset_items"],
                    "reset_summary": reset["reset_summary"],
                    "preserve_items": reset["preserve_items"],
                    "preserve_edits_default": True,
                },
            )
        stored_direction = {}
        try:
            stored_direction = json.loads(project.get("direction_json") or "{}")
        except ValueError:
            pass
        if "direction" in body:
            direction = clean_direction(body.get("direction"))
            self.server.database.update_project(
                project["id"], self._workspace(), direction=direction
            )
        else:
            direction = stored_direction
        token = self._workspace()
        lock = workspace_analysis_lock(token)
        if not lock.acquire(blocking=False):
            raise ApiError(
                429, "analysis_in_progress",
                "当前工作区已有分析任务在运行。请等待其完成后再试；"
                "同一工作区同一时间只允许 1 个分析任务。",
                extra={"retry_after": 5},
            )
        parsed = [
            p for p in self.server.database.list_papers(project["id"])
            if p["status"] == "parsed"
        ]
        start_job(project["id"], len(parsed))

        def job_update(**fields):
            update_job(project["id"], **fields)

        preserve = body.get("preserve_edits", True) is not False
        try:
            analysis_meta = analyze_project(
                self.server.database, project["id"], direction,
                job_update=job_update, preserve_edits=preserve,
            )
        except ApiError as exc:
            finish_job(project["id"], "error", exc.message)
            raise
        except Exception:
            log_exception(self.server.database.data_dir)
            finish_job(project["id"], "error", "分析失败")
            raise ApiError(
                500, "analysis_failed",
                "分析失败；已保留原始文献，请重试或检查 PDF。",
            )
        finally:
            lock.release()
        partial = bool(analysis_meta.get("partial"))
        update_job(
            project["id"], state="done", stage="done", progress=100,
            partial=partial,
            message=analysis_meta.get("partial_reason") or "分析完成",
            processed_papers=analysis_meta.get("paper_count", len(parsed)),
            total_papers=analysis_meta.get("total_paper_count", len(parsed)),
            eta_seconds=0,
        )
        payload = self._payload(project["id"])
        payload["partial"] = partial
        payload["partial_reason"] = analysis_meta.get("partial_reason") or ""
        payload["preserved_edits"] = analysis_meta.get(
            "preserved_edits",
            {"applied": preserve, "messages": []},
        )
        payload["analysis_progress"] = public_job(project["id"])
        self._json(200, payload)

    # -- papers: file / page / metadata ----------------------------------
    def _paper_file(self, project_id, paper_id):
        project = self._project(project_id)
        paper = self.server.database.get_paper(project["id"], paper_id)
        if not paper:
            raise ApiError(404, "paper_not_found", "文献不存在。")
        if not paper.get("path"):
            raise ApiError(
                404, "file_not_found",
                "该文献为摘要级题录，没有 PDF 文件。请上传全文后再定位原文。",
            )
        if not os.path.isfile(paper["path"]):
            raise ApiError(404, "file_not_found", "PDF 文件缺失，请重新上传该文献。")
        if not paper["path"].endswith(".pdf.enc"):
            raise ApiError(
                500, "decryption_failed",
                "该 PDF 仍为旧版明文存储。请重启服务完成 v0.9.2 加密迁移后再打开；"
                "不会回退为明文读取。",
            )
        data = self.server.database.crypto.decrypt_file(paper["path"])
        filename = paper.get("filename") or "document.pdf"
        headers = {
            "Content-Disposition": "inline; filename=\"document.pdf\"; filename*=UTF-8''%s"
            % quote(filename, safe=""),
            "Accept-Ranges": "none",
        }
        self._send(200, data, "application/pdf", extra_headers=headers)

    def _paper_page(self, project_id, paper_id, page_raw):
        project = self._project(project_id)
        paper = self.server.database.get_paper(project["id"], paper_id)
        if not paper:
            raise ApiError(404, "paper_not_found", "文献不存在。")
        try:
            page_no = int(str(page_raw))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_page", "页码必须是整数。")
        pages = self.server.database.get_pages(paper["id"])
        if not pages:
            raise ApiError(
                404, "no_pages",
                "该文献没有逐页文本（摘要级题录或未解析成功），无法定位原文。",
            )
        page = next((p for p in pages if int(p["page_no"]) == page_no), None)
        if not page:
            raise ApiError(
                404, "page_not_found",
                "第 %d 页不存在；该文献共 %d 页。" % (page_no, len(pages)),
            )
        self._json(200, {
            "paper_id": paper["id"],
            "page_no": page_no,
            "page_count": paper.get("page_count") or len(pages),
            "text": page.get("text") or "",
        })

    def _import_metadata(self, project):
        body = self._read_json(required=True)
        title = str(body.get("title") or "").strip()
        if not title:
            raise ApiError(400, "invalid_metadata", "题录至少需要标题。")
        title = title[:500]
        authors = str(body.get("authors") or "").strip()[:1000]
        venue = str(body.get("venue") or "").strip()[:300]
        doi = str(body.get("doi") or "").strip()[:200]
        abstract = str(body.get("abstract") or "").strip()[:5000]
        year_value = body.get("year")
        year = None
        if year_value not in (None, ""):
            try:
                year = int(str(year_value).strip())
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_metadata", "年份必须是四位数字。")
            if not (1900 <= year <= 2100):
                raise ApiError(400, "invalid_metadata", "年份必须在 1900–2100 之间。")
        papers = self.server.database.list_papers(project["id"])
        incoming = {
            "title": title,
            "authors": authors,
            "year": year,
            "venue": venue,
            "doi": doi,
            "abstract": abstract,
        }
        if doi:
            duplicate = self.server.database.find_paper_by_doi(project["id"], doi)
            if duplicate:
                self.server.database.merge_paper_metadata(duplicate["id"], incoming)
                payload = self._payload(project["id"])
                payload["duplicate"] = True
                payload["merged_into"] = duplicate["id"]
                self._json(200, payload)
                return
        candidates = []
        for paper in papers:
            ratio = db.title_similarity(
                title, paper.get("title") or paper.get("filename") or ""
            )
            if ratio > 0.9:
                candidates.append({
                    "paper_id": paper["id"],
                    "candidate_title": paper.get("title") or paper.get("filename") or "",
                    "similarity": round(ratio, 3),
                    "filename": paper.get("filename") or "",
                })
        if candidates:
            candidates.sort(key=lambda item: -item["similarity"])
            merge_paper_id = str(body.get("merge_paper_id") or "").strip()
            if merge_paper_id:
                target = next(
                    (p for p in papers if p["id"] == merge_paper_id), None
                )
                if not target:
                    raise ApiError(404, "paper_not_found", "要合并的文献不存在。")
                self.server.database.merge_paper_metadata(target["id"], incoming)
                payload = self._payload(project["id"])
                payload["duplicate"] = True
                payload["merged_into"] = target["id"]
                self._json(200, payload)
                return
            if body.get("confirm_similar") is not True:
                raise ApiError(
                    409, "similar_title",
                    "题录标题与已有文献高度相似（>0.9）。请确认合并到已有条目，"
                    "或保留为两条独立记录。",
                    extra={
                        "similar_title": candidates,
                        "candidates": candidates,
                        "confirm_field": "confirm_similar",
                        "merge_field": "merge_paper_id",
                    },
                )
        if len(papers) >= MAX_PAPERS:
            raise ApiError(
                400, "too_many_papers",
                "每个项目最多 %d 篇文献；请先移除部分文献再添加题录。" % MAX_PAPERS,
                extra={"max_papers": MAX_PAPERS, "existing_papers": len(papers)},
            )
        paper_id = self.server.database.add_paper(
            project["id"], "", title, None, status="metadata",
            authors=authors, year=year, venue=venue, doi=doi, abstract=abstract,
            source_type="metadata", size_bytes=0,
            metadata={"imported": "metadata", "unverified": True},
        )
        payload = self._payload(project["id"])
        payload["created_paper_id"] = paper_id
        payload["source_type"] = "metadata"
        self._json(201, payload)

    # -- upload -----------------------------------------------------------
    @staticmethod
    def _cleanup_temp(entries):
        for entry in entries:
            temp_path = entry.get("temp_path")
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    def _upload(self, project):
        content_type = (self.headers.get("Content-Type") or "").lower()
        if "multipart/form-data" not in content_type:
            raise ApiError(400, "invalid_upload", "请使用 multipart/form-data 上传 PDF。")
        length_header = self.headers.get("Content-Length")
        try:
            content_length = int(length_header or "0")
        except ValueError:
            raise ApiError(400, "invalid_upload", "Content-Length 无效。")
        if content_length <= 0:
            raise ApiError(400, "invalid_upload", "请求中没有任何文件。")
        if content_length > MAX_REQUEST_BYTES:
            raise ApiError(413, "request_too_large", "本次上传请求过大，请分批上传。")
        try:
            form = cgi.FieldStorage(
                fp=self.rfile,
                headers=self.headers,
                environ={
                    "REQUEST_METHOD": "POST",
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                    "CONTENT_LENGTH": str(content_length),
                },
                keep_blank_values=True,
            )
        except Exception as exc:
            raise ApiError(
                400, "invalid_upload", "无法解析上传请求：%s" % safe_io_error(exc)
            )
        file_items = []
        if getattr(form, "list", None):
            for item in form.list:
                if getattr(item, "filename", None):
                    file_items.append(item)
        elif getattr(form, "filename", None):
            file_items.append(form)
        if not file_items:
            raise ApiError(400, "no_files", "没有收到 PDF 文件。请选择至少 1 个 .pdf 文件。")

        def form_value(name):
            try:
                value = form.getvalue(name)
            except Exception:
                return ""
            if isinstance(value, list):
                return value[0] if value else ""
            return value or ""

        confirm_similar = str(form_value("confirm_similar")).lower() in (
            "1", "true", "yes", "on",
        )
        merge_paper_id = str(form_value("merge_paper_id") or "").strip()
        existing = self.server.database.list_papers(project["id"])
        if len(existing) + len(file_items) > MAX_PAPERS:
            self.close_connection = True
            raise ApiError(
                400, "too_many_papers",
                "每个项目最多 %d 篇文献；当前已有 %d 篇，本次选择 %d 个文件。"
                "请分批上传或先移除文件。" % (MAX_PAPERS, len(existing), len(file_items)),
                extra={"max_papers": MAX_PAPERS, "existing_papers": len(existing)},
            )
        project_files = os.path.join(self.server.database.data_dir, "files", project["id"])
        try:
            os.makedirs(project_files, exist_ok=True)
        except OSError as exc:
            raise ApiError(
                507, "storage_error",
                "本地存储不可用：%s。请检查磁盘空间/写权限后重试。"
                % safe_io_error(exc),
            )
        usage = self.server.database.project_usage(project["id"])
        errors = []
        duplicates = []
        merged = []
        staged = []
        staged_size = 0
        staged_pages = 0
        retry_parsed = 0

        for item in file_items:
            display_name = sanitize_filename(item.filename, "document.pdf")
            if not display_name.lower().endswith(".pdf"):
                errors.append({
                    "filename": display_name,
                    "message": "仅支持 .pdf 文件；该文件未保存。",
                    "code": "invalid_type",
                })
                continue
            temp_path = os.path.join(
                project_files, "upload_%s.part" % secrets.token_hex(8)
            )
            size = 0
            digest = hashlib.sha256()
            head = b""
            too_large = False
            try:
                fd = os.open(
                    temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
                with os.fdopen(fd, "wb") as out:
                    while True:
                        chunk = item.file.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            too_large = True
                            break
                        if len(head) < 2048:
                            head += chunk[:2048 - len(head)]
                        digest.update(chunk)
                        out.write(chunk)
            except OSError as exc:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                raise ApiError(
                    507, "storage_error",
                    "写入上传文件失败：%s。请检查磁盘空间后重试。"
                    % safe_io_error(exc),
                )
            except Exception as exc:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": "读取上传文件失败：%s" % safe_io_error(exc),
                    "code": "upload_failed",
                })
                continue
            if too_large:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": "文件超过 50MB，未保存。请压缩或拆分。",
                    "code": "file_too_large",
                })
                continue
            if size == 0:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": "文件为空（0 字节），未保存。",
                    "code": "empty_file",
                })
                continue
            if b"%PDF-" not in head:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": "文件内容不是有效 PDF；未保存。",
                    "code": "not_pdf",
                })
                continue
            sha = digest.hexdigest()
            duplicate = self.server.database.find_paper_by_hash(project["id"], sha)
            if duplicate:
                if duplicate.get("status") != "parsed":
                    # Re-uploading a failed file retries parsing instead of
                    # silently merging into a broken entry.
                    pages, status, error = parse_pdf(temp_path)
                    metadata = extract_metadata(pages, display_name)
                    if status == "parsed":
                        old_path = duplicate.get("path") or ""
                        if old_path.endswith(".pdf.enc"):
                            final_path = old_path
                        else:
                            final_path = os.path.join(
                                project_files, duplicate["id"] + ".pdf.enc"
                            )
                        try:
                            self.server.database.crypto.encrypt_file(
                                temp_path, final_path
                            )
                        except crypto.CryptoError as exc:
                            try:
                                os.remove(temp_path)
                            except OSError:
                                pass
                            errors.append({
                                "filename": display_name,
                                "message": exc.message,
                                "code": exc.code,
                            })
                            continue
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                        self.server.database.upgrade_metadata_paper(
                            duplicate["id"], final_path, display_name, display_name,
                            len(pages), size, sha, pages, metadata,
                            title=metadata["title"] or duplicate.get("title"),
                        )
                        if old_path and old_path != final_path:
                            try:
                                os.remove(old_path)
                            except OSError:
                                pass
                        retry_parsed += 1
                        duplicates.append({
                            "filename": display_name,
                            "merged_into": duplicate["id"],
                            "merged_title": duplicate.get("title") or display_name,
                            "reason": "retry_reparse",
                        })
                    else:
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                        self.server.database.update_paper_parse(
                            duplicate["id"], len(pages), status, error
                        )
                        duplicates.append({
                            "filename": display_name,
                            "merged_into": duplicate["id"],
                            "merged_title": duplicate.get("title") or display_name,
                            "reason": "retry_reparse_failed",
                        })
                        errors.append({
                            "filename": display_name,
                            "message": error or "重试解析仍未成功。",
                            "code": "parse_failed",
                        })
                    continue
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                existing_meta = extract_metadata(
                    self.server.database.get_pages(duplicate["id"]),
                    duplicate.get("filename") or display_name,
                )
                existing_meta["title"] = (
                    existing_meta.get("title")
                    or os.path.splitext(display_name)[0]
                )
                self.server.database.merge_paper_metadata(
                    duplicate["id"], existing_meta
                )
                duplicates.append({
                    "filename": display_name,
                    "merged_into": duplicate["id"],
                    "merged_title": duplicate.get("title") or duplicate.get("filename"),
                    "reason": "sha256",
                })
                continue
            if usage["size_bytes"] + staged_size + size > MAX_PROJECT_BYTES:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": "加入该文件后项目总大小将超过 300MB（当前 %.1fMB）。"
                    "请移除文献或压缩后重试。"
                    % ((usage["size_bytes"] + staged_size) / (1024.0 * 1024.0)),
                    "code": "project_size_limit",
                })
                continue
            pages, status, error = parse_pdf(temp_path)
            metadata = extract_metadata(pages, display_name)
            new_pages = len(pages) if status == "parsed" else 0
            if metadata.get("doi"):
                doi_duplicate = self.server.database.find_paper_by_doi(
                    project["id"], metadata["doi"]
                )
                if doi_duplicate:
                    if doi_duplicate.get("status") == "parsed" or status != "parsed":
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                        self.server.database.merge_paper_metadata(
                            doi_duplicate["id"], metadata
                        )
                        duplicates.append({
                            "filename": display_name,
                            "merged_into": doi_duplicate["id"],
                            "merged_title": (
                                doi_duplicate.get("title")
                                or doi_duplicate.get("filename")
                            ),
                            "reason": "doi",
                        })
                        continue
                    if usage["page_count"] + staged_pages + new_pages > MAX_PROJECT_PAGES:
                        try:
                            os.remove(temp_path)
                        except OSError:
                            pass
                        errors.append({
                            "filename": display_name,
                            "message": "合并后将超过 %d 页；请拆分或移除文献后重试。"
                            % MAX_PROJECT_PAGES,
                            "code": "project_page_limit",
                        })
                        continue
                    staged.append({
                        "display_name": display_name,
                        "temp_path": temp_path,
                        "sha256": sha,
                        "size": size,
                        "status": status,
                        "error": error,
                        "pages": pages,
                        "metadata": metadata,
                        "title": metadata["title"],
                        "merge_into": doi_duplicate["id"],
                        "merge_reason": "doi",
                        "merge_ratio": 1.0,
                    })
                    staged_size += size
                    staged_pages += new_pages
                    continue
            if usage["page_count"] + staged_pages + new_pages > MAX_PROJECT_PAGES:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": "加入该文件后项目总页数将超过 %d 页（该文件 %d 页，"
                    "当前 %d 页）。请拆分或移除文献后重试。"
                    % (MAX_PROJECT_PAGES, new_pages, usage["page_count"] + staged_pages),
                    "code": "project_page_limit",
                })
                continue
            staged.append({
                "display_name": display_name,
                "temp_path": temp_path,
                "sha256": sha,
                "size": size,
                "status": status,
                "error": error,
                "pages": pages,
                "metadata": metadata,
                "title": metadata["title"],
                "merge_into": "",
            })
            staged_size += size
            staged_pages += new_pages

        accepted = []
        similar_candidates = []
        for entry in staged:
            if entry.get("merge_into"):
                accepted.append(entry)
                continue
            best = None
            if entry["status"] == "parsed":
                for paper in existing:
                    ratio = db.title_similarity(
                        entry["title"], paper.get("title") or paper.get("filename") or ""
                    )
                    if ratio > 0.9 and (best is None or ratio > best[0]):
                        best = (ratio, paper)
            if best is None:
                accepted.append(entry)
                continue
            ratio, paper = best
            if merge_paper_id and paper["id"] == merge_paper_id:
                entry["merge_into"] = paper["id"]
                entry["merge_ratio"] = ratio
                accepted.append(entry)
            elif confirm_similar:
                accepted.append(entry)
            else:
                similar_candidates.append({
                    "filename": entry["display_name"],
                    "title": entry["title"],
                    "paper_id": paper["id"],
                    "candidate_title": paper.get("title") or paper.get("filename") or "",
                    "similarity": round(ratio, 3),
                })
        if similar_candidates:
            self._cleanup_temp(staged)
            raise ApiError(
                409, "similar_title",
                "以下文件标题与已有文献高度相似（>0.9）：%s。"
                "请选择“合并到已有文献”或“保留两者”后重试。"
                % "；".join(item["filename"] for item in similar_candidates[:3]),
                extra={
                    "similar_title": similar_candidates,
                    "candidates": similar_candidates,
                    "confirm_field": "confirm_similar",
                    "merge_field": "merge_paper_id",
                    "upload_errors": errors,
                },
            )

        new_entries = [entry for entry in accepted if not entry.get("merge_into")]
        if len(existing) + len(new_entries) > MAX_PAPERS:
            self._cleanup_temp(accepted)
            raise ApiError(
                400, "too_many_papers",
                "每个项目最多 %d 篇文献；当前已有 %d 篇，本次将新增 %d 篇。"
                "请分批上传、合并到已有文献或先移除文件。"
                % (MAX_PAPERS, len(existing), len(new_entries)),
                extra={"max_papers": MAX_PAPERS, "existing_papers": len(existing)},
            )

        # Re-check project quotas against the latest committed state so a
        # concurrent upload cannot push the project past 300MB / 1500 pages.
        existing_by_id = {paper["id"]: paper for paper in existing}
        quota_size_delta = 0
        quota_page_delta = 0
        for entry in accepted:
            target = existing_by_id.get(entry.get("merge_into"))
            if target and target.get("status") == "parsed":
                continue  # duplicate of an already parsed paper: no bytes/pages added
            target_size = int((target or {}).get("size_bytes") or 0)
            quota_size_delta += max(0, int(entry["size"]) - target_size)
            if entry["status"] == "parsed":
                quota_page_delta += len(entry["pages"])
        latest_usage = self.server.database.project_usage(project["id"])
        final_size = latest_usage["size_bytes"] + quota_size_delta
        final_pages = latest_usage["page_count"] + quota_page_delta
        if final_size > MAX_PROJECT_BYTES or final_pages > MAX_PROJECT_PAGES:
            self._cleanup_temp(accepted)
            if final_pages > MAX_PROJECT_PAGES:
                raise ApiError(
                    422, "project_page_limit",
                    "提交前校验失败：项目总页数将达到 %d 页，超过上限 %d 页。"
                    "请拆分或移除文献后重试。" % (final_pages, MAX_PROJECT_PAGES),
                    extra={"project_pages": final_pages, "limit": MAX_PROJECT_PAGES},
                )
            raise ApiError(
                422, "project_size_limit",
                "提交前校验失败：项目总大小将达到 %.1fMB，超过 300MB 上限。"
                "请移除文献或压缩后重试。"
                % (final_size / (1024.0 * 1024.0)),
                extra={"project_size_bytes": final_size, "limit": MAX_PROJECT_BYTES},
            )

        saved_count = 0
        parsed_count = retry_parsed
        for entry in accepted:
            display_name = entry["display_name"]
            if entry.get("merge_into"):
                target = self.server.database.get_paper(
                    project["id"], entry["merge_into"]
                )
                if not target:
                    self._cleanup_temp([entry])
                    errors.append({
                        "filename": display_name,
                        "message": "要合并的文献已不存在，未保存。",
                        "code": "paper_not_found",
                    })
                    continue
                if (
                    (target.get("status") != "parsed" or target.get("source_type") == "metadata")
                    and entry["status"] == "parsed"
                ):
                    old_path = target.get("path") or ""
                    if old_path.endswith(".pdf.enc"):
                        final_path = old_path
                    else:
                        final_path = os.path.join(
                            project_files, target["id"] + ".pdf.enc"
                        )
                    try:
                        self.server.database.crypto.encrypt_file(
                            entry["temp_path"], final_path
                        )
                    except crypto.CryptoError as exc:
                        try:
                            os.remove(entry["temp_path"])
                        except OSError:
                            pass
                        errors.append({
                            "filename": display_name,
                            "message": exc.message,
                            "code": exc.code,
                        })
                        continue
                    try:
                        os.remove(entry["temp_path"])
                    except OSError:
                        pass
                    self.server.database.upgrade_metadata_paper(
                        target["id"], final_path, display_name, display_name,
                        len(entry["pages"]), entry["size"], entry["sha256"],
                        entry["pages"], entry["metadata"], title=entry["title"],
                    )
                    if old_path and old_path != final_path:
                        try:
                            os.remove(old_path)
                        except OSError:
                            pass
                    parsed_count += 1
                else:
                    self.server.database.merge_paper_metadata(
                        target["id"], entry["metadata"]
                    )
                    try:
                        os.remove(entry["temp_path"])
                    except OSError:
                        pass
                merged.append({
                    "filename": display_name,
                    "merged_into": target["id"],
                    "merged_title": target.get("title") or target.get("filename"),
                    "similarity": round(entry.get("merge_ratio", 1.0), 3),
                    "reason": entry.get("merge_reason") or "title",
                })
                saved_count += 1
                continue
            paper_id = db.new_id("paper_")
            final_path = os.path.join(project_files, paper_id + ".pdf.enc")
            try:
                self.server.database.crypto.encrypt_file(
                    entry["temp_path"], final_path
                )
            except crypto.CryptoError as exc:
                try:
                    os.remove(entry["temp_path"])
                except OSError:
                    pass
                errors.append({
                    "filename": display_name,
                    "message": exc.message,
                    "code": exc.code,
                })
                continue
            try:
                os.remove(entry["temp_path"])
            except OSError:
                pass
            metadata = entry["metadata"]
            self.server.database.add_paper(
                project["id"], display_name, entry["title"], entry["sha256"],
                status=entry["status"], error=entry["error"],
                stored_name=display_name, path=final_path,
                page_count=len(entry["pages"]), paper_id=paper_id,
                authors=metadata["authors"], year=metadata["year"],
                venue=metadata["venue"], doi=metadata["doi"],
                abstract=metadata["abstract"], source_type="pdf",
                size_bytes=entry["size"], metadata=metadata,
            )
            if entry["status"] == "parsed":
                self.server.database.save_pages(paper_id, entry["pages"])
                parsed_count += 1
            else:
                errors.append({
                    "filename": display_name,
                    "message": entry["error"] or "该 PDF 未能解析。",
                    "code": "parse_failed",
                })
            saved_count += 1

        if not staged and not duplicates and not merged and errors:
            first = errors[0]
            code = first.get("code")
            if code in ("project_size_limit", "project_page_limit"):
                raise ApiError(
                    422, code, first["message"], extra={"upload_errors": errors},
                )
            if code == "storage_error":
                raise ApiError(
                    507, "storage_error", first["message"],
                    extra={"upload_errors": errors},
                )
            if code in ("encryption_failed", "decryption_failed", "integrity_error",
                        "key_unavailable", "key_mismatch"):
                raise ApiError(
                    500, code, first["message"],
                    extra={"upload_errors": errors},
                )
            raise ApiError(
                400, "upload_failed", first["message"], extra={"upload_errors": errors},
            )
        if saved_count == 0 and not duplicates and not merged:
            first = errors[0] if errors else {"message": "文件上传失败。"}
            code = first.get("code")
            status = 422 if code in ("project_size_limit", "project_page_limit") else (
                507 if code == "storage_error" else (
                    500 if code in ("encryption_failed", "decryption_failed",
                                    "integrity_error", "key_unavailable",
                                    "key_mismatch") else 400
                )
            )
            raise ApiError(
                status, code or "upload_failed", first["message"],
                extra={"upload_errors": errors},
            )
        if parsed_count:
            if self.server.database.has_derived_results(project["id"]):
                self.server.database.mark_project_stale(
                    project["id"], "新增文献，现有结果待重算"
                )
            else:
                self.server.database.mark_project_status(
                    project["id"], "papers_ready"
                )
        if saved_count and not parsed_count and errors:
            errors.append({
                "filename": "—",
                "message": "本次文件均未解析成功；可移除失败文件或换文本层 PDF 后重试。",
                "code": "all_failed",
            })
        payload = self._payload(project["id"])
        payload["upload_errors"] = errors
        payload["duplicates"] = duplicates
        payload["merged"] = merged
        doi_merged = [item for item in merged if item.get("reason") == "doi"]
        if duplicates or doi_merged:
            payload["duplicate"] = True
            payload["merged_into"] = (
                duplicates[0]["merged_into"] if duplicates
                else doi_merged[0]["merged_into"]
            )
        self._json(200, payload)

    # -- argument ---------------------------------------------------------
    def _create_argument(self, project):
        body = self._read_json(required=True)
        topic_id = body.get("topic_id")
        if not isinstance(topic_id, str) or not topic_id:
            raise ApiError(400, "invalid_topic_id", "请选择一个候选选题。")
        topic = self.server.database.get_topic(project["id"], topic_id)
        if not topic:
            raise ApiError(404, "topic_not_found", "候选选题不存在，请刷新后重试。")
        gap = self.server.database.get_gap(project["id"], topic["gap_id"])
        if not gap:
            raise ApiError(404, "gap_not_found", "选题对应的缺口不存在。")
        if not gap["formal"]:
            raise ApiError(
                400, "hypothesis_not_selectable",
                "待验证假设不能作为正式选题。请补充文献形成正式缺口。",
            )
        existing = self.server.database.load_argument(project["id"])
        if existing and existing.get("topic_id") == topic_id:
            self._json(200, self._payload(project["id"]))
            return
        evidence_rows = self.server.database.load_evidence(project["id"])
        evidence_by_id = {e["id"]: e for e in evidence_rows}
        fields = engine.build_argument(gap, topic, evidence_by_id)
        self.server.database.save_argument(project["id"], topic_id, gap["id"], fields)
        self._json(200, self._payload(project["id"]))

    # -- export -----------------------------------------------------------
    def _export(self, project_id, query):
        self._project(project_id)
        kind = (query.get("kind") or ["report"])[0]
        if kind not in {"report", "evidence", "audit", "outline"}:
            raise ApiError(
                400, "invalid_export_kind",
                "导出类型必须是 report、evidence、audit 或 outline。",
            )
        project = self._payload(project_id)
        project["generation"] = generation_info(self._workspace())
        try:
            if kind == "report":
                markdown = engine.build_report(project)
                suffix = "最终选题报告"
            elif kind == "evidence":
                markdown = engine.build_evidence_table(project)
                suffix = "证据结论表"
            elif kind == "outline":
                markdown = engine.build_outline_markdown(project)
                suffix = "综述提纲"
            else:
                markdown = engine.build_audit(project)
                suffix = "审计包"
        except ValueError as exc:
            raise ApiError(400, "export_unavailable", str(exc))
        filename = safe_export_name(project.get("name"), suffix)
        ascii_name = "PaperGap_%s_%s.md" % (kind, datetime.now().strftime("%Y%m%d"))
        encoded = quote(filename, safe="")
        headers = {
            "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s"
            % (ascii_name, encoded),
            "X-Filename": encoded,
        }
        self._send(
            200, markdown.encode("utf-8"), "text/markdown; charset=utf-8",
            extra_headers=headers,
        )

    # -- static -----------------------------------------------------------
    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        if path.startswith("/api"):
            raise ApiError(404, "not_found", "页面不存在。")
        relative = path.lstrip("/")
        if ".." in relative.split("/") or relative.startswith("."):
            self._plain(404, "页面不存在。")
            return
        full = os.path.realpath(os.path.join(WEB_DIR, relative))
        if not full.startswith(os.path.realpath(WEB_DIR) + os.sep) and full != os.path.realpath(WEB_DIR):
            self._plain(404, "页面不存在。")
            return
        if not os.path.isfile(full):
            self._plain(404, "页面不存在。")
            return
        content_type = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {
            "application/javascript", "application/json", "image/svg+xml",
        }:
            content_type += "; charset=utf-8"
        try:
            with open(full, "rb") as handle:
                data = handle.read()
        except OSError:
            self._plain(500, "页面读取失败。")
            return
        self._send(200, data, content_type)

    def _plain(self, status, message):
        body = (message + "\n").encode("utf-8")
        self._send(status, body, "text/plain; charset=utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="PaperGap Research MVP server")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="port (default: 8765; 0 chooses a free port)")
    parser.add_argument(
        "--data-dir", default=os.path.join(BASE_DIR, "data"),
        help="SQLite and uploaded files directory",
    )
    parser.add_argument(
        "--no-tls", action="store_true",
        help="disable HTTPS for loopback debugging only; does not satisfy PRD 6.4",
    )
    args = parser.parse_args(argv)
    try:
        database = db.Database(args.data_dir)
        pdf_report = database.migrate_pdf_files()
    except crypto.CryptoError as exc:
        print(
            "Storage encryption: FAILED [%s] - %s" % (exc.code, exc.message),
            file=sys.stderr,
        )
        return 1
    except Exception as exc:
        print(
            "Storage initialization failed: %s" % public_error_text(exc),
            file=sys.stderr,
        )
        return 1
    try:
        ensure_samples()
    except Exception as exc:
        print("Sample PDFs: NOT AVAILABLE - %s" % public_error_text(exc))
    parser_info = ensure_parser()
    if parser_info.get("available"):
        print("PDF parser: ready")
    else:
        print(
            "PDF parser: NOT AVAILABLE - %s"
            % public_error_text(parser_info.get("error"))
        )
    tls_state = None
    if not args.no_tls:
        try:
            tls_state = tls.ensure_tls_state(args.data_dir)
        except tls.TLSConfigError as exc:
            print("TLS: FAILED - %s" % exc, file=sys.stderr)
            return 1
    try:
        httpd = AppServer(
            (args.host, args.port), Handler, database, tls_state=tls_state
        )
    except OSError as exc:
        print("Cannot start server: %s" % exc, file=sys.stderr)
        return 1
    if tls_state is not None:
        try:
            httpd.socket = tls_state.context.wrap_socket(
                httpd.socket, server_side=True
            )
        except Exception:
            httpd.server_close()
            print(
                "TLS: FAILED - 无法在监听 socket 上启用 TLS。服务未启动，"
                "不会降级为 HTTP。",
                file=sys.stderr,
            )
            return 1
    host, port = httpd.server_address[:2]
    print("PaperGap Research MVP %s" % APP_VERSION)
    print("Open: %s://%s:%s/" % (httpd.scheme, host, port))
    if tls_state is not None:
        info = tls_state.cert_info
        print(
            "Transport: HTTPS (self-signed; SAN %s; expires %s; SHA256 %s)"
            % (", ".join(info.get("san") or []), info.get("not_after") or "?",
               info.get("sha256_fingerprint") or "?")
        )
    else:
        print(
            "WARNING: --no-tls enabled. HTTP is for loopback debugging only; "
            "do not use over untrusted networks and do not claim PRD 6.4 compliance."
        )
    print(
        "Data: local encrypted storage (AES-256-CBC+HMAC-SHA256; key_source=%s; "
        "key_protected=%s)"
        % (database.crypto.key_source, int(bool(database.crypto.key_protected)))
    )
    if pdf_report.get("migrated") or pdf_report.get("plaintext_removed"):
        print(
            "Migration: %d PDF(s) encrypted; %d plaintext copy(ies) removed."
            % (pdf_report.get("migrated", 0), pdf_report.get("plaintext_removed", 0))
        )
    print("Offline rule engine: %s (%s)" % (engine.MODEL_LABEL, engine.RULESET_VERSION))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())


