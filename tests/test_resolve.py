from __future__ import annotations

from bca.bili.resolve import AV_RE, BV_RE, DYNAMIC_RE, TYPE_OID_RE


def test_bv_url() -> None:
    match = BV_RE.search("https://www.bilibili.com/video/BV1xx411c7mD/?spm_id_from=333")
    assert match is not None
    assert match.group(1) == "BV1xx411c7mD"


def test_av_url() -> None:
    match = AV_RE.search("https://www.bilibili.com/video/av170001")
    assert match is not None
    assert match.group(1) == "170001"


def test_dynamic_urls() -> None:
    t_match = DYNAMIC_RE.search("https://t.bilibili.com/1279158775411900416")
    assert t_match is not None and t_match.group(1) == "1279158775411900416"

    opus_match = DYNAMIC_RE.search("https://www.bilibili.com/opus/1279158775411900416")
    assert opus_match is not None and opus_match.group(1) == "1279158775411900416"


def test_type_oid_form() -> None:
    match = TYPE_OID_RE.match("11:418083023")
    assert match is not None
    assert match.group(1) == "11"
    assert match.group(2) == "418083023"
