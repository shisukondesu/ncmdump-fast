"""Copyright (c) 2026 ncmdump-fast contributors.

Licensed under the MIT License. See LICENSE.

This file contains an optimized batch driver built on top of the unmodified
`ncmdump-py` package (https://github.com/ww-rm/ncmdump-py, MIT). All NetEase NCM
key derivation, AES unpadding, and RC4 key-box generation are performed by the
upstream library; this module only vectorizes the final XOR stream and adds
batch/CLI ergonomics. No upstream source code is copied here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
from ncmdump import NeteaseCloudMusicFile
from ncmdump.crypto import NCMRC4


NUM_SUFFIX = re.compile(r"\s\(\d+\)$")


def decrypt_audio_bytes(ncm: NeteaseCloudMusicFile) -> bytes:
    """Return the decrypted original audio stream, byte-for-byte.

    Correctness: the XOR result is identical to ncmdump-py's
    NCMRC4.decrypt(ncm._music_data_enc). The only change is that the
    256-byte cyclic key-box XOR is applied with a NumPy vectorized op
    instead of a per-byte Python loop.
    """
    enc = ncm._music_data_enc
    key_box = np.frombuffer(bytes(NCMRC4(ncm._rc4_key)._key_box), dtype=np.uint8)
    # Equivalent to `bytes(b ^ key_box[i % 256] for i, b in enumerate(enc))`.
    keystream = np.resize(key_box, len(enc))
    return (np.frombuffer(enc, dtype=np.uint8) ^ keystream).tobytes()


def safe_output_stem(original_stem: str) -> str:
    """Keep source names exactly; no metadata-derived names or rewrites."""
    return original_stem


def files_to_process(input_dir: Path, recursive: bool, skip_numbered: bool) -> list[Path]:
    it: Iterable[Path] = input_dir.rglob("*.ncm") if recursive else input_dir.glob("*.ncm")
    files = [p for p in it if p.is_file()]
    if skip_numbered:
        files = [p for p in files if not NUM_SUFFIX.search(p.stem)]
    return sorted(files)


def process_one(src: Path, out_dir: Path, verify: bool) -> dict:
    stem = safe_output_stem(src.stem)
    ncm = NeteaseCloudMusicFile(src).decrypt()
    fmt = (ncm._metadata.music_metadata.format or "flac").lower()
    # Guard against path characters from a malicious metadata format string.
    if not re.fullmatch(r"[a-z0-9]{2,5}", fmt):
        fmt = "bin"
    data = decrypt_audio_bytes(ncm)

    if verify:
        # Independent confirmation: compare against upstream's own decrypt.
        reference = NCMRC4(ncm._rc4_key).decrypt(ncm._music_data_enc)
        if reference != data:
            raise RuntimeError(f"vectorized decrypt mismatch for {src.name}")

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{stem}.{fmt}"
    if out.exists() and out.stat().st_size == len(data):
        return {"file": src.name, "status": "skipped", "output": out.name, "bytes": len(data)}
    out.write_bytes(data)
    return {"file": src.name, "status": "ok", "output": out.name, "bytes": len(data)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ncmdump-fast",
        description=(
            "Batch-convert NetEase Cloud Music .ncm files to their original "
            "audio (FLAC/MP3) using the upstream ncmdump-py library with a "
            "vectorized decryption step. No re-encoding."
        ),
    )
    parser.add_argument("input", nargs="?", default=".", help="folder containing .ncm files")
    parser.add_argument("-o", "--out", default="unlocked", help="output folder (default: ./unlocked)")
    parser.add_argument("-r", "--recursive", action="store_true", help="search subfolders too")
    parser.add_argument(
        "--skip-numbered",
        action="store_true",
        help="skip files whose names end with ' (1)', ' (2)', ...",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="also run the upstream per-byte decrypt to verify the vectorized result",
    )
    parser.add_argument("--json-log", help="write a JSON result log to this path")
    args = parser.parse_args(argv)

    src_dir = Path(args.input).expanduser().resolve()
    if not src_dir.is_dir():
        parser.error(f"not a directory: {src_dir}")
    out_dir = Path(args.out).expanduser().resolve()

    files = files_to_process(src_dir, args.recursive, args.skip_numbered)
    print(f"found {len(files)} .ncm file(s)", flush=True)

    results: list[dict] = []
    failed = 0
    for i, f in enumerate(files, 1):
        try:
            res = process_one(f, out_dir, args.verify)
            results.append(res)
            print(f"[{i}/{len(files)}] {res['status']} {res['output']} ({res['bytes']} bytes)", flush=True)
        except Exception as e:  # noqa: BLE001 - report per-file and continue
            failed += 1
            results.append({"file": f.name, "status": "failed", "error": str(e)})
            print(f"[{i}/{len(files)}] failed {f.name}: {e}", flush=True)

    if args.json_log:
        Path(args.json_log).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    print(f"done: ok={ok} skipped={skipped} failed={failed}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
