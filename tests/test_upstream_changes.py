"""tools/upstream_changes.py against a tiny git mirror."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import upstream_changes as uc  # noqa: E402

JAVA = """// $Revision: {rev} $
package jd.plugins.hoster;
public class {cls} extends PluginForHost {{
    {body}
}}
"""


def _commit(repo: Path, files: dict, message: str) -> None:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message],
                   check=True)


@pytest.fixture
def mirror(tmp_path):
    repo = tmp_path / "mirror"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    hoster = "svn_trunk/src/jd/plugins/hoster"
    _commit(repo, {f"{hoster}/FooCom.java": JAVA.format(rev=100, cls="FooCom", body="int wait = 10;"),
                   f"{hoster}/BarCom.java": JAVA.format(rev=200, cls="BarCom", body="")}, "day 1")
    _commit(repo, {f"{hoster}/FooCom.java": JAVA.format(rev=105, cls="FooCom", body="int wait = 30;")}, "day 2")
    return repo


def test_check_states(mirror):
    ports = [uc.Port("FooCom", 100, "hoster.foo"), uc.Port("BarCom", 200, "hoster.bar"),
             uc.Port("GoneCom", 1, "hoster.gone"), uc.Port("BarCom", 0, "hoster.bar2")]
    states = {(s.port.module): (s.state, s.upstream) for s in uc.check(mirror, ports)}
    assert states == {"hoster.foo": ("changed", 105), "hoster.bar": ("up to date", 200),
                      "hoster.gone": ("missing upstream", None), "hoster.bar2": ("no JD_REVISION", 200)}


def test_diff_since_ported_revision(mirror):
    [status] = uc.check(mirror, [uc.Port("FooCom", 100, "hoster.foo")])
    diff = uc.upstream_diff(mirror, status)
    assert "-    int wait = 10;" in diff and "+    int wait = 30;" in diff
    assert "-// $Revision: 100 $" in diff


def test_diff_older_than_history(mirror):
    [status] = uc.check(mirror, [uc.Port("FooCom", 50, "hoster.foo")])
    assert "older than the mirror history" in uc.upstream_diff(mirror, status)


def test_template_data_changes(mirror, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "xfs_hosts.json").write_text(json.dumps({"hosts": [
        {"jd_class": "FooCom", "jd_revision": 100}, {"jd_class": "BarCom", "jd_revision": 200},
        {"jd_class": "GoneCom", "jd_revision": 1}]}))
    changes = uc.template_data_changes(mirror, uc.index_sources(mirror), data)
    assert changes == {"xfs_hosts.json": ["FooCom", "GoneCom (removed)"]}


def test_every_port_records_its_revision():
    ports = uc.collect_ports()
    assert {"MegaConz", "RapidGatorNet", "XFileSharingProBasic", "YetiShareCore"} <= {p.jd_class for p in ports}
    assert all(p.revision > 0 for p in ports), [p.jd_class for p in ports if not p.revision]
