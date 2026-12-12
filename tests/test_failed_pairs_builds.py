from src import failed_pairs


def test_failure_blocks_only_while_the_builds_are_the_same(tmp_path, monkeypatch):
    monkeypatch.setenv("RELEASE_POLICY", "auto")
    monkeypatch.setattr(failed_pairs, "_memory", {
        "plus-messenger|plusmessenger|prerelease": [
            {"app_version": "1", "patch_version": "2", "tool": "t@1", "builds": "a.apk,b.apk"}],
        "x|y|prerelease": [{"app_version": "1", "patch_version": "2", "tool": "t@1"}],
    })
    args = ("plus-messenger", "plusmessenger", "prerelease", "1", "2", "t@1")
    assert failed_pairs.is_failed(*args, builds="a.apk,b.apk")
    assert not failed_pairs.is_failed(*args, builds="a.apk,b.apk,c.apk")  # a new build was posted
    # an old entry without builds blocks as before
    assert failed_pairs.is_failed("x", "y", "prerelease", "1", "2", "t@1", builds="whatever")


def test_record_keeps_builds_and_merge_keeps_both(tmp_path, monkeypatch):
    monkeypatch.setenv("RELEASE_POLICY", "auto")
    failed_pairs.record("a", "s", "prerelease", "1", "2", "r", out_dir=tmp_path, tool="t@1", builds="x.apk")
    failed_pairs.record("a", "s", "prerelease", "1", "2", "r", out_dir=tmp_path, tool="t@1", builds="x.apk,y.apk")
    data = failed_pairs.load(tmp_path / "a__s.json")
    (items,) = data.values()
    assert [i["builds"] for i in items] == ["x.apk", "x.apk,y.apk"]
    merged = failed_pairs.merge({}, data)
    assert len(next(iter(merged.values()))) == 2
