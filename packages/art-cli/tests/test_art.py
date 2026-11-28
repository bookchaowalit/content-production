import json
import shutil

import pytest
from art_cli import cli
from art_cli import templates as T
from PIL import Image

FONT = "IBM Plex Sans Thai"


def test_parse_size_presets_and_custom():
    assert T.parse_size("og") == ("og", 1200, 630)
    assert T.parse_size("800x600") == ("800x600", 800, 600)
    with pytest.raises(SystemExit):
        T.parse_size("huge")


def test_brand_merges_over_default(tmp_path):
    p = tmp_path / "acme.json"
    p.write_text(json.dumps({"colors": {"accent": "#ff0000"}, "footer": "acme.example"}))
    b = T.load_brand(str(p))
    assert b["colors"]["accent"] == "#ff0000"
    assert b["colors"]["bg"] == T.load_brand(None)["colors"]["bg"]  # untouched keys come from default
    assert b["footer"] == "acme.example"


def test_thai_wraps_on_word_boundaries():
    text = "โปรโมชั่นพิเศษสำหรับลูกค้าใหม่ลดราคาทุกเมนู"
    lines = T.wrap(text, FONT, True, 40, 260)
    assert len(lines) > 1
    assert "".join(lines) == text  # nothing lost or duplicated
    words = set(T.tokens(text))
    for line in lines:  # every break falls between pythainlp words
        assert any(line.startswith(w) for w in words)


def test_fit_shrinks_then_truncates():
    short = T.fit("สวัสดี", FONT, True, 600, 2, 80, 30)
    assert short.size == 80 and not short.truncated
    long = T.fit("คำ " * 200, FONT, True, 300, 2, 80, 30)
    assert long.truncated and long.size == 30 and long.lines[-1].endswith("…")
    assert len(long.lines) == 2


def test_contrast_matches_wcag_reference():
    assert round(cli._contrast((0, 0, 0), (255, 255, 255)), 1) == 21.0
    assert round(cli._contrast(cli._hex("#777777"), (255, 255, 255)), 2) == 4.48


def test_check_boxes_flags_low_contrast_and_cut_text():
    brand = T.load_brand(None)
    bg = Image.new("RGB", (400, 200), (250, 250, 250))
    cut = T.fit("คำ " * 200, FONT, True, 300, 2, 80, 30)
    boxes = [T.Box("subtitle", 10, 10, 300, 50, "#eeeeee", 20),
             T.Box("title", 10, 80, 300, 60, "#111111", 40, cut)]
    warn = cli.check_boxes(boxes, bg, brand, 400, 200)
    assert any(w.startswith("subtitle: contrast") for w in warn)
    assert any("text cut" in w for w in warn)
    assert not any(w.startswith("title: contrast") for w in warn)


@pytest.mark.parametrize("name", sorted(T.TEMPLATES))
def test_templates_produce_svg_with_text_group(name):
    lay = T.TEMPLATES[name]({"title": "ทดสอบ template", "subtitle": "รายละเอียด", "eyebrow": "ใหม่", "cta": "ดูเลย"},
                            T.load_brand(None), 1200, 630)
    assert lay.svg.startswith("<svg") and lay.svg.endswith("</svg>")
    assert '<g id="txt"' in lay.svg and '<g id="txt"' not in T.strip_text(lay.svg)
    assert {b.role for b in lay.boxes} >= {"title", "subtitle", "eyebrow", "cta"}
    assert all(0 <= b.y and b.y + b.h <= 630 for b in lay.boxes)


@pytest.mark.skipif(not shutil.which("resvg"), reason="resvg not installed")
def test_render_job_writes_png_and_report(tmp_path):
    img = tmp_path / "bg.png"
    Image.new("RGB", (64, 64), (30, 30, 30)).save(img)
    job = {"name": "t", "template": "poster", "sizes": ["og", "square"],
           "data": {"title": "คาเฟ่ลอยฟ้า", "subtitle": "เปิดทุกวัน", "image": "bg.png"}}
    res = cli.render_job(job, None, tmp_path, tmp_path)
    assert [r["size"] for r in res] == ["1200x630", "1080x1080"]
    for r in res:
        assert Image.open(r["file"]).size == tuple(map(int, r["size"].split("x")))
        assert r["warnings"] == []
    assert not list(tmp_path.glob(".*.bg.*"))  # contrast scratch files cleaned up


def test_find_urls_walks_nested_attempts():
    body = {"attempts": [{"outputs": [{"url": "https://r2.example/a.png"}, {"url": "http://insecure"}]}]}
    assert cli.find_urls(body) == ["https://r2.example/a.png"]


def test_safe_name_never_leaves_the_folder():
    assert cli._safe_name("../../etc/passwd") == "etc-passwd"
    assert cli._safe_name("..") == "art"
    assert "/" not in cli._safe_name("a/b\\c")


def test_fit_cuts_a_single_word_wider_than_the_box():
    f = T.fit("Supercalifragilisticexpialidocious" * 3, FONT, True, 120, 2, 40, 20)
    assert f.truncated
    assert all(T.text_width(line, FONT, True, f.size) <= 120 for line in f.lines)


def test_check_boxes_flags_horizontal_overflow():
    bg = Image.new("RGB", (400, 200), (0, 0, 0))
    warn = cli.check_boxes([T.Box("title", 300, 10, 200, 40, "#ffffff", 40)], bg, T.load_brand(None), 400, 200)
    assert any("outside the canvas" in w for w in warn)


def test_split_shrinks_long_copy_into_its_panel_and_flags_the_cut():
    lay = T.split({"eyebrow": "x", "title": "คำ " * 60, "subtitle": "ยาว " * 80, "cta": "ok"}, T.load_brand(None), 600, 640)
    assert all(bx.y + bx.h <= 640 for bx in lay.boxes)  # nothing below the canvas, CTA included
    warn = cli.check_boxes(lay.boxes, Image.new("RGB", (600, 640), (250, 250, 250)), T.load_brand(None), 600, 640)
    assert any("text cut" in w for w in warn)


def test_cut_labels_are_reported():
    lay = T.card({"eyebrow": "very long eyebrow label " * 8, "title": "Hi", "cta": "press this button now " * 8,
                  "footer": "a-very-long-footer.example.com/" * 6}, T.load_brand(None), 600, 315)
    warn = cli.check_boxes(lay.boxes, Image.new("RGB", (600, 315), (20, 20, 20)), T.load_brand(None), 600, 315)
    assert {w.split(":")[0] for w in warn if "ellipsis" in w} >= {"eyebrow", "cta", "footer"}


def test_final_refuses_paid_work_without_yes_when_not_interactive(monkeypatch):
    import argparse
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    a = argparse.Namespace(max_usd=0.25, yes=False)
    with pytest.raises(SystemExit, match="--yes"):
        cli.cmd_final(a)


def test_gateway_must_be_https(monkeypatch):
    monkeypatch.setattr(cli, "GATEWAY", "http://evil.example")
    with pytest.raises(SystemExit, match="https"):
        cli._gateway_base()
    monkeypatch.setattr(cli, "GATEWAY", "https://api.example/")
    assert cli._gateway_base() == "https://api.example"


@pytest.mark.skipif(not shutil.which("resvg"), reason="resvg not installed")
def test_batch_names_do_not_collide_or_escape(tmp_path):
    taken: set[str] = set()
    a = cli.render_job({"name": "../x", "template": "card", "sizes": ["og", "1200x630"], "data": {"title": "หนึ่ง"}},
                       None, tmp_path, tmp_path, taken)
    b = cli.render_job({"name": "../x", "template": "card", "sizes": ["og"], "data": {"title": "สอง"}},
                       None, tmp_path, tmp_path, taken)
    files = [r["file"] for r in a + b]
    assert len(set(files)) == 3
    assert all(str(tmp_path) in f for f in files)
    assert not list(tmp_path.glob(".art-*"))  # temp svgs/pngs cleaned up


def test_brand_rejects_values_that_would_break_out_of_svg(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"colors": {"accent": '#fff" onload="x'}}))
    with pytest.raises(SystemExit, match="#rrggbb"):
        T.load_brand(str(p))


def test_long_eyebrow_and_cta_stay_inside_the_column():
    lay = T.split({"eyebrow": "EYEBROW " * 40, "title": "หัวข้อ", "cta": "กดตรงนี้ " * 40}, T.load_brand(None), 1200, 630)
    panel_right = 1200 * 0.52  # landscape split: the photo starts at 52 % of the width
    for b in lay.boxes:
        if b.role in ("eyebrow", "cta"):
            assert b.x + b.w <= panel_right, b.role


def test_footer_is_measured_and_stripped_for_contrast():
    lay = T.card({"title": "t", "footer": "example.com"}, T.load_brand(None), 1200, 630)
    assert any(b.role == "footer" for b in lay.boxes)
    assert "example.com" not in T.strip_text(lay.svg)


def test_gateway_calls_do_not_follow_redirects():
    handler = cli._NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/") is None


def test_card_logo_sits_top_right_inside_the_canvas(tmp_path):
    import re

    logo = tmp_path / "logo.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(logo)
    svg = T.card({"title": "Hi", "logo": str(logo)}, T.load_brand(None), 1200, 630).svg
    x, y = (float(v) for v in re.search(r'<image x="([\d.]+)" y="([\d.]+)"', svg).groups())
    assert 600 < x < 1200 and 0 < y < 630 / 2


def test_check_finds_files_of_a_report_with_relative_or_moved_paths(tmp_path, capsys):
    (tmp_path / "a.png").write_bytes(b"x")
    (tmp_path / "report.json").write_text(json.dumps([{"file": "elsewhere/a.png", "size": "1x1", "warnings": []}]))
    cli.cmd_check(type("A", (), {"files": [str(tmp_path)]})())
    out = capsys.readouterr().out
    assert out.startswith("OK") and "(missing)" not in out


@pytest.mark.parametrize("size", [(1200, 630), (1080, 1080), (1080, 1920)])
def test_split_places_logo_on_the_panel_above_the_text(tmp_path, size):
    import re

    W, H = size
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(logo)
    lay = T.split({"title": "Hi", "subtitle": "there", "logo": str(logo)}, T.load_brand(None), W, H)
    x, y, s = (float(v) for v in re.search(r'<image x="([\d.]+)" y="([\d.]+)" width="([\d.]+)"', lay.svg).groups())
    title = next(bx for bx in lay.boxes if bx.role == "title")
    assert y + s <= title.y  # logo above the title, not over it
    if W > H * 1.1:
        assert x + s <= W * 0.52  # landscape: on the text panel, left of the photo
    else:
        assert y >= H * 0.52  # portrait: below the photo


def test_default_out_dirs_never_collide(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a, b = cli.out_dir(None, "คาเฟ่"), cli.out_dir(None, "ร้านกาแฟ")  # both Thai-only: same slug, same second
    assert a != b and a.is_dir() and b.is_dir()


def test_split_keeps_text_clear_of_the_footer():
    lay = T.split({"title": "คำ " * 12, "subtitle": "ยาว " * 20, "cta": "จองเลยวันนี้", "footer": "example.com",
                   "image": None}, T.load_brand("agency"), 1080, 1080)
    foot = next(bx for bx in lay.boxes if bx.role == "footer")
    assert all(bx.y + bx.h <= foot.y for bx in lay.boxes if bx.role != "footer")
