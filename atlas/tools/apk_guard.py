"""Shared APK guard + analysis.

A local model repeatedly tries to inspect a .apk with the wrong tool — strings,
unzip, grep, or read_file on the binary — often with a path like
`/workspace/app.apk` that falls outside the workspace access root, so every
attempt errors and the agent loops until it gives up.

Instead of letting it flail, these helpers run a real analysis and return clean,
actionable data:
  * clean metadata (package, version, permissions, manifest) via REA's JSON
    output — REA's markdown overview is mostly whitespace padding and gets
    truncated, which is why `evidence` came back empty;
  * URLs, hosts and secret-looking strings pulled straight from the APK's
    classes*.dex (a .dex holds UTF-8 strings), which is what the user was
    actually after.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import zipfile

URL_RE = re.compile(r'https?://[^\s"\'<>)\]}\\]{4,300}')
HOST_RE = re.compile(r'\b[a-z0-9][a-z0-9.-]{1,80}\.(?:com|net|org|io|br|dev|app|xyz|co|me|gov|edu|info|cloud|site|online|tech|ai|us)\b', re.I)
KEY_RE = re.compile(r'(api[_-]?key|apikey|secret|token|senha|password|firebase|amazonaws|s3\.|/api/|/v1/|/v2/|graphql|bearer|authorization|client[_-]?secret|private[_-]?key)', re.I)
PRINTABLE = re.compile(rb'[\x20-\x7e]{5,300}')


# A key/token: 24+ chars without path separators. `/` and `+` are left out so
# Java class descriptors (Lcom/google/...;) and method signatures never match.
_BLOB = re.compile(r'[A-Za-z0-9_\-]{24,}={0,2}')


def _looks_like_value(s: str) -> bool:
    """Keep only high-confidence secrets: an endpoint/URL with a value, or a
    long key/token-looking blob. Drops dex symbol noise (method/field/type
    descriptors like setPasswordVisibilityToggle or Lcom/google/...;)."""
    if "://" in s:
        return True
    if ";" in s or "(" in s or "/" in s:
        return False  # Java descriptor / signature, not a secret
    for m in _BLOB.findall(s):
        token = m.strip("=")
        # A real key/token mixes case and digits; dedup words rarely do both.
        if any(c.isdigit() for c in token) and any(c.isupper() for c in token) and any(c.islower() for c in token):
            return True
    return False


def normalize_ws_path(path: str) -> str:
    """Turn a path the model invented (e.g. `/workspace/app.apk`) into one that
    resolves inside the workspace: strip leading slashes and a `workspace/`
    segment, keep any sub-path under it."""
    p = (path or "").strip().strip("'\"").replace("\\", "/").lstrip("/")
    for prefix in ("workspace/", "./"):
        if p.startswith(prefix):
            p = p[len(prefix):]
    return p or (path or "")


def resolve_apk(root: str, raw_path: str) -> str | None:
    """Best-effort absolute path of the APK inside the workspace root."""
    if not root or not raw_path:
        return None
    rel = normalize_ws_path(raw_path)
    for cand in (os.path.join(root, rel), os.path.join(root, os.path.basename(rel))):
        if os.path.isfile(cand):
            return cand
    return None


def _metadata(abs_path: str) -> dict:
    """Clean APK metadata from REA's JSON output (no markdown padding)."""
    try:
        from atlas.tools.rea_tools import rea_command
        cmd = rea_command()
        if not cmd:
            return {}
        out = subprocess.run([*cmd, "inspect-android-package", abs_path, "--format", "json"],
                             capture_output=True, text=True, timeout=240)
        data = json.loads(out.stdout or "{}")
        nr = data.get("normalized_result", {}) or {}
        keep = ("package_name", "version_name", "version_code", "min_sdk",
                "target_sdk", "permissions", "class_count")
        meta = {k: nr.get(k) for k in keep if nr.get(k) not in (None, "", [])}
        man = nr.get("manifest") or {}
        if isinstance(man, dict):
            for comp in ("activities", "services", "receivers"):
                vals = man.get(comp)
                if vals:
                    meta[comp] = vals[:40] if isinstance(vals, list) else vals
        return meta
    except Exception:
        return {}


def _extract_strings(abs_path: str, cap: int = 120) -> dict:
    """URLs, hosts and secret-looking strings from the APK's dex files."""
    urls: set[str] = set()
    hosts: set[str] = set()
    secrets: set[str] = set()
    try:
        with zipfile.ZipFile(abs_path) as z:
            targets = [n for n in z.namelist() if n.endswith(".dex")]
            # AndroidManifest/resources are binary; dex holds the useful strings.
            for name in targets:
                try:
                    data = z.read(name)
                except Exception:
                    continue
                for run in PRINTABLE.findall(data):
                    s = run.decode("ascii", "replace")
                    for u in URL_RE.findall(s):
                        urls.add(u[:300])
                    for h in HOST_RE.findall(s):
                        hosts.add(h.lower())
                    if KEY_RE.search(s) and _looks_like_value(s):
                        secrets.add(s[:300])
    except Exception:
        pass
    # Hosts already covered by a URL are less interesting on their own.
    url_hosts = {re.sub(r'^https?://([^/:]+).*', r'\1', u).lower() for u in urls}
    hosts = {h for h in hosts if h not in url_hosts}
    return {
        "urls": sorted(urls)[:cap],
        "hosts": sorted(hosts)[:cap],
        "possible_secrets": sorted(secrets)[:cap // 2],
    }


def analyze_apk(abs_path: str) -> dict:
    """Full, clean APK analysis: metadata + extracted URLs/hosts/secrets."""
    meta = _metadata(abs_path)
    found = _extract_strings(abs_path)
    summary = (f"{len(found['urls'])} URLs, {len(found['hosts'])} hosts, "
               f"{len(found['possible_secrets'])} strings sensíveis")
    return {
        "ok": True,
        "auto_tool": "apk_analysis (rea_inspect + dex strings)",
        "note": (
            "Um .apk é binário: strings/unzip/grep/read_file direto nele não funciona. "
            "Fiz a análise real do APK (metadados via rea_inspect + extração de strings dos "
            "dex) e devolvo o resultado limpo abaixo. Use estes dados; não repita o comando anterior."
        ),
        "file": abs_path,
        **meta,
        **found,
        "summary": summary,
    }


def auto_inspect_path(abs_path: str | None) -> dict | None:
    """Analyze when we have an absolute APK path; None if it is missing."""
    if not abs_path or not os.path.isfile(abs_path):
        return None
    return analyze_apk(abs_path)


def auto_inspect(path: str) -> dict | None:
    """Fallback that resolves the path via rea_inspect (keeps backward
    compatibility when the caller cannot provide an absolute path)."""
    from atlas.tools.registry import registry
    rel = normalize_ws_path(path)
    try:
        probe = registry.dispatch("rea_inspect", {"path": rel, "kind": "android"})
    except Exception:
        return None
    if not isinstance(probe, dict) or "ferramenta desconhecida" in str(probe.get("error", "")):
        return None
    target = probe.get("target")
    if target and os.path.isfile(target):
        return analyze_apk(target)
    # rea ran but we could not get a path: return what it gave, non-failing.
    return {"ok": bool(probe.get("ok", True)), "auto_tool": "rea_inspect", **probe}
