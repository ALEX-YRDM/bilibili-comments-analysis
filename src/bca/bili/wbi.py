"""WBI request signing.

Bilibili's web endpoints require a `w_rid` + `wts` pair. The mixin key is
derived from the two keys returned by `x/web-interface/nav`; see the
bilibili-API-collect docs (misc/sign/wbi.md) for the public algorithm.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

# Public reorder table used to derive the 32-char mixin key.
MIXIN_KEY_ENC_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)

# Characters stripped from parameter values before signing.
_FILTER_CHARS = frozenset("!'()*")


def get_mixin_key(orig: str) -> str:
    """Return the 32-char mixin key from img_key + sub_key."""
    if len(orig) < 64:
        raise ValueError(f"WBI key material too short: {len(orig)}")
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def extract_key_from_url(url: str) -> str:
    """https://i0.hdslb.com/bfs/wbi/abc123.png -> abc123."""
    if not url:
        raise ValueError("empty WBI key url")
    return url.rsplit("/", 1)[-1].split(".", 1)[0]


def mixin_key_from_nav(nav_data: Mapping[str, Any]) -> str:
    """Build the mixin key from a nav response's `wbi_img` object."""
    wbi_img = nav_data.get("wbi_img") or {}
    img_url = str(wbi_img.get("img_url") or "")
    sub_url = str(wbi_img.get("sub_url") or "")
    if not img_url or not sub_url:
        raise ValueError("nav response does not contain wbi_img.img_url/sub_url")
    orig = extract_key_from_url(img_url) + extract_key_from_url(sub_url)
    return get_mixin_key(orig)


def sign_params(
    params: Mapping[str, Any],
    mixin_key: str,
    *,
    wts: int | None = None,
) -> dict[str, str]:
    """Return params plus `wts` and `w_rid`, ready to send.

    Values are stringified, filtered, sorted by key, URL-encoded with
    quote_plus semantics, then MD5(query + mixin_key).
    """
    signed: dict[str, str] = {}
    for key, value in params.items():
        if value is None:
            continue
        text = str(value)
        signed[str(key)] = "".join(ch for ch in text if ch not in _FILTER_CHARS)

    signed["wts"] = str(int(wts if wts is not None else time.time()))
    query = urlencode(sorted(signed.items()))
    signed["w_rid"] = hashlib.md5(f"{query}{mixin_key}".encode()).hexdigest()
    return signed
