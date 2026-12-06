"""Static encryption for the PaperGap Research MVP.

Design (v0.9.2):
- Master key: ``PAPERGAP_DATA_KEY`` (hex, base64 or passphrase) or
  ``<data-dir>/.pg_key`` (32 random bytes, mode 0600).
- Payload encryption: system ``openssl enc -aes-256-cbc -pbkdf2 -salt -md sha256``
  with the master key supplied via ``-pass file:`` / ``-pass env:`` (never on the
  command line).
- Integrity: encrypt-then-MAC.  A separate HMAC-SHA256 key is derived from the
  master key with HKDF-SHA256; the MAC covers a version marker plus the complete
  OpenSSL output (salt + ciphertext).  Decryption verifies the MAC before
  invoking OpenSSL.
- Text values use the ``enc1:`` prefix and base64.  Binary files use a
  ``PGENC1`` header + 32-byte MAC + OpenSSL output.
- Legacy plaintext (no ``enc1:`` prefix) is accepted on read for migration
  only; all writes are encrypted.

Nothing here logs or returns key material.  Errors never contain the key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import shutil
import subprocess
import threading
from collections import OrderedDict

TEXT_PREFIX = "enc1:"
BINARY_HEADER = b"PGENC1"
MAC_LEN = 32
KEY_FILE_NAME = ".pg_key"
KEY_ENV_NAME = "PAPERGAP_DATA_KEY"
KEY_CHECK_VALUE = "pg-key-check-v1"
PBKDF2_SALT = b"PaperGapResearch/static-master-key/v1"
PBKDF2_ITERATIONS = 120000
HEX_KEY_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class CryptoError(Exception):
    """Encryption/storage error with a stable public code and safe message."""

    def __init__(self, code, message, status=500):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _hkdf_sha256(master, info, length=32):
    """RFC 5869 HKDF-SHA256 with a fixed application salt."""
    salt = b"PaperGapResearch/hkdf/v1/salt"
    prk = hmac.new(salt, master, hashlib.sha256).digest()
    okm = b""
    block = b""
    counter = 1
    while len(okm) < length:
        block = hmac.new(
            prk, block + info + bytes((counter,)), hashlib.sha256
        ).digest()
        okm += block
        counter += 1
    return okm[:length]


def _decode_env_key(raw):
    value = (raw or "").strip()
    if not value:
        raise CryptoError(
            "key_unavailable",
            "PAPERGAP_DATA_KEY 已设置但为空。请提供 32 字节密钥（hex/base64）"
            "或非空口令，或取消该环境变量以使用本地密钥文件。",
        )
    if HEX_KEY_RE.match(value):
        return bytes.fromhex(value)
    try:
        decoded = base64.b64decode(value, validate=True)
        if len(decoded) == 32:
            return decoded
    except (ValueError, TypeError):
        pass
    # Arbitrary passphrase: derive a stable 32-byte master key.
    return hashlib.pbkdf2_hmac(
        "sha256", value.encode("utf-8"), PBKDF2_SALT, PBKDF2_ITERATIONS, 32
    )


def _read_key_file(path):
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        raise CryptoError(
            "key_unavailable",
            "无法读取本地数据密钥文件。请检查数据目录权限，或恢复原密钥。",
        )
    text = raw.decode("ascii", "ignore").strip()
    if len(raw) == 32:
        return raw
    if HEX_KEY_RE.match(text):
        return bytes.fromhex(text)
    try:
        decoded = base64.b64decode(text, validate=True)
        if len(decoded) == 32:
            return decoded
    except (ValueError, TypeError):
        pass
    raise CryptoError(
        "key_unavailable",
        "本地数据密钥文件格式无效。请恢复原密钥文件；删除或替换会导致已加密数据"
        "无法解密。",
    )


def _write_private(path, data):
    """Atomically write ``data`` with mode 0600."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    temp = os.path.join(directory, ".tmp-%s-%s" % (os.path.basename(path), secrets.token_hex(6)))
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


class CryptoManager:
    def __init__(self, data_dir):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.openssl = shutil.which("openssl") or "/usr/bin/openssl"
        if not (os.path.isfile(self.openssl) and os.access(self.openssl, os.X_OK)):
            raise CryptoError(
                "openssl_unavailable",
                "找不到系统 openssl，无法启用静态加密。请安装/修复系统 openssl 后重试；"
                "本服务不会降级为明文存储。",
            )
        env_value = os.environ.get(KEY_ENV_NAME)
        if env_value is not None:
            self.key_source = "env"
            self.master_key = _decode_env_key(env_value)
            self.key_protected = True
            self.key_path = None
        else:
            self.key_source = "file"
            self.key_path = os.path.join(self.data_dir, KEY_FILE_NAME)
            if os.path.exists(self.key_path):
                self.master_key = _read_key_file(self.key_path)
                try:
                    os.chmod(self.key_path, 0o600)
                except OSError:
                    raise CryptoError(
                        "key_unavailable",
                        "无法把本地数据密钥文件权限设置为 0600。请检查数据目录权限；"
                        "本服务不会在密钥权限不可控时继续运行。",
                    )
            else:
                self.master_key = os.urandom(32)
                try:
                    _write_private(self.key_path, self.master_key)
                except OSError:
                    raise CryptoError(
                        "key_unavailable",
                        "无法创建本地数据密钥文件。请检查数据目录写权限；"
                        "本服务不会降级为明文存储。",
                    )
            try:
                mode = os.stat(self.key_path).st_mode
                self.key_protected = (mode & 0o077) == 0
            except OSError:
                self.key_protected = False
            if not self.key_protected:
                raise CryptoError(
                    "key_unavailable",
                    "本地数据密钥文件权限不是 0600。请修正权限后重试；"
                    "本服务不会在密钥权限不可控时继续运行。",
                )
        self.mac_key = _hkdf_sha256(self.master_key, b"pg-hmac-v1")
        # Bounded in-process plaintext cache for text fields.  It avoids
        # thousands of OpenSSL subprocesses when one request saves and then
        # immediately reloads the same project.  Ciphertexts are unique and
        # the cache is cleared when the process restarts.
        self._cache_lock = threading.Lock()
        self._text_cache = OrderedDict()
        self._cache_limit = 50000

    # -- public status -----------------------------------------------------
    @property
    def scheme(self):
        return "AES-256-CBC+HMAC-SHA256"

    def health_info(self):
        return {
            "storage_encryption": True,
            "encryption": self.scheme,
            "key_source": self.key_source,
            "key_protected": bool(self.key_protected),
        }

    # -- primitives --------------------------------------------------------
    def _pass_args(self):
        if self.key_source == "env":
            # openssl reads the value from the inherited environment; it never
            # appears in argv or in our logs.
            return ["-pass", "env:%s" % KEY_ENV_NAME]
        return ["-pass", "file:%s" % self.key_path]

    def _mac(self, blob):
        return hmac.new(
            self.mac_key, BINARY_HEADER + b"\x00" + blob, hashlib.sha256
        ).digest()

    def _cache_get(self, token):
        with self._cache_lock:
            value = self._text_cache.get(token)
            if value is not None:
                self._text_cache.move_to_end(token)
            return value

    def _cache_put(self, token, plaintext):
        with self._cache_lock:
            self._text_cache[token] = plaintext
            self._text_cache.move_to_end(token)
            while len(self._text_cache) > self._cache_limit:
                self._text_cache.popitem(last=False)

    def _openssl_encrypt(self, plaintext):
        cmd = [
            self.openssl, "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-md", "sha256",
        ] + self._pass_args()
        try:
            proc = subprocess.run(
                cmd, input=plaintext, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=120,
            )
        except Exception:
            raise CryptoError(
                "encryption_failed",
                "静态加密失败：无法调用系统 openssl。请检查系统组件后重试；"
                "本服务不会写入明文。",
            )
        if proc.returncode != 0:
            raise CryptoError(
                "encryption_failed",
                "静态加密失败（openssl 返回非零状态）。请检查磁盘空间与系统 openssl；"
                "本次写入未完成，未降级为明文。",
            )
        return proc.stdout

    def _openssl_decrypt(self, ciphertext):
        cmd = [
            self.openssl, "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-md", "sha256",
        ] + self._pass_args()
        try:
            proc = subprocess.run(
                cmd, input=ciphertext, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=120,
            )
        except Exception:
            raise CryptoError(
                "decryption_failed",
                "静态解密失败：无法调用系统 openssl。请检查系统组件；"
                "不会回退为明文读取。",
            )
        if proc.returncode != 0:
            raise CryptoError(
                "decryption_failed",
                "静态解密失败：密文损坏或密钥不匹配。请恢复正确的数据密钥后重试；"
                "不会回退为明文读取。",
            )
        return proc.stdout

    # -- text --------------------------------------------------------------
    @staticmethod
    def is_encrypted_text(value):
        return isinstance(value, str) and value.startswith(TEXT_PREFIX)

    def encrypt_text(self, value):
        if value is None:
            return None
        if not isinstance(value, str):
            value = str(value)
        blob = self._openssl_encrypt(value.encode("utf-8"))
        token = BINARY_HEADER + self._mac(blob) + blob
        encoded = TEXT_PREFIX + base64.b64encode(token).decode("ascii")
        self._cache_put(encoded, value)
        return encoded

    def decrypt_text(self, value, *, legacy_plaintext=True):
        if value is None:
            return None
        if not isinstance(value, str):
            raise CryptoError("decryption_failed", "加密字段类型无效，无法解密。")
        if not value.startswith(TEXT_PREFIX):
            if legacy_plaintext:
                return value
            raise CryptoError(
                "decryption_failed",
                "该字段不是加密格式。请先运行 v0.9.2 数据迁移，或恢复备份。",
            )
        cached = self._cache_get(value)
        if cached is not None:
            return cached
        raw = self._decode_token(value[len(TEXT_PREFIX):])
        plaintext = self.decrypt_bytes(raw).decode("utf-8")
        self._cache_put(value, plaintext)
        return plaintext

    # -- binary ------------------------------------------------------------
    @staticmethod
    def is_encrypted_bytes(value):
        return isinstance(value, (bytes, bytearray)) and bytes(value[:len(BINARY_HEADER)]) == BINARY_HEADER

    @staticmethod
    def _decode_token(encoded):
        try:
            raw = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, TypeError, UnicodeEncodeError):
            raise CryptoError(
                "decryption_failed",
                "密文编码无效，数据可能已损坏。请恢复备份或重新上传该文献。",
            )
        if len(raw) < len(BINARY_HEADER) + MAC_LEN:
            raise CryptoError(
                "decryption_failed",
                "密文长度异常，数据可能已损坏。请恢复备份或重新上传该文献。",
            )
        return raw

    def encrypt_bytes(self, plaintext):
        blob = self._openssl_encrypt(plaintext)
        return BINARY_HEADER + self._mac(blob) + blob

    def decrypt_bytes(self, data):
        if not self.is_encrypted_bytes(data):
            raise CryptoError(
                "decryption_failed",
                "文件不是 v0.9.2 加密格式（缺少 PGENC1 头）。请先完成数据迁移；"
                "不会回退为明文读取。",
            )
        raw = bytes(data)
        mac = raw[len(BINARY_HEADER):len(BINARY_HEADER) + MAC_LEN]
        blob = raw[len(BINARY_HEADER) + MAC_LEN:]
        expected = self._mac(blob)
        if not hmac.compare_digest(mac, expected):
            raise CryptoError(
                "integrity_error",
                "数据完整性校验失败（HMAC-SHA256 不匹配）。文件可能被篡改或损坏；"
                "请恢复备份或重新上传，未返回明文。",
            )
        return self._openssl_decrypt(blob)

    # -- files -------------------------------------------------------------
    def encrypt_file(self, source_path, target_path):
        try:
            with open(source_path, "rb") as handle:
                plaintext = handle.read()
        except OSError:
            raise CryptoError(
                "storage_error",
                "读取待加密文件失败。请检查文件是否存在及读取权限。",
            )
        encrypted = self.encrypt_bytes(plaintext)
        try:
            _write_private(target_path, encrypted)
        except OSError:
            raise CryptoError(
                "storage_error",
                "写入加密文件失败。请检查磁盘空间与数据目录写权限。",
            )

    def decrypt_file(self, path):
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            raise CryptoError(
                "storage_error",
                "读取加密文件失败。请检查文件是否存在及读取权限。",
            )
        return self.decrypt_bytes(data)
