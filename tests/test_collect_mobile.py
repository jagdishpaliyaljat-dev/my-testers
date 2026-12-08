"""Tests for scripts/collect_mobile.py (pure-Python decryption & tar safety checks)."""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect_mobile  # noqa: E402

try:
    from cryptography.hazmat.primitives import hashes, padding, serialization
    from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False


def _make_tgz(files, links=()):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        for name, target in links:
            info = tarfile.TarInfo(name=name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tf.addfile(info)
    return buf.getvalue()


class CollectMobileSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_safe_extract_accepts_normal_files(self):
        tgz = self.tmp / "ok.tgz"
        tgz.write_bytes(_make_tgz([("results/ravi/report.md", b"ok\n")]))
        dest = self.tmp / "out"
        collect_mobile.safe_extract_tgz(tgz, dest)
        self.assertEqual((dest / "results/ravi/report.md").read_text(), "ok\n")

    def test_safe_extract_refuses_traversal_and_symlinks(self):
        bad_trav = self.tmp / "trav.tgz"
        bad_trav.write_bytes(_make_tgz([("../evil.txt", b"x")]))
        with self.assertRaises(ValueError):
            collect_mobile.safe_extract_tgz(bad_trav, self.tmp / "out1")

        bad_abs = self.tmp / "abs.tgz"
        bad_abs.write_bytes(_make_tgz([("/tmp/evil.txt", b"x")]))
        with self.assertRaises(ValueError):
            collect_mobile.safe_extract_tgz(bad_abs, self.tmp / "out2")

        bad_sym = self.tmp / "sym.tgz"
        bad_sym.write_bytes(_make_tgz([], links=[("results/link", "/etc/passwd")]))
        with self.assertRaises(ValueError):
            collect_mobile.safe_extract_tgz(bad_sym, self.tmp / "out3")


@unittest.skipUnless(HAS_CRYPTO, "needs cryptography package")
class CollectMobileCryptoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_round_trip_matches_openssl_format(self):
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        pub = priv.public_key()
        aes_pass = b"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

        # Encrypt passphrase with RSA-OAEP-SHA1 (matching `openssl pkeyutl -pkeyopt rsa_padding_mode:oaep`)
        key_bin = pub.encrypt(
            aes_pass,
            asym_padding.OAEP(
                mgf=asym_padding.MGF1(algorithm=hashes.SHA1()),
                algorithm=hashes.SHA1(),
                label=None,
            ),
        )
        self.assertEqual(collect_mobile.decrypt_passphrase(priv_pem, key_bin), aes_pass)

        # Encrypt tgz payload with OpenSSL `Salted__` PBKDF2-HMAC-SHA256 (10000 iter) + AES-256-CBC
        plain_tgz = _make_tgz([("results/ravi/findings.json", b'{"issues": []}')])
        salt = os.urandom(8)
        derived = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=48,
            salt=salt,
            iterations=10000,
        ).derive(aes_pass)
        padder = padding.PKCS7(128).padder()
        padded = padder.update(plain_tgz) + padder.finalize()
        enc = Cipher(algorithms.AES(derived[:32]), modes.CBC(derived[32:48])).encryptor()
        enc_path = self.tmp / "ravi.tgz.enc"
        enc_path.write_bytes(b"Salted__" + salt + enc.update(padded) + enc.finalize())

        dec_path = self.tmp / "ravi.tgz"
        collect_mobile.decrypt_aes_pbkdf2_file(enc_path, dec_path, aes_pass)
        self.assertEqual(dec_path.read_bytes(), plain_tgz)


if __name__ == "__main__":
    unittest.main()
