#!/usr/bin/env python3
"""Pure-Python equivalent of scripts/collect.sh for environments without the openssl CLI (e.g. Termux).

Downloads encrypted `results-*` artifacts from a GitHub Actions run, decrypts them
using the local RSA private key (`~/.mobile-agent-testers/<owner>_<repo>.pem` by default),
validates tar entries against path traversal and symlinks, and generates `SUMMARY.md`.

Usage:
  python3 scripts/collect_mobile.py <run_id> [private_key.pem] [out_dir]
"""
import argparse
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath
from typing import List, Optional

SALT_MAGIC = b"Salted__"
PBKDF2_ITERATIONS = 10000
CHUNK_SIZE = 65536


def _require_cryptography():
    try:
        from cryptography.hazmat.primitives import hashes, padding, serialization
        from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError as exc:
        raise RuntimeError(
            "Python 'cryptography' package is required (or install openssl-tool and use scripts/collect.sh)"
        ) from exc
    return hashes, padding, serialization, asym_padding, Cipher, algorithms, modes, PBKDF2HMAC


def decrypt_passphrase(priv_pem_bytes: bytes, key_bin_bytes: bytes) -> bytes:
    """Decrypt the RSA-OAEP (SHA-1 default, matching `openssl pkeyutl -pkeyopt rsa_padding_mode:oaep`) wrapped key."""
    hashes, _, serialization, asym_padding, *_ = _require_cryptography()
    private_key = serialization.load_pem_private_key(priv_pem_bytes, password=None)
    return private_key.decrypt(
        key_bin_bytes,
        asym_padding.OAEP(
            mgf=asym_padding.MGF1(algorithm=hashes.SHA1()),
            algorithm=hashes.SHA1(),
            label=None,
        ),
    )


def decrypt_aes_pbkdf2_file(enc_path: Path, out_path: Path, passphrase: bytes) -> None:
    """Decrypt an `openssl enc -aes-256-cbc -pbkdf2 -salt` file in streaming chunks."""
    hashes, padding, _, _, Cipher, algorithms, modes, PBKDF2HMAC = _require_cryptography()
    with enc_path.open("rb") as fin:
        header = fin.read(16)
        if len(header) < 16 or header[:8] != SALT_MAGIC:
            raise ValueError(f"{enc_path.name}: missing OpenSSL Salted__ header")
        salt = header[8:16]
        derived = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=48,
            salt=salt,
            iterations=PBKDF2_ITERATIONS,
        ).derive(passphrase)
        key, iv = derived[:32], derived[32:48]
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        unpadder = padding.PKCS7(128).unpadder()

        with out_path.open("wb") as fout:
            while True:
                chunk = fin.read(CHUNK_SIZE)
                if not chunk:
                    break
                pt = decryptor.update(chunk)
                if pt:
                    fout.write(unpadder.update(pt))
            tail = decryptor.finalize()
            fout.write(unpadder.update(tail) + unpadder.finalize())


def safe_extract_tgz(tgz_path: Path, dest_dir: Path) -> None:
    """Validate tar members against path escapes and links before extracting."""
    dest_resolved = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tgz_path, "r:gz") as tf:
        members = tf.getmembers()
        for m in members:
            if m.issym() or m.islnk():
                raise ValueError(f"Refusing archive {tgz_path.name}: contains link {m.name}")
            posix = PurePosixPath(m.name)
            if posix.is_absolute() or ".." in posix.parts:
                raise ValueError(f"Refusing archive {tgz_path.name}: path escapes output dir ({m.name})")
            target = (dest_resolved / m.name).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise ValueError(f"Refusing archive {tgz_path.name}: resolved path escapes output dir ({m.name})")
        for m in members:
            tf.extract(m, path=dest_resolved)


def _gh_repo_name(repo_arg: Optional[str]) -> str:
    if repo_arg:
        return repo_arg
    return subprocess.check_output(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        text=True,
    ).strip()


def _list_result_artifacts(repo: str, run_id: str) -> List[str]:
    out = subprocess.check_output(
        [
            "gh",
            "api",
            f"repos/{repo}/actions/runs/{run_id}/artifacts",
            "--paginate",
            "-q",
            '.artifacts[] | select(.expired | not) | .name | select(startswith("results-"))',
        ],
        text=True,
    )
    return [line.strip() for line in out.splitlines() if line.strip()]


def collect(run_id: str, priv_key_path: Optional[Path] = None, out_dir: Optional[Path] = None, repo: Optional[str] = None) -> Path:
    """Download, decrypt, validate, extract, and summarize a GitHub Actions run."""
    repo_name = _gh_repo_name(repo)
    priv = priv_key_path or (Path.home() / ".mobile-agent-testers" / f"{repo_name.replace('/', '_')}.pem")
    if not priv.is_file():
        raise FileNotFoundError(f"Private key not found: {priv}")
    priv_bytes = priv.read_bytes()

    out = out_dir or Path("runs") / run_id
    enc_root = out / "enc"
    if enc_root.exists():
        shutil.rmtree(enc_root)
    enc_root.mkdir(parents=True, exist_ok=True)

    artifacts = _list_result_artifacts(repo_name, run_id)
    for art in artifacts:
        subprocess.run(
            ["gh", "run", "download", run_id, "--repo", repo_name, "-n", art, "-D", str(enc_root / art)],
            check=True,
        )

    key_bins = sorted(enc_root.glob("*/*.key.bin"))
    if not key_bins:
        raise RuntimeError(
            f"No results to decrypt in run {run_id} (expired after 14 days, or the run is still going)"
        )

    scripts_dir = Path(__file__).resolve().parent
    for key_file in key_bins:
        name = key_file.name[:-len(".key.bin")]
        enc_dir = key_file.parent
        enc_tgz = enc_dir / f"{name}.tgz.enc"
        if not enc_tgz.is_file():
            raise FileNotFoundError(f"Missing encrypted archive: {enc_tgz}")

        passphrase = decrypt_passphrase(priv_bytes, key_file.read_bytes())
        tgz_path = enc_dir / f"{name}.tgz"
        try:
            decrypt_aes_pbkdf2_file(enc_tgz, tgz_path, passphrase)
            safe_extract_tgz(tgz_path, out / name)
        finally:
            if tgz_path.exists():
                tgz_path.unlink()

        agent_out = out / name / "results" / "agent-output.json"
        agent_err = out / name / "results" / "agent-errors.txt"
        if agent_out.is_file():
            subprocess.run(
                [sys.executable, str(scripts_dir / "agent_status.py"), str(agent_out), str(agent_err), name],
                check=False,
            )

    print(f"Decrypted into {out}")
    summary = subprocess.check_output(
        [sys.executable, str(scripts_dir / "summarize.py"), str(out)],
        text=True,
        encoding="utf-8",
    )
    summary_path = out / "SUMMARY.md"
    summary_path.write_text(summary, encoding="utf-8")
    print(f"Summary: {summary_path}")

    if os.environ.get("SUMMARY_WEBHOOK_URL"):
        subprocess.run([sys.executable, str(scripts_dir / "notify.py"), str(out)], check=False)

    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Download and decrypt run results without the openssl CLI.")
    parser.add_argument("run_id", help="GitHub Actions run ID")
    parser.add_argument("private_key", nargs="?", help="Optional path to private key .pem")
    parser.add_argument("out_dir", nargs="?", help="Optional output folder (default: runs/<run_id>)")
    parser.add_argument("--repo", help="Optional GitHub repo owner/name (default: current gh repo)")
    args = parser.parse_args(argv)

    try:
        collect(
            args.run_id,
            Path(args.private_key) if args.private_key else None,
            Path(args.out_dir) if args.out_dir else None,
            args.repo,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
