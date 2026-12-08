from __future__ import annotations

from bca.bili.wbi import (
    MIXIN_KEY_ENC_TAB,
    extract_key_from_url,
    get_mixin_key,
    sign_params,
)


def test_mixin_table_is_a_permutation() -> None:
    assert len(MIXIN_KEY_ENC_TAB) == 64
    assert sorted(MIXIN_KEY_ENC_TAB) == list(range(64))


def test_extract_key_from_url() -> None:
    assert (
        extract_key_from_url("https://i0.hdslb.com/bfs/wbi/abc123.png") == "abc123"
    )


def test_get_mixin_key_shape() -> None:
    orig = "0123456789abcdef" * 4  # 64 chars
    key = get_mixin_key(orig)
    assert len(key) == 32
    assert set(key) <= set(orig)


def test_sign_params_filters_and_adds_wts() -> None:
    signed = sign_params(
        {"foo": "a!'()*b", "bar": 1, "skip": None},
        "x" * 32,
        wts=1_700_000_000,
    )
    assert signed["foo"] == "ab"
    assert signed["bar"] == "1"
    assert "skip" not in signed
    assert signed["wts"] == "1700000000"
    assert len(signed["w_rid"]) == 32
