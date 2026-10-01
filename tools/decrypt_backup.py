#!/usr/bin/env python3
"""Decrypt an encrypted IT-Manager backup (*.enc) without a running IT-Manager.

    pip install cryptography
    python3 decrypt_backup.py itm-config-20261001-0300.tar.gz.enc backup.tar.gz
"""
import getpass
import struct
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"ITMBAK1\0"


def main(src, dst):
    password = getpass.getpass("Backup-Passwort: ")
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        if fi.read(8) != MAGIC:
            sys.exit("Keine verschlüsselte IT-Manager-Sicherung")
        salt, prefix = fi.read(16), fi.read(8)
        aes = AESGCM(Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode()))
        counter = 0
        while True:
            head = fi.read(4)
            if len(head) < 4:
                sys.exit("Datei unvollständig")
            ct = fi.read(struct.unpack(">I", head)[0])
            last = fi.peek(1) == b""
            try:
                fo.write(aes.decrypt(prefix + struct.pack(">I", counter), ct, b"last" if last else b""))
            except Exception:
                sys.exit("Falsches Passwort oder beschädigte Datei")
            counter += 1
            if last:
                break
    print(f"Entschlüsselt: {dst}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
