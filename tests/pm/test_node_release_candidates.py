"""The package lock must never choose an unstable Node release."""
from pm import paths, update
from pm.lock import Lockfile


def test_node_candidates_exclude_prereleases(monkeypatch):
    from pm.registry import get_package

    monkeypatch.setattr(update, "_get_json", lambda url: [
        {"version": "v26.8.0-alpha.0"}, {"version": "v26.7.0"},
        {"version": "v24.0.0-rc.1"}, {"version": "v24.20.0"},
    ])
    versions = get_package("node").latest_versions("linux-x64")
    assert versions == ["26.7.0", "24.20.0"]
    assert get_package("termux-docker").latest_versions("linux-arm64-bionic") == []


def test_every_node_archive_is_the_declared_version():
    """One Node version is declared for all targets, so a target left on an older archive ships an
    unpatched Node under a patched version number. Termux is pinned apart: its .deb links the
    OpenSSL and ICU sonames of termux_runtime_libs.json and moves only with that table."""
    lock = Lockfile(paths.lockfile_path())
    version = lock.version("node")
    lagging = {target: row["url"] for target, row in lock.pinned_artifacts("node").items()
               if target != "linux-arm64-bionic" and f"/v{version}/node-v{version}-" not in row["url"]}
    assert lagging == {}
