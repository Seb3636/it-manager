"""Streaming encryption for backup archives.

Format (".enc"):  MAGIC(8) | salt(16) | nonce_prefix(8) | { len(4, big endian) | AES-256-GCM ciphertext+tag } ...
Key = scrypt(password, salt, n=2^15, r=8, p=1). Chunk nonce = prefix || counter(4). The last chunk is
authenticated with AAD b"last" so truncated files are detected. Standalone decryption: tools/decrypt_backup.py
"""
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"ITMBAK1\0"
CHUNK = 1024 * 1024


class BackupCryptoError(Exception):
    pass


def _key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode())


def encrypt_file(src: str, dst: str, password: str):
    salt, prefix = os.urandom(16), os.urandom(8)
    aes = AESGCM(_key(password, salt))
    size = os.path.getsize(src)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fo.write(MAGIC + salt + prefix)
        counter, done = 0, 0
        while True:
            block = fi.read(CHUNK)
            done += len(block)
            last = done >= size
            ct = aes.encrypt(prefix + struct.pack(">I", counter), block, b"last" if last else b"")
            fo.write(struct.pack(">I", len(ct)) + ct)
            counter += 1
            if last:
                break


def is_encrypted(path: str) -> bool:
    with open(path, "rb") as f:
        return f.read(8) == MAGIC


def decrypt_file(src: str, dst: str, password: str):
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        if fi.read(8) != MAGIC:
            raise BackupCryptoError("Keine verschlüsselte IT-Manager-Sicherung")
        salt, prefix = fi.read(16), fi.read(8)
        aes = AESGCM(_key(password, salt))
        counter = 0
        while True:
            head = fi.read(4)
            if len(head) < 4:
                raise BackupCryptoError("Datei unvollständig (abgeschnitten)")
            ct = fi.read(struct.unpack(">I", head)[0])
            nonce = prefix + struct.pack(">I", counter)
            last = fi.peek(1) == b"" if hasattr(fi, "peek") else False
            try:
                pt = aes.decrypt(nonce, ct, b"last" if last else b"")
            except Exception:  # noqa: BLE001
                raise BackupCryptoError("Falsches Passwort oder beschädigte Datei") from None
            fo.write(pt)
            counter += 1
            if last:
                return
