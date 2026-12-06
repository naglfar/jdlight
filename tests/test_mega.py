"""MEGA plugin against a local imitation of the MEGA API and storage server."""

import base64
import hashlib
import http.server
import json
import os
import re
import struct
import threading
import time

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from jdlite.core.controller import DownloadController, State
from jdlite.core.settings import Settings
from jdlite.plugins.hoster.mega import (CtrDecryptor, MegaConz, compute_meta_mac, decrypt_attributes,
                                        mega_chunk_sizes, split_file_key)
from jdlite.plugins.registry import PluginRegistry
from jdlite.runtime import AvailableStatus, DownloadLink, FilePackage, LinkStatus, PluginException
from jdlite.runtime.plugin import PluginEnvironment

FILE_ID = "Ab3dEf7h"
PLAIN = hashlib.sha512(b"mega").digest() * (3 * 1024 * 1024 // 64) + b"tail123"  # 3 MiB + 7 bytes
NAME = "Ünïcode test.mkv"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def make_mega_file(tmp_path, plain: bytes = PLAIN, tamper_mac: bool = False):
    """Encrypt like a MEGA client: returns (link key, ciphertext, attribute string)."""
    aes_key = os.urandom(16)
    nonce = os.urandom(8)
    src = tmp_path / "plain.bin"
    src.write_bytes(plain)
    m0, m1 = compute_meta_mac(str(src), aes_key, nonce)
    if tamper_mac:
        m0 ^= 1
    a = struct.unpack(">4I", aes_key)
    n = struct.unpack(">2I", nonce)
    key = struct.pack(">8I", a[0] ^ n[0], a[1] ^ n[1], a[2] ^ m0, a[3] ^ m1, n[0], n[1], m0, m1)
    cipher = Cipher(algorithms.AES(aes_key), modes.CTR(nonce + b"\0" * 8)).encryptor().update(plain)
    attr = b"MEGA" + json.dumps({"n": NAME}).encode()
    attr += b"\0" * (-len(attr) % 16)
    at = Cipher(algorithms.AES(aes_key), modes.CBC(b"\0" * 16)).encryptor().update(attr)
    return b64url(key), cipher, b64url(at)


class FakeMega:
    def __init__(self, cipher: bytes, at: str):
        outer = self
        self.cipher, self.at, self.requests = cipher, at, []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body: bytes, ctype="application/json", headers=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                cmd = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[0]
                outer.requests.append(cmd)
                if cmd.get("p") != FILE_ID:
                    return self._send(200, b"[-9]")
                answer = {"s": len(outer.cipher), "at": outer.at}
                if cmd.get("g") == 1:
                    answer["g"] = f"http://127.0.0.1:{outer.port}/dl/xyz"
                return self._send(200, json.dumps([answer]).encode())

            def do_GET(self):
                data = outer.cipher
                m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
                if m:
                    start, end = int(m.group(1)), int(m.group(2) or len(data) - 1)
                    return self._send(206, data[start:end + 1], "application/octet-stream",
                                      {"Content-Range": f"bytes {start}-{end}/{len(data)}", "Accept-Ranges": "bytes"})
                return self._send(200, data, "application/octet-stream", {"Accept-Ranges": "bytes"})

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def local_api(monkeypatch):
    def use(server: FakeMega):
        monkeypatch.setattr(MegaConz, "API_BASE", f"http://127.0.0.1:{server.port}")
    return use


def test_crypto_helpers(tmp_path):
    key, cipher, at = make_mega_file(tmp_path)
    aes_key, nonce, meta_mac = split_file_key(key)
    assert decrypt_attributes(at, aes_key) == {"n": NAME}
    # decrypting from an unaligned offset gives the right plaintext
    offset = 1_000_003
    assert CtrDecryptor(aes_key, nonce, offset).update(cipher[offset:offset + 999]) == PLAIN[offset:offset + 999]
    assert compute_meta_mac(str(tmp_path / "plain.bin"), aes_key, nonce) == meta_mac
    assert list(mega_chunk_sizes(2_000_000))[:3] == [131072, 262144, 393216]
    assert sum(mega_chunk_sizes(len(PLAIN))) == len(PLAIN)


def test_url_patterns():
    reg = PluginRegistry.default()
    for url in ("https://mega.nz/#!X89CwT5b!BoMk0ranvzklUmAZ4gA5yfWgP_VQ0sWj39lpLlVO0ZU",
                "https://mega.nz/file/X89CwT5b#BoMk0ranvzklUmAZ4gA5yfWgP_VQ0sWj39lpLlVO0ZU",
                "https://mega.co.nz/#!X89CwT5b!BoMk0ranvzklUmAZ4gA5yfWgP_VQ0sWj39lpLlVO0ZU"):
        assert reg.find(url) is MegaConz
        assert MegaConz.getPublicFileID(url) == "X89CwT5b"
    assert reg.find("https://mega.nz/folder/abcdefgh#xyz") is None  # folders need a crawler


def test_linkcheck_and_offline(tmp_path, local_api):
    key, cipher, at = make_mega_file(tmp_path)
    with FakeMega(cipher, at) as srv:
        local_api(srv)
        link = DownloadLink(None, f"https://mega.nz/#!{FILE_ID}!{key}")
        assert MegaConz(PluginEnvironment()).run_linkcheck(link) == AvailableStatus.TRUE
        assert link.getFinalFileName() == NAME
        assert link.getVerifiedFileSize() == len(PLAIN)

        gone = DownloadLink(None, f"https://mega.nz/#!Zz9yXw8v!{key}")
        with pytest.raises(PluginException) as e:
            MegaConz(PluginEnvironment()).run_linkcheck(gone)
        assert e.value.status == LinkStatus.ERROR_FILE_NOT_FOUND

        wrong_key = DownloadLink(None, f"https://mega.nz/#!{FILE_ID}!{key[:-4]}AAAA")
        with pytest.raises(PluginException) as e:
            MegaConz(PluginEnvironment()).run_linkcheck(wrong_key)
        assert e.value.status == LinkStatus.ERROR_FATAL


def _download(tmp_path, key, cipher, at, local_api):
    with FakeMega(cipher, at) as srv:
        local_api(srv)
        reg = PluginRegistry()
        reg.register(MegaConz)
        ctrl = DownloadController(reg, Settings(download_dir=str(tmp_path / "out"), chunks=3))
        [item] = ctrl.add([DownloadLink(None, f"https://mega.nz/file/{FILE_ID}#{key}")], FilePackage("p"))
        end = time.time() + 30
        while item.state not in (State.FINISHED, State.FAILED) and time.time() < end:
            time.sleep(0.1)
        ctrl.shutdown()
        return item


def test_multichunk_download_decrypts_and_verifies(tmp_path, local_api):
    key, cipher, at = make_mega_file(tmp_path)
    item = _download(tmp_path, key, cipher, at, local_api)
    assert item.state == State.FINISHED, item.message
    assert os.path.basename(item.file_path) == NAME
    assert open(item.file_path, "rb").read() == PLAIN


def test_mac_mismatch_fails(tmp_path, local_api):
    key, cipher, at = make_mega_file(tmp_path, tamper_mac=True)
    item = _download(tmp_path, key, cipher, at, local_api)
    assert item.state == State.FAILED
    assert "MAC" in item.message
