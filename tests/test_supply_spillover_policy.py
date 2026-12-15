from agents.sync.sysai_agent.hook import check


def test_signed_supply_capability_reads_only_own_internal_result(tmp_path):
    profile = tmp_path / "profiles" / "supply"
    cache = profile / "cache" / "spillover"
    cache.mkdir(parents=True)
    result = cache / "result_1.txt"
    result.write_text("spillover")
    other = tmp_path / "profiles" / "other" / "cache" / "spillover"
    other.mkdir(parents=True)
    foreign = other / result.name
    foreign.write_text("other")
    rules = {"folders": {"read": [], "write": [], "deny": []}}

    def denied(p, tool="read_file"):
        return bool(check(rules, tool, {"path": str(p)}, home=tmp_path / "sysai", profile_dir=profile))

    assert denied(result)
    rules["supply_local"] = {"spillover_read": "own-profile-v1"}
    assert not denied(result)
    assert denied(result, "write_file")
    assert denied(result, "search_files")
    assert denied(foreign)
    (cache / "linked.txt").symlink_to(foreign)
    assert denied(cache / "linked.txt")
    assert denied(cache / ".." / "spillover" / result.name)
    rules["folders"]["deny"] = [str(cache)]
    assert denied(result)


def test_supply_runtime_checks_each_v4a_target_against_signed_write_policy(tmp_path):
    supply = tmp_path / "supply"
    blocked = supply / "blocked"
    allowed = supply / "allowed.txt"
    denied = blocked / "no.txt"
    rules = {"supply_local": {"approval": "documents-v2"}, "folders": {"write": [str(supply)], "deny": [str(blocked)]}}

    def verify(*operations):
        body = "\n".join(("*** Begin Patch", *operations, "*** End Patch"))
        return check(rules, "patch", {"patch": body}, cwd=str(supply), home=tmp_path / "sysai")

    assert not verify(f"*** Add File: {allowed}", "+invoice", "*** Add File: second.txt", "+second")
    assert "не разрешена" in verify(f"*** Add File: {allowed}", f"***   Update File: {denied}")
    assert "не разрешена" in verify(f"*** Move File: {allowed} -> {denied}")
    assert "не удалось определить" in verify("unknown patch")
