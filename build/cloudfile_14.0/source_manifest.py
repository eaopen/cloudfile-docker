#!/usr/bin/env python3
"""Validate and query the reproducible CloudFile source manifest."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlparse


SOURCE_NAMES = (
    "libevhtp",
    "libsearpc",
    "seafile-server",
    "seafobj",
    "seafdav",
    "seafevents",
    "seahub",
)
REF_RE = re.compile(r"^[0-9a-f]{40}$")

# 修改原因（2026-11-25）：内网 GitLab 只提供 http（8040 端口无 TLS），
# 构建清单指向它后必须放行，否则 resolve/receipt 校验直接报
# "must use an absolute HTTPS URL"。只白名单内网主机，外部来源仍强制 https。
ALLOWED_HTTP_HOSTS = {"10.12.1.138"}


def _is_trusted_source_url(url):
    parsed = urlparse(url if isinstance(url, str) else "")
    if not parsed.netloc:
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and parsed.hostname in ALLOWED_HTTP_HOSTS


def load_manifest(path):
    with Path(path).open(encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)

    # Configuration chooses branches; validation consumes only the generated
    # immutable lock in a receipt (or its generated release.json projection).
    if manifest.get("schema") == 2:
        manifest = manifest["lock"]
    return validate_manifest(manifest)


def validate_manifest(manifest):
    if manifest.get("schema") != 1:
        raise ValueError("release manifest schema must be 1")
    if manifest.get("product_version") not in ("v0.2", "v2"):
        raise ValueError("unknown locked product version")
    version = manifest.get("seafile_version")
    if not isinstance(version, str) or not re.fullmatch(r"14\.0\.\d+", version):
        raise ValueError("release manifest must select a Seafile 14.0 patch version")

    sources = manifest.get("sources")
    if not isinstance(sources, dict) or set(sources) != set(SOURCE_NAMES):
        raise ValueError("release manifest sources do not match the required source set")
    for name, source in sources.items():
        if not isinstance(source, dict) or set(source) != {"url", "ref"}:
            raise ValueError(f"source {name!r} must contain only url and ref")
        if not _is_trusted_source_url(source["url"]):
            raise ValueError(f"source {name!r} must use an absolute HTTPS URL"
                             f" (http is allowed only for {sorted(ALLOWED_HTTP_HOSTS)})")
        if not isinstance(source["ref"], str) or not REF_RE.fullmatch(source["ref"]):
            raise ValueError(f"source {name!r} requires an immutable 40-character commit pin")
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest")
    parser.add_argument("key", choices=("product_version", "seafile_version", "url", "ref"))
    parser.add_argument("source", nargs="?")
    arguments = parser.parse_args()

    manifest = load_manifest(arguments.manifest)
    if arguments.key in ("product_version", "seafile_version"):
        if arguments.source:
            parser.error("source is not accepted for a release-level key")
        print(manifest[arguments.key])
        return
    if not arguments.source:
        parser.error("source is required for url and ref")
    print(manifest["sources"][arguments.source][arguments.key])


if __name__ == "__main__":
    main()
