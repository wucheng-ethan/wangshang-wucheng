#!/usr/bin/env python3
"""Validate 武城二中 runtime files against Lumio Platform rules and build wangshang-wucheng-lumio.zip."""
import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "wangshang-wucheng-lumio.zip"
DEFAULT_NO_NETWORK_OUT = ROOT / "wangshang-wucheng-lumio-no-network.zip"

RUNTIME_FILES = ("index.html", "lumio.json")
ALLOWED_TOP_LEVEL_KEYS = frozenset({
    "entry",
    "engine",
    "multiplayer",
    "locales",
    "defaultLocale",
    "ds",
    "sdk",
    "network",
    "runtime",
    "sandbox",
    "data",
    "capabilities",
    "achievements",
    "milestones",
    "events",
})
ALLOWED_SANDBOX_FLAGS = frozenset({
    "allow-pointer-lock",
    "allow-orientation-lock",
    "allow-downloads",
})
CANONICAL_SDK_URL = "https://lumiogames.cn/sdk/v2.12.0/index.js"
CANONICAL_SDK_IMPORT = f"import {{ connectLumioFromLaunch }} from '{CANONICAL_SDK_URL}';"
WS_ORIGIN_LITERAL = 'const WUCHENG_WS_ORIGIN="https://lumio-ws.lumiogames.cn/g/wucheng";'
WS_ORIGIN_EMPTY_LITERAL = 'const WUCHENG_WS_ORIGIN="";'

LUMIO_ALLOWED_NAME = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff_.\-()@,' /]+$")
DYNAMIC_EVAL = re.compile(r"\b(?:eval\s*\(|new\s+Function\s*\()")
ROOT_REL = re.compile(r"""(?:src|href)\s*=\s*["']/(?!/)""", re.I)
RAW_URL = re.compile(r"\b(?:https?|wss?)://[^\s\"'`<>()\\]{1,500}", re.I)
SAFE_XML_NS = frozenset({
    "http://www.w3.org/1999/xhtml",
    "http://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "http://www.w3.org/XML/1998/namespace",
    "http://www.w3.org/2000/xmlns/",
})

MAX_ZIP_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 320 * 1024 * 1024
MAX_FILES = 5000


def validate_origin(raw: object) -> str:
    if not isinstance(raw, str) or len(raw) > 200:
        raise SystemExit(f"Invalid network.connect entry: {raw!r}")
    parsed = urlparse(raw)
    if parsed.scheme not in ("https", "wss"):
        raise SystemExit(f"network.connect origin must use https:// or wss://: {raw}")
    if parsed.username or parsed.password or parsed.port is not None:
        raise SystemExit(f"network.connect origin must not contain credentials or port: {raw}")
    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        raise SystemExit(f"network.connect origin must be exact origin root (no path/query): {raw}")
    if raw != f"{parsed.scheme}://{parsed.hostname}":
        raise SystemExit(f"network.connect origin must be lowercase canonical origin: {raw}")
    if not parsed.hostname or "*" in parsed.hostname or "." not in parsed.hostname:
        raise SystemExit(f"network.connect hostname invalid: {raw}")
    return raw


def validate_manifest(manifest: object) -> tuple[dict, set[str]]:
    if not isinstance(manifest, dict):
        raise SystemExit("lumio.json root must be a JSON object")
    unknown = set(manifest.keys()) - ALLOWED_TOP_LEVEL_KEYS
    if unknown:
        raise SystemExit(f"Unknown top-level keys in lumio.json: {sorted(unknown)}")
    if manifest.get("entry") != "index.html":
        raise SystemExit(f"lumio.json entry must be 'index.html', got {manifest.get('entry')!r}")
    if manifest.get("engine") is not False:
        raise SystemExit("lumio.json must declare engine: false")

    sandbox = manifest.get("sandbox")
    if sandbox is not None:
        if not isinstance(sandbox, list) or any(s not in ALLOWED_SANDBOX_FLAGS for s in sandbox):
            raise SystemExit(f"Invalid sandbox flags in lumio.json: {sandbox!r}")

    network = manifest.get("network")
    declared_origins: set[str] = set()
    if network is not None:
        if not isinstance(network, dict) or set(network.keys()) != {"connect"} or not isinstance(network["connect"], list):
            raise SystemExit(f"Invalid network block in lumio.json: {network!r}")
        for entry in network["connect"]:
            declared_origins.add(validate_origin(entry))

    data = manifest.get("data")
    if not isinstance(data, dict) or "resident" not in (data.get("slots") or {}):
        raise SystemExit("lumio.json must declare data.slots.resident")
    slot = data["slots"]["resident"]
    for req_key in ("maxBytes", "maxKeys", "maxDepth", "writer", "visibility"):
        if req_key not in slot:
            raise SystemExit(f"lumio.json data.slots.resident missing '{req_key}'")

    achievements = manifest.get("achievements")
    expected_achievements = {
        "stamp_gate",
        "stamp_axis",
        "stamp_office",
        "stamp_food",
        "stamp_gym",
        "stamp_all_five",
    }
    if not isinstance(achievements, dict) or not expected_achievements.issubset(achievements.keys()):
        raise SystemExit("lumio.json missing one or more required stamp achievements")
    for ach_id in expected_achievements:
        spec = achievements.get(ach_id)
        if not isinstance(spec, dict) or spec.get("writer") != "player":
            raise SystemExit(f"Invalid achievement declaration for {ach_id}: {spec!r}")

    return manifest, declared_origins


def build_runtime_files(root: Path, no_network: bool) -> dict[str, bytes]:
    if (root / "lumio-bootstrap.js").exists():
        raise SystemExit("Reserved file lumio-bootstrap.js must not exist in project root")

    for name in RUNTIME_FILES:
        path = root / name
        if not path.is_file():
            raise SystemExit(f"Missing required runtime file: {path}")

    manifest_raw = (root / "lumio.json").read_bytes()
    if manifest_raw.startswith(b"\xef\xbb\xbf"):
        raise SystemExit("lumio.json must be UTF-8 without BOM")
    manifest = json.loads(manifest_raw.decode("utf-8"))

    html_raw = (root / "index.html").read_bytes()
    if html_raw.startswith(b"\xef\xbb\xbf"):
        raise SystemExit("index.html must be UTF-8 without BOM")
    html_text = html_raw.decode("utf-8")

    if no_network:
        manifest = json.loads(json.dumps(manifest))
        manifest["network"] = {"connect": []}
        if WS_ORIGIN_LITERAL not in html_text:
            raise SystemExit("Expected WUCHENG_WS_ORIGIN declaration not found in index.html for --no-network mode")
        html_text = html_text.replace(WS_ORIGIN_LITERAL, WS_ORIGIN_EMPTY_LITERAL, 1)

    manifest, declared_origins = validate_manifest(manifest)
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    html_bytes = html_text.encode("utf-8")

    if "lumio-bootstrap.js" in html_text:
        raise SystemExit("index.html must not reference lumio-bootstrap.js (SDK 2.12 handles loading/errors)")
    if DYNAMIC_EVAL.search(html_text):
        raise SystemExit("Dynamic eval() or new Function() detected in index.html")
    if ROOT_REL.search(html_text):
        raise SystemExit("Root-relative src=/ or href=/ reference detected in index.html")

    if html_text.count(CANONICAL_SDK_IMPORT) != 1:
        raise SystemExit(f"Expected exactly 1 canonical SDK import in index.html: {CANONICAL_SDK_IMPORT}")
    if html_text.count(CANONICAL_SDK_URL) != 1:
        raise SystemExit("SDK CDN URL must appear ONLY inside the canonical ES module import statement")

    for match in RAW_URL.finditer(html_text):
        url_str = match.group(0)
        if url_str == CANONICAL_SDK_URL or url_str in SAFE_XML_NS:
            continue
        parsed = urlparse(url_str)
        origin = f"{parsed.scheme.lower()}://{parsed.hostname.lower()}" if parsed.hostname else ""
        if origin not in declared_origins:
            raise SystemExit(f"Undeclared URL found in index.html: {url_str} (origin={origin!r})")

    files: dict[str, bytes] = {
        "index.html": html_bytes,
        "lumio.json": manifest_bytes,
    }

    seen_lower: set[str] = set()
    for rel in files:
        if rel.startswith(".") or "/." in rel or ".." in rel or "\\" in rel:
            raise SystemExit(f"Disallowed path in ZIP: {rel}")
        if not LUMIO_ALLOWED_NAME.match(rel):
            raise SystemExit(f"Disallowed filename characters: {rel}")
        low = rel.lower()
        if low in seen_lower:
            raise SystemExit(f"Case-insensitive duplicate path: {rel}")
        seen_lower.add(low)

    total_bytes = sum(len(v) for v in files.values())
    if len(files) > MAX_FILES:
        raise SystemExit(f"Too many files: {len(files)} > {MAX_FILES}")
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit(f"Uncompressed size exceeds limit: {total_bytes} > {MAX_TOTAL_BYTES}")

    return files


def write_zip(out: Path, files: dict[str, bytes]) -> tuple[bytes, str]:
    staging = out.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(staging, "w") as zf:
            for rel, data in sorted(files.items()):
                info = zipfile.ZipInfo(rel)
                info.flag_bits |= 0x800  # UTF-8 filename flag
                info.external_attr = 0o100644 << 16
                zf.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        with zipfile.ZipFile(staging) as zf:
            if zf.testzip() is not None or set(zf.namelist()) != set(files):
                raise SystemExit("ZIP integrity verification failed")
            for rel, data in files.items():
                if zf.read(rel) != data:
                    raise SystemExit(f"ZIP content mismatch for {rel}")
        staging.replace(out)
    finally:
        if staging.exists():
            staging.unlink(missing_ok=True)

    raw = out.read_bytes()
    if len(raw) > MAX_ZIP_BYTES:
        raise SystemExit(f"ZIP exceeds 256 MiB limit: {len(raw)} bytes")
    return raw, hashlib.sha256(raw).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and build Lumio Platform ZIP for 武城二中.")
    parser.add_argument(
        "output",
        nargs="?",
        help="Optional output ZIP path (default: wangshang-wucheng-lumio.zip, or *-no-network.zip with --no-network).",
    )
    parser.add_argument(
        "-o",
        "--out",
        dest="out_opt",
        help="Optional output ZIP path.",
    )
    parser.add_argument(
        "--no-network",
        action="store_true",
        help="Build temporary single-player ZIP with network.connect=[] (for upload before WS whitelist rollout).",
    )
    args = parser.parse_args()

    out_arg = args.out_opt or args.output
    if out_arg:
        out = Path(out_arg).resolve()
    else:
        out = DEFAULT_NO_NETWORK_OUT if args.no_network else DEFAULT_OUT

    files = build_runtime_files(ROOT, no_network=args.no_network)
    raw, sha = write_zip(out, files)
    mode = "single-player (--no-network)" if args.no_network else "standard (with lumio-ws.lumiogames.cn)"
    print(f"Lumio ZIP ready [{mode}]: {out}")
    print(f"Entries: {', '.join(sorted(files))}")
    print(
        f"Files: {len(files)}, Uncompressed: {sum(len(v) for v in files.values())} B, "
        f"ZIP: {len(raw)} B ({len(raw) / (1024 * 1024):.2f} MiB)"
    )
    print(f"SHA256: {sha}")


if __name__ == "__main__":
    main()
