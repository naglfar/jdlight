import pytest

from jdlite.runtime import Browser, Encoding, Form, Regex, parse_size
from jdlite.runtime.plugin import Plugin

from .fakeserver import FILE_DATA, FILE_NAME, FakeServer


def test_regex_java_semantics():
    html = "<b>Name</b>\n<i>FILE.zip</i>"
    # JD default flags: case-insensitive + dotall, no multiline
    assert Regex(html, r"<b>name</b>.(<i>)").getMatch(0) == "<i>"
    assert Regex(html, r"^<b>").patternFind()
    assert not Regex(html, r"^<i>").patternFind()
    assert Regex("a1 b2 c3", r"([a-z])(\d)").getColumn(1) == ["1", "2", "3"]
    assert Regex("a1 b2", r"([a-z])(\d)").getMatches() == [["a", "1"], ["b", "2"]]
    assert Regex("x", r"\Q.*\E").patternFind() is False
    assert Regex(".*", r"\Q.*\E").patternFind() is True
    # possessive quantifier is Java syntax, unsupported by Python's re
    assert Regex("aaa", r"a++").patternFind()


def test_parse_size():
    assert parse_size("1.5 MB") == int(1.5 * 1024 * 1024)
    assert parse_size("123 bytes") == 123
    assert parse_size("2 GB") == 2 * 1024**3
    assert parse_size(None) == -1


def test_form_parsing_and_encoding():
    html = """<form name="F1" method="post" action="/dl">
      <input type="hidden" name="op" value="download2">
      <input type="hidden" name="fname" value="a b&amp;c.zip">
      <input type="checkbox" name="unchecked" value="1">
      <select name="q"><option value="lo">lo</option><option value="hi" selected>hi</option></select>
      <textarea name="t">x y</textarea>
      <input type="submit" name="method_free" value="Free Download">
    </form>"""
    form = Form.get_forms(html)[0]
    assert form.getMethod().value == "POST"
    assert form.getStringProperty("name") == "F1"
    assert form.getInputField("fname").getValue() == "a+b%26c.zip"
    assert form.getInputField("unchecked") is None
    assert form.getInputField("q").getValue() == "hi"
    form.put("code", Encoding.urlEncode("12 3"))
    body = form.getPropertyString()
    assert "op=download2" in body and "code=12+3" in body and "method_free=Free+Download" in body
    assert form.getAction("http://h.tld/page") == "http://h.tld/dl"


def test_browser_against_fake_server():
    with FakeServer() as srv:
        br = Browser()
        br.setFollowRedirects(True)
        html = br.getPage(srv.base + "/abcdefghij12/" + FILE_NAME + ".html")
        assert "Download File" in html
        assert br.containsHTML(r"download\s+file")
        assert br.getFormByInputFieldKeyValue("op", "download1") is not None
        clone = br.cloneBrowser()
        br.setCookie(srv.base, "lang", "english")
        assert clone.getCookie(srv.base, "lang") == "english"  # cookies are shared like in JD
        con = br.openGetConnection(srv.base + "/direct/" + FILE_NAME)
        assert con.getCompleteContentLength() == len(FILE_DATA)
        assert Plugin.getFileNameFromConnection(con) == FILE_NAME
        con.disconnect()
        assert Browser.host_of("https://www.dl.example.co.uk/x") == "example.co.uk"


@pytest.mark.parametrize("name,ext,expected", [
    ("video.avi", ".mp4", "video.mp4"),
    ("video", ".mp4", "video.mp4"),
    ("archive.zip", ".mp4", "archive.zip.mp4"),
])
def test_apply_filename_extension(name, ext, expected):
    assert Plugin.applyFilenameExtension(name, ext) == expected


@pytest.mark.parametrize("name,windows,expected", [
    ("Lucky Number 13, x184, 09/09/2026", False, "Lucky Number 13, x184, 09⁄09⁄2026"),
    ('a\\b:c*d?e"f<g>h|i', False, 'a\\b:c*d?e"f<g>h|i'),     # all allowed on Linux
    ('a\\b:c*d?e"f<g>h|i', True, "a_b_c_d_e_f_g_h_i"),
    ("line\nbreak\ttab", False, "line_break_tab"),
    ("..hidden", False, "hidden"),
    ("CON.txt", True, "_CON.txt"),
    ("name. ", True, "name"),
    ("", False, "download"),
])
def test_sanitize_filename(name, windows, expected):
    from jdlite.core.downloader import sanitize_filename

    assert sanitize_filename(name, windows=windows) == expected


def test_sanitize_filename_limits_utf8_bytes():
    from jdlite.core.downloader import sanitize_filename

    name = "テスト" * 60 + ".jpg"  # 3 bytes per char
    result = sanitize_filename(name, windows=False)
    assert result.endswith(".jpg") and len(result.encode()) <= 240
