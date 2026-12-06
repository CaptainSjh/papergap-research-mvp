"""Local TLS support for the PaperGap Research MVP.

Default startup is HTTPS.  A self-signed RSA-2048 certificate is generated on
first use with the system ``openssl`` CLI under ``<data-dir>/tls/``.  The
certificate covers ``localhost`` and ``127.0.0.1``.  The private key is mode
0600 and is never exported through the API.

Cleartext HTTP is only available via the explicit ``--no-tls`` debug flag; it
does not satisfy the PRD security acceptance criteria.
"""

from __future__ import annotations

import os
import re
import shutil
import ssl
import subprocess
import tempfile

CERT_FILE = "cert.pem"
KEY_FILE = "key.pem"
TLS_DAYS = 397
REQUIRED_SAN_DNS = "localhost"
REQUIRED_SAN_IP = "127.0.0.1"
OPENSSL_CONFIG = """[req]
distinguished_name=dn
x509_extensions=v3_req
prompt=no
[dn]
CN=PaperGap Research Local
[v3_req]
subjectAltName=@alt_names
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
[alt_names]
DNS.1=localhost
IP.1=127.0.0.1
"""


class TLSConfigError(Exception):
    """TLS setup failure.  Callers must abort instead of falling back to HTTP."""


class TLSState:
    def __init__(self, context, cert_info):
        self.context = context
        self.cert_info = cert_info
        self.scheme = "https"


def _openssl_path():
    path = shutil.which("openssl") or "/usr/bin/openssl"
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        raise TLSConfigError(
            "找不到系统 openssl，无法生成/加载本地 TLS 证书。请安装或修复 openssl；"
            "服务不会自动降级为 HTTP。"
        )
    return path


def _run(openssl, args, timeout=120):
    try:
        return subprocess.run(
            [openssl] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except Exception:
        raise TLSConfigError(
            "调用系统 openssl 失败。请检查 openssl 是否可用；服务未启动，"
            "不会降级为 HTTP。"
        )


def _certificate_info(openssl, cert_path):
    proc = _run(openssl, ["x509", "-in", cert_path, "-noout", "-text"])
    if proc.returncode != 0:
        return None
    text = (proc.stdout or b"").decode("utf-8", "replace")
    info = {
        "self_signed": True,
        "subject": "",
        "san": [],
        "not_after": "",
        "sha256_fingerprint": "",
    }
    match = re.search(r"(?m)^\s*Subject:\s*(.+)$", text)
    if match:
        info["subject"] = match.group(1).strip()
    match = re.search(r"(?m)^\s*Not After\s*:\s*(.+)$", text)
    if match:
        info["not_after"] = match.group(1).strip()
    fingerprint = _run(
        openssl, ["x509", "-in", cert_path, "-noout", "-fingerprint", "-sha256"]
    )
    if fingerprint.returncode == 0:
        fp_text = (fingerprint.stdout or b"").decode("utf-8", "replace")
        match = re.search(r"SHA256 Fingerprint=([0-9A-Fa-f:]+)", fp_text)
        if match:
            info["sha256_fingerprint"] = match.group(1).strip()
    match = re.search(
        r"X509v3 Subject Alternative Name:\s*\n\s*(.+)", text
    )
    if match:
        info["san"] = [
            item.strip() for item in match.group(1).split(",") if item.strip()
        ]
    return info


def _san_is_complete(info):
    if not info:
        return False
    san = info.get("san") or []
    has_dns = any(item.lower() in ("dns:localhost", "dns: localhost") for item in san)
    has_ip = any(item.replace(" ", "").lower() in ("ipaddress:127.0.0.1", "ip:127.0.0.1")
                 for item in san)
    return has_dns and has_ip


def _cert_not_expired(openssl, cert_path):
    proc = _run(openssl, ["x509", "-in", cert_path, "-noout", "-checkend", "0"])
    return proc.returncode == 0


def _generate(openssl, cert_dir, cert_path, key_path):
    key_tmp = key_path + ".tmp"
    cert_tmp = cert_path + ".tmp"
    config_path = None
    try:
        os.makedirs(cert_dir, exist_ok=True)
        config_fd, config_path = tempfile.mkstemp(
            prefix="openssl-", suffix=".cnf", dir=cert_dir
        )
        with os.fdopen(config_fd, "w", encoding="utf-8") as handle:
            handle.write(OPENSSL_CONFIG)
        os.chmod(config_path, 0o600)
        for stale in (key_tmp, cert_tmp):
            try:
                os.remove(stale)
            except OSError:
                pass
        proc = _run(
            openssl,
            [
                "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                "-days", str(TLS_DAYS), "-keyout", key_tmp, "-out", cert_tmp,
                "-config", config_path,
            ],
        )
        if proc.returncode != 0 or not os.path.isfile(key_tmp) or not os.path.isfile(cert_tmp):
            raise TLSConfigError(
                "自签名 TLS 证书生成失败。请确认系统 openssl 支持 req -x509，"
                "且数据目录可写；服务不会降级为 HTTP。"
            )
        os.chmod(key_tmp, 0o600)
        os.chmod(cert_tmp, 0o644)
        os.replace(key_tmp, key_path)
        os.replace(cert_tmp, cert_path)
        os.chmod(key_path, 0o600)
        os.chmod(cert_path, 0o644)
    except OSError:
        raise TLSConfigError(
            "无法写入 TLS 证书/私钥。请检查数据目录与 tls/ 子目录写权限；"
            "服务不会降级为 HTTP。"
        )
    finally:
        for path in (config_path, key_tmp, cert_tmp):
            if not path:
                continue
            try:
                os.remove(path)
            except OSError:
                pass


def ensure_tls_state(data_dir):
    """Create/reuse the local certificate and return a TLSState.

    Raises TLSConfigError on any failure; callers must not start a cleartext
    server as a fallback.
    """
    openssl = _openssl_path()
    cert_dir = os.path.join(os.path.abspath(data_dir), "tls")
    cert_path = os.path.join(cert_dir, CERT_FILE)
    key_path = os.path.join(cert_dir, KEY_FILE)
    need_generate = not (os.path.isfile(cert_path) and os.path.isfile(key_path))
    if not need_generate:
        if not _cert_not_expired(openssl, cert_path):
            need_generate = True
        else:
            info = _certificate_info(openssl, cert_path)
            if not _san_is_complete(info):
                need_generate = True
    if need_generate:
        _generate(openssl, cert_dir, cert_path, key_path)
    else:
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            raise TLSConfigError(
                "无法把 TLS 私钥权限设置为 0600。请检查数据目录权限；服务不会启动。"
            )
    info = _certificate_info(openssl, cert_path)
    if not info or not _san_is_complete(info):
        raise TLSConfigError(
            "TLS 证书缺少 localhost / 127.0.0.1 SAN。请删除数据目录下的 tls/ 后重试；"
            "服务不会降级为 HTTP。"
        )
    if not _cert_not_expired(openssl, cert_path):
        raise TLSConfigError(
            "TLS 证书已过期且无法自动替换。请检查系统时间与数据目录写权限后重试。"
        )
    try:
        mode = os.stat(key_path).st_mode
    except OSError:
        raise TLSConfigError("无法读取 TLS 私钥文件状态；服务不会启动。")
    if mode & 0o077:
        raise TLSConfigError(
            "TLS 私钥权限不是 0600。请修正权限后重试；服务不会启动。"
        )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        context.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError):
        pass
    try:
        context.load_cert_chain(cert_path, key_path)
    except (OSError, ssl.SSLError):
        raise TLSConfigError(
            "TLS 证书与私钥无法加载（可能不匹配或已损坏）。请删除数据目录下的 tls/ "
            "后重试；服务不会降级为 HTTP。"
        )
    return TLSState(context, info)
