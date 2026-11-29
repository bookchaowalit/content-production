"""Content layouts, platform safe zones, focal crops, emphasis and carousels."""

import re
import shutil
import xml.etree.ElementTree as ET

import pytest
from art_cli import cli, imaging, layouts
from art_cli import templates as T
from art_cli.platforms import bands, insets
from PIL import Image, ImageDraw

BRAND = T.load_brand(None)
SIZES = [(1080, 1080), (1200, 630), (1080, 1920)]


@pytest.fixture
def photo(tmp_path):
    """A wide photo whose only detail (a dark disc) sits near the left edge."""
    p = tmp_path / "photo.png"
    im = Image.new("RGB", (1600, 600), (235, 235, 235))
    ImageDraw.Draw(im).ellipse((60, 180, 300, 420), fill=(20, 20, 20))
    im.save(p)
    return str(p)


def sample(name: str, photo: str) -> dict:
    return {
        "quote": {"quote": "เตรียมภาษีทั้งปีแล้ว *ไม่ต้องรีบ* อีกต่อไป", "author": "คุณบี", "role": "ฟรีแลนซ์"},
        "stat": {"eyebrow": "ผลสำรวจ", "value": "87%", "label": "ยื่นภาษีช้ากว่ากำหนด", "source": "ตัวอย่าง"},
        "list": {"title": "4 ขั้น", "numbered": True, "items": ["หนึ่ง", "สอง", "สาม", "สี่"], "cta": "ลองเลย"},
        "price": {"badge": "ลด 30%", "title": "แก้วสีแดง", "price": "฿299", "unit": "/ใบ", "old_price": "฿429", "cta": "ซื้อ"},
        "compare": {"title": "จดเอง vs แอป", "left": {"items": ["Excel", "ลืมจด"]}, "right": {"image": photo}},
        "event": {"title": "เวิร์กช็อป", "date": "13 ธ.ค.", "time": "10:00", "place": "ออนไลน์", "qr": "https://example.com", "cta": "ลงทะเบียน"},
        "product": {"title": "แก้ว *สีแดง*", "image": photo, "cutout": False},
        "device": {"device": "both", "screen": photo, "screen_mobile": photo, "title": "แอป"},
    }[name]


def flat_text_groups(svg: str) -> bool:
    """Every <text> sits in a txt group, and stripping those groups leaves no text behind."""
    return "<text" not in T.strip_text(svg)


@pytest.mark.parametrize("name", list(layouts.LAYOUTS))
@pytest.mark.parametrize("size", SIZES)
def test_layouts_render_valid_svg_inside_the_canvas(name, size, photo):
    W, H = size
    lay = layouts.LAYOUTS[name](sample(name, photo), BRAND, W, H)
    ET.fromstring(lay.svg)  # well-formed
    assert flat_text_groups(lay.svg)
    assert lay.boxes
    for bx in lay.boxes:
        assert -1 <= bx.x and bx.x + bx.w <= W + 1 and -1 <= bx.y and bx.y + bx.h <= H + 1, (name, size, bx.role)
    assert not [w for w in lay.warnings if "taller" in w], lay.warnings


def test_poster_text_stays_out_of_reel_ui(photo):
    W, H = 1080, 1920
    lay = T.poster({"title": "หัวข้อยาวพอสมควรสำหรับทดสอบ", "subtitle": "รอง", "image": photo, "footer": "x.com",
                    "_inset": insets("reel", W, H)}, BRAND, W, H)
    assert not cli.check_bands(lay.boxes, bands("reel", W, H), "reel")


def test_band_check_flags_text_under_platform_ui(photo):
    W, H = 1080, 1920
    lay = T.poster({"title": "หัวข้อ", "image": photo}, BRAND, W, H)  # rendered without the reel insets
    assert cli.check_bands(lay.boxes, bands("reel", W, H), "reel")


def test_platform_sizes_are_presets():
    assert T.parse_size("line-richmenu")[1:] == (2500, 1686)
    assert T.parse_size("yt-banner")[1:] == (2560, 1440)
    assert insets("story", 1080, 1920) == (250, 0, 250, 0)


def test_focal_crop_keeps_the_subject(photo):
    fx, _ = imaging.focus_point(photo)
    assert fx < 0.4
    crop = imaging.crop_to(photo, 600, 600)  # square out of a wide photo
    assert crop.convert("L").crop((0, 0, crop.width // 2, crop.height)).getextrema()[0] < 60  # the disc is in view
    centred = imaging.crop_to(photo, 600, 600, "center")
    assert centred.convert("L").getextrema()[0] > 200  # a centred crop would have lost it


def test_emphasis_colours_only_marked_words():
    plain, words = T.emphasis("ลด *30%* วันนี้")
    assert plain == "ลด 30% วันนี้" and words == {"30%"}
    svg, _ = T.text_lines(T.Fit(40, [plain]), 0, 0, "Prompt", True, "#fff", emph=words, accent="#f59e0b")
    assert re.search(r'<tspan fill="#f59e0b">30%</tspan>', svg)


def test_pill_contrast_is_checked_against_its_fill():
    bad = T.Box("badge", 0, 0, 100, 40, "#ffffff", 20, bg="#eeeeee")
    warn = cli.check_boxes([bad], Image.new("RGB", (200, 200), (0, 0, 0)), BRAND, 200, 200)
    assert any("badge: contrast" in w for w in warn)


def test_shadow_adds_a_soft_edge():
    im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle((20, 20, 80, 80), fill=(255, 0, 0, 255))
    out = imaging.with_shadow(im.crop(im.getbbox()))
    assert out.width > 61 and out.getchannel("A").getextrema() == (0, 255)


@pytest.mark.skipif(not shutil.which("resvg"), reason="resvg not installed")
def test_carousel_names_slides_and_marks_pages(tmp_path):
    job = {"name": "c", "sizes": ["square"], "data": {"footer": "x.com"},
           "slides": [{"template": "card", "data": {"title": "หนึ่ง"}}, {"template": "stat", "data": {"value": "2", "label": "สอง"}}]}
    res = cli.render_job(job, None, tmp_path, tmp_path)
    assert [r["file"].rsplit("/", 1)[1] for r in res] == ["c-01-square.png", "c-02-square.png"]
    svg = layouts.stat({"value": "2", "label": "สอง", "_slide": (0, 2)}, BRAND, 1080, 1080).svg
    assert "1 / 2" in svg and "ปัดดูต่อ" in svg and 'gradientUnits="userSpaceOnUse"' in svg


def test_missing_required_data_is_refused():
    with pytest.raises(SystemExit):
        cli._require("device", {"title": "x"})


def test_yaml_numbers_dates_and_times_stay_text(tmp_path):
    spec = cli._yaml_strings("jobs:\n  - data: {value: 87, date: 2026-12-13, time: 10:00, numbered: true}\n")
    assert spec["jobs"][0]["data"] == {"value": "87", "date": "2026-12-13", "time": "10:00", "numbered": "true"}
    assert cli._text_values({"price": 299, "_slide": [0, 2]}) == {"price": "299", "_slide": [0, 2]}


def test_contrast_sees_thin_stripes():
    bg = Image.new("RGB", (400, 100), (0, 0, 0))
    draw = ImageDraw.Draw(bg)
    for x in range(0, 400, 8):
        draw.rectangle((x, 0, x + 3, 100), fill=(255, 255, 255))
    warn = cli.check_boxes([T.Box("title", 0, 0, 400, 100, "#ffffff", 40)], bg, BRAND, 400, 100)
    assert any("contrast" in w for w in warn)


def test_list_warns_when_items_are_dropped():
    lay = layouts.bullets({"title": "x", "items": [str(i) for i in range(10)]}, BRAND, 1080, 1080)
    assert any("8 of 10" in w for w in lay.warnings)


def test_yaml_yes_no_stay_text_and_flags_still_work():
    spec = cli._yaml_strings("jobs:\n  - {keep_svg: true, data: {title: No, subtitle: On}}\n")
    job = spec["jobs"][0]
    assert job["data"] == {"title": "No", "subtitle": "On"} and cli.flag(job["keep_svg"])
    assert not cli.flag("false") and not cli.flag(None)


def test_yt_banner_card_stays_inside_the_visible_band():
    W, H = 2560, 1440
    d = {"eyebrow": "Sale", "title": "Order today", "cta": "Buy", "_inset": insets("yt-banner", W, H)}
    lay = T.card(d, BRAND, W, H)
    assert not cli.check_bands([b for b in lay.boxes if b.role != "footer"], bands("yt-banner", W, H), "yt-banner")


def test_cutout_keeps_existing_palette_transparency(tmp_path):
    p = tmp_path / "p.png"
    im = Image.new("P", (40, 40), 0)
    im.putpalette([0, 0, 0, 255, 0, 0] + [0] * 762)
    ImageDraw.Draw(im).rectangle((10, 10, 30, 30), fill=1)
    im.info["transparency"] = 0
    im.save(p, transparency=0)
    out = imaging.cutout(str(p))  # no rembg call: the picture is already cut out
    assert out.mode == "RGBA" and out.size == (21, 21)


def test_lone_asterisks_stay_and_escaped_ones_print():
    assert T.emphasis("พื้นที่ 3*5 เมตร *ลด* ราคา") == ("พื้นที่ 3*5 เมตร ลด ราคา", {"ลด"})
    assert T.emphasis(r"ราคา\*พิเศษ")[0] == "ราคา*พิเศษ"


def test_thai_ellipsis_cuts_at_a_word_boundary():
    out = T.clip("รายละเอียดเพิ่มเติมของสินค้า", "Sarabun", 40, 300)
    assert out.endswith("…") and out[:-1] in ("รายละเอียด", "รายละเอียดเพิ่มเติม")


def test_keyed_transparency_png_stays_png():
    im = Image.new("RGB", (4, 4), (0, 0, 0))
    im.info["transparency"] = (0, 0, 0)
    assert imaging.to_uri(im).startswith("data:image/png")


def test_compare_items_shrink_to_their_panel():
    long = ["รายการยาวพอสมควรที่ต้องตัดเป็นสองบรรทัดเมื่อแสดงผลบนสตอรี่"] * 6
    d = {"title": "x", "left": {"items": long}, "right": {"items": long}, "_inset": insets("story", 1080, 1920)}
    lay = layouts.compare(d, BRAND, 1080, 1920)
    label1 = next(b for b in lay.boxes if b.role == "label1")
    assert max(b.y + b.h for b in lay.boxes if b.role.startswith("side0")) < label1.y
    assert not [w for w in lay.warnings if "taller" in w]


def test_shadow_keeps_its_opacity():
    im = Image.new("RGBA", (200, 200), (255, 0, 0, 255))
    out = imaging.with_shadow(im, blur=0.001, offset=(0.0, 0.2), opacity=0.35)
    alpha = out.getchannel("A").getpixel((out.width // 2, out.height - 8))
    assert 70 <= alpha <= 100  # about 35 % of 255, not 35 % twice


def test_stored_token_is_only_for_the_default_gateway(monkeypatch):
    monkeypatch.delenv("CLAUDE_ART_TOKEN", raising=False)
    monkeypatch.setattr(cli, "GATEWAY", "https://staging.example.com")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("must not read Infisical"))
    with pytest.raises(SystemExit, match="set CLAUDE_ART_TOKEN"):
        cli.gateway_token()


def test_split_text_stays_clear_of_the_slide_number(photo):
    d = {"title": "หัวข้อยาวพอสมควรสำหรับการทดสอบเลขสไลด์", "subtitle": "คำอธิบายรองที่ยาวพอสมควร", "cta": "สมัคร",
         "image": photo, "_slide": (0, 3), "_inset": insets("tiktok", 1080, 1920)}
    lay = T.split(d, BRAND, 1080, 1920)
    pg = next(b for b in lay.boxes if b.role == "page")
    assert all(b.y + b.h <= pg.y for b in lay.boxes if b.role not in ("page", "footer"))


@pytest.mark.skipif(not shutil.which("resvg"), reason="resvg not installed")
def test_art_text_turns_phone_photos_upright(tmp_path, monkeypatch):
    src = tmp_path / "phone.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 CW on display
    Image.new("RGB", (400, 200), (40, 40, 40)).save(src, exif=exif)
    out = tmp_path / "out.png"
    monkeypatch.setattr("sys.argv", ["art", "text", str(src), "--title", "x", "-o", str(out)])
    cli.main()
    assert Image.open(out).size == (200, 400)


def test_resume_with_an_unknown_key_never_creates_a_paid_job(monkeypatch):
    import argparse

    calls = []
    monkeypatch.setattr(cli, "gateway_token", lambda: "t")
    monkeypatch.setattr(cli, "call", lambda *a, **k: calls.append(a) or (409, {"error": "unknown key"}))
    monkeypatch.setattr(cli, "_create_paid", lambda *a, **k: pytest.fail("must not create a new paid job"))
    a = argparse.Namespace(prompt="x", aspect="1:1", res="standard", n=1, bg=None, max_usd=0.25,
                           idempotency_key="art-old", yes=True, out=None)
    with pytest.raises(SystemExit, match="nothing was created"):
        cli.cmd_final(a)
    assert len(calls) == 1


def test_fit_keeps_a_last_line_that_fits_when_an_earlier_one_overflows():
    f = T.fit("Supercalifragilisticexpialidocious โทร", "Sarabun", True, 260, 2, 40, 40)
    assert f.lines[0].endswith("…") and f.lines[-1] == "โทร"


def test_split_portrait_footer_leaves_the_slide_number_free(photo):
    d = {"title": "x", "image": photo, "_slide": (0, 3), "footer": "a-very-long-footer-domain-name.bookchaowalit.com/path"}
    lay = T.split(d, BRAND, 1080, 1920)
    pg = next(b for b in lay.boxes if b.role == "page")
    ft = next(b for b in lay.boxes if b.role == "footer")
    assert ft.x >= pg.x + pg.w
