import json
import os, stat, sys, xml.etree.ElementTree as ET
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import rsxtest as r


def cfg(tmp_path, **env):
    e = {"TARGET_HOST": "the target", "TARGET_USER": "1,54", "TARGET_PASSWORD": "s3cret!"}
    e.update(env)
    return r.Config(e, tmp_path)


def run(tmp_path, tests, rules, host=None, **kw):
    model = {"variables": {"PW": {"secure": True}, "DIR": {"value": "SY:[X]"}},
             "targets": [{"name": "app", "remoteRoot": "SY:[X]", "tests": tests}]}
    c = cfg(tmp_path, TARGET_VAR_PW="hunter2")
    t = r.FakeTransport(rules, **kw)
    runner = r.Runner(model, c, t, host_runner=host or (lambda cmd, cwd, ms: (0, "", "", False)),
                      sleep=lambda s: None, stability_wait=0)
    return runner, t, runner.run([])


def test_expect_and_fail_if(tmp_path):
    _, _, res = run(tmp_path, [
        {"name": "ok", "command": "RUN APP", "expect": "all good"},
        {"name": "bad", "command": "RUN APP2", "expect": "never"},
        {"name": "neg", "command": "RUN APP3", "failIf": "TRAP"}],
        [("RUN APP$", "all good\r\n"), ("RUN APP2", "something\r\n"), ("RUN APP3", "TRAP 4\r\n")])
    assert [x.status for x in res] == ["passed", "failed", "failed"]
    assert "did not find 'never'" in res[1].message and "negative" in res[2].message


def test_mcr_error_fails(tmp_path):
    _, _, res = run(tmp_path, [{"name": "t", "command": "INS X"}], [("INS", "INS -- Task not found\r\n")])
    assert res[0].status == "failed" and "RSX system error" in res[0].message


def test_variables_and_working_dir(tmp_path):
    _, t, res = run(tmp_path, [{"name": "t", "command": "DIR ${DIR}", "expect": "listed"}], [("DIR SY:\\[X\\]", "listed\r\n")])
    assert res[0].status == "passed" and t.started_in == "SY:[X]"


def test_interactions_send_values_and_mask_secrets(tmp_path):
    logs = []
    model = {"variables": {"PW": {"secure": True}}, "targets": [{"name": "app", "tests": [
        {"name": "login", "command": "RUN APP", "expect": "welcome",
         "expectInput": [{"expect": "Password:", "sendValue": "PW"},
                         {"expect": "ok", "sendString": "quit\\n"}]}]}]}
    c = cfg(tmp_path, TARGET_VAR_PW="hunter2")
    t = r.FakeTransport([("RUN APP", "Password:"), ("hunter2", "ok"), ("quit", "welcome\r\n")])
    runner = r.Runner(model, c, t, sleep=lambda s: None, stability_wait=0, log_file=tmp_path / "x.log")
    res = runner.run([])
    assert res[0].status == "passed", res[0].message
    assert "hunter2" in "".join(t.written)                       # the target got it
    assert "hunter2" not in (tmp_path / "x.log").read_text()      # the log did not
    assert "XXXXXX" in (tmp_path / "x.log").read_text()


def test_host_command_and_expect_host(tmp_path):
    def host(cmd, cwd, ms):
        return (0, "digest=ABC123\n", "", False) if cmd.startswith("sha") else (0, "", "", False)
    model = {"targets": [{"name": "a", "tests": [
        {"name": "h", "command": "GO", "expectHost": "abc123",
         "expectInput": [{"expect": "ready", "hostCommand": "sha1 file"}]}]}]}
    t = r.FakeTransport([("GO", "ready")])
    res = r.Runner(model, cfg(tmp_path), t, host_runner=host, sleep=lambda s: None, stability_wait=0).run([])
    assert res[0].status == "passed", res[0].message


def test_task_active_is_retried(tmp_path):
    model = {"targets": [{"name": "a", "tests": [
        {"name": "h", "command": "RUN X", "expectInput": [{"expect": "go", "sendString": "x"}]}]}]}
    t = r.FakeTransport([("RUN X", "MCR -- Task active\r\n"), ("RUN X", "go")])
    res = r.Runner(model, cfg(tmp_path), t, sleep=lambda s: None, stability_wait=0).run([])
    assert res[0].status == "passed", res[0].message
    assert sum(w.strip() == "RUN X" for w in t.written) == 2


def test_setup_and_cleanup_run_even_when_the_test_fails(tmp_path):
    seen = []
    def host(cmd, cwd, ms):
        seen.append(cmd); return (0, "", "", False)
    _, t, res = run(tmp_path, [{"name": "t", "command": "RUN", "expect": "no", "setupHost": "mk", "cleanupHost": "rm",
                                "setupTarget": "SETUP", "cleanupTarget": "CLEAN"}],
                    [("RUN", "x\r\n")], host=host, repeat=True)
    assert res[0].status == "failed" and seen == ["mk", "rm"]
    assert [w.strip() for w in t.written] == ["SETUP", "RUN", "CLEAN"]


def test_selection_patterns(tmp_path):
    model = {"targets": [{"name": "smb", "tests": [{"name": "a", "command": "x"}, {"name": "b", "command": "x"}]},
                         {"name": "ssh", "tests": [{"name": "a", "command": "x"}]}]}
    run_ = r.Runner(model, cfg(tmp_path), r.FakeTransport())
    names = lambda pats: ["%s.%s" % (t["name"], x["name"]) for t, x in run_.select(pats)]
    assert names([]) == ["smb.a", "smb.b", "ssh.a"]
    assert names(["smb.*"]) == ["smb.a", "smb.b"]
    assert names(["*.a"]) == ["smb.a", "ssh.a"]
    assert names(["ssh"]) == ["ssh.a"]


def test_junit_report(tmp_path):
    _, _, res = run(tmp_path, [{"name": "ok", "command": "A", "expect": "x"}, {"name": "no", "command": "B", "expect": "y"}],
                    [("A", "x\r\n"), ("B", "z\r\n")])
    (path,) = r.write_junit(res, tmp_path / "junit")
    suite = ET.parse(path).getroot()
    assert suite.get("tests") == "2" and suite.get("failures") == "1"
    cases = suite.findall("testcase")
    assert cases[0].find("failure") is None and cases[1].find("failure") is not None


def test_env_file_must_be_private_and_environment_wins(tmp_path):
    f = tmp_path / "target.env"
    f.write_text("TARGET_HOST=filehost\nTARGET_USER='1,54'\n# c\n")
    os.chmod(f, 0o644)
    with pytest.raises(r.ConfigError):
        r.load_env_file(f, {})
    os.chmod(f, 0o600)
    env = {"TARGET_HOST": "envhost"}
    r.load_env_file(f, env)
    assert env["TARGET_HOST"] == "envhost" and env["TARGET_USER"] == "1,54"


def test_mount_transport_copies_by_rsx_spec_and_syncs(tmp_path):
    src = tmp_path / "a.tsk"; src.write_bytes(b"\x01\x02")
    mt = r.MountTransport("file://" + str(tmp_path / "vol"))
    mt.put(src, "SY:[1,54]APP.TSK")
    mt.put(src, "SY:[SMB]X.OLB")
    assert (tmp_path / "vol" / "001054" / "app.tsk").read_bytes() == b"\x01\x02"
    assert (tmp_path / "vol" / "smb" / "x.olb").exists()
    mt.sync()


def test_the_names_of_a_mounted_directory_are_listed_without_a_stat_per_file(tmp_path, monkeypatch):
    """over an SMB mount every stat is a round trip: a directory of thousands of versions took minutes to list, and
    the run looked hung.  Only the names are needed to know what can be copied on the target."""
    vol = tmp_path / "vol" / "smb"; vol.mkdir(parents=True)
    for n in ("dir.txt", "Smbfix.dat", "a.tsk"):
        (vol / n).write_bytes(b"x")
    mt = r.MountTransport("file://" + str(tmp_path / "vol"))
    real = os.scandir

    class NoStat:
        def __init__(self, e): self.e, self.name = e, e.name
        def is_file(self): return self.e.is_file()
        def stat(self): raise AssertionError("stat on a mount")

    class Scan:
        def __init__(self, d): self.it = real(d)
        def __enter__(self): return self
        def __exit__(self, *a): self.it.close()
        def __iter__(self): return (NoStat(e) for e in self.it)
    monkeypatch.setattr(r.os, "scandir", lambda d: Scan(d))
    assert mt.names("SY:[SMB]") == {"dir.txt", "smbfix.dat", "a.tsk"}


def test_the_stager_finds_the_target_data_files_by_name_only(tmp_path):
    class Names(r.FakeFiles):
        def list(self, remote_dir): raise AssertionError("list stats every file: ask for the names")
        def names(self, remote_dir): return {"dir.txt"}
    files = Names()
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    assert st.remote_names("SY:[SMB]") == {"dir.txt"}


def test_fallback_files_use_ftp_when_the_mount_fails(tmp_path):
    class Boom(r.FileTransport):
        def put(self, local, remote): raise OSError("stale file handle")
    fake = r.FakeFiles()
    log = []
    ff = r.FallbackFiles(Boom(), fake, log.append)
    src = tmp_path / "a.tsk"; src.write_bytes(b"x")
    ff.put(src, "LB:[T]A.TSK")
    assert fake.files == {"LB:[T]A.TSK": b"x"} and "falling back" in log[0]


def test_ftp_path_form_and_binary_extensions():
    assert r.FtpTransport.path("LB:[TESTME]A.TSK") == "[TESTME]A.TSK"
    assert r.FtpTransport.path("A.TSK") == "A.TSK"


def test_stager_stages_tasks_from_the_tree_and_makes_them_contiguous(tmp_path):
    tree = tmp_path / "tree" / "app"; tree.mkdir(parents=True)
    (tree / "tst.tsk").write_bytes(b"1"); (tree / "other.tsk").write_bytes(b"2")
    files = r.FakeFiles()
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    t = r.FakeTransport(repeat=True)
    target = {"name": "tst", "remoteRoot": "SY:[APP]"}
    done = st.stage(target, {"command": "run tst"}, t, lambda s: None)
    assert done == ["tst.tsk"] and "LB:[TESTME]TST.TSK" in files.files and files.synced == 1
    assert [w.strip() for w in t.written] == ["pip tst.tsk/co/nv=tst.tsk;1", "pip tst.tsk;1/de"]
    st.clean(t, lambda s: None)
    assert t.written[-1].strip() == "pip LB:[TESTME]*.*;*/de"


def test_crash_is_a_failure_and_postmortem_dumps_are_kept(tmp_path):
    class PmdFiles(r.FakeFiles):
        def __init__(self): super().__init__(); self.n = 0
        def list(self, d):
            self.n += 1
            return {} if self.n == 1 else {"app.pmd": (10, 1.0)}
        def get(self, remote, local): local.write_bytes(b"dump")
    model = {"targets": [{"name": "a", "tests": [{"name": "t", "command": "RUN A"}]}]}
    t = r.FakeTransport([("RUN A", "ABORTED  PC: 000412\r\n")])
    files = PmdFiles()
    res = r.Runner(model, cfg(tmp_path), t, files, sleep=lambda s: None, stability_wait=0).run([])
    assert res[0].status == "failed" and "crashed" in res[0].message
    assert (tmp_path / "test-results/artifacts/a.t/app.pmd").read_bytes() == b"dump"


def test_stager_redirects_the_installed_path_to_the_scratch_directory(tmp_path):
    st = r.Stager(tmp_path, r.FakeFiles(), "LB:[TESTME]")
    target = {"name": "dnsupd", "remoteRoot": "SY:[CRYPTO]"}
    assert st.redirect(target, "RUN SY:[CRYPTO]DNSUPD") == "RUN LB:[TESTME]DNSUPD"
    assert st.redirect(target, "run [crypto]x") == "run LB:[TESTME]x"
    assert st.redirect(target, "DNS -T A the target") == "DNS -T A the target"


def test_redactor_masks_whole_words_only():
    from rsxtest import Redactor
    r = Redactor(["test", "t3sting!"])
    assert r("connect x test t3sting!") == "connect x XXXXXX XXXXXX"
    assert r("run testlock and tstest") == "run testlock and tstest"


def test_stager_finds_command_files_in_the_sources_and_follows_at_references(tmp_path):
    tree = tmp_path / "tree" / "proj"
    tree.mkdir(parents=True)
    (tree / "prog.tsk").write_bytes(b"\0" * 8)
    src = tmp_path / "test"
    src.mkdir()
    (src / "setup.cmd").write_text("abo X\n@inner.cmd\nins prog\n")
    (src / "inner.cmd").write_text("pip x.dat/de\n")
    files = r.FakeFiles()
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]", sources=tmp_path)
    got = st.stage({"name": "prog", "remoteRoot": "SY:[PROJ]"}, {"command": "run prog", "setupTarget": "@setup.cmd"},
                   r.FakeTransport(), lambda m: None)
    assert sorted(got) == ["inner.cmd", "prog.tsk", "setup.cmd"]


def test_stager_stages_hex_and_pem_fixtures_named_in_a_command_file(tmp_path):
    tree = tmp_path / "tree" / "proj"
    tree.mkdir(parents=True)
    (tree / "prog.tsk").write_bytes(b"\0" * 8)
    fx = tmp_path / "tests" / "fixtures"
    fx.mkdir(parents=True)
    (fx / "k.hex").write_text("00\n")
    (fx / "c.pem").write_text("-----\n")
    (tmp_path / "tests" / "setup.cmd").write_text("run prog/cmd=\"prog OUT.DER=k.hex\"\nrun prog/cmd=\"prog c.pem\"\n")
    st = r.Stager(tmp_path / "tree", r.FakeFiles(), "LB:[TESTME]", sources=tmp_path)
    got = st.stage({"name": "prog", "remoteRoot": "SY:[PROJ]"}, {"command": "run prog", "setupTarget": "@setup.cmd"},
                   r.FakeTransport(), lambda m: None)
    assert "k.hex" in got and "c.pem" in got


class RecordingFtp:
    def __init__(self):
        self.cmds = []

    def voidcmd(self, c):
        self.cmds.append(c)

    def storbinary(self, c, fh):
        self.cmds.append(c)

    def storlines(self, c, fh):
        self.cmds.append(c)


def test_ftp_leaves_block_mode_before_a_text_file(tmp_path):
    (tmp_path / "a.tsk").write_bytes(b"\0\0")
    (tmp_path / "b.cmd").write_text("abo X\n")
    ft = r.FtpTransport("ftp://target.example", "u", "p")
    ft._ftp = RecordingFtp()
    ft.put(tmp_path / "a.tsk", "LB:[TESTME]A.TSK")
    ft.put(tmp_path / "b.cmd", "LB:[TESTME]B.CMD")
    assert ft._ftp.cmds == ["TYPE I", "BLOCK", "STOR [TESTME]A.TSK", "STRU F", "TYPE A", "STOR [TESTME]B.CMD"]


def test_cleanup_hooks_run_after_a_failure_and_a_bad_cleanup_is_logged(tmp_path):
    model = {"targets": [{"name": "t", "tests": [{"name": "x", "command": "run x", "expect": "NEVER",
                                                  "cleanupTarget": "@bye.cmd"}]}]}
    fake = r.FakeTransport([("run x", "hello\n"), ("@bye.cmd", "CLI -- Command file open error\n")])
    cfg = r.Config({"TARGET_HOST": "h", "TARGET_RESULTS_DIR": str(tmp_path)}, tmp_path)
    log = tmp_path / "log.txt"
    run = r.Runner(model, cfg, fake, log_file=log, sleep=lambda s: None, stability_wait=0)
    res = run.run([])
    assert res[0].status == "failed"
    text = log.read_text()
    assert "cleanupTarget: @bye.cmd" in text and "cleanupTarget reported: CLI -- Command file open error" in text


def test_failed_interaction_leaves_the_application_prompt_and_the_next_test_still_works(tmp_path):
    """a test that fails inside a task's own prompt (SMB>) must not leave the session there: the runner sends ^Z and checks
    MCR is back with TIM before the cleanup and the next test (every later 'run X' was parsed by the SMB CLI before)"""
    model = {"targets": [{"name": "a", "tests": [
        {"name": "first", "command": "RUN SMBCLI", "expectInput": [{"expect": "never shown", "sendString": "x"}],
         "cleanupTarget": "CLEAN"},
        {"name": "second", "command": "RUN OTHER", "expect": "fine"}]}]}
    state = {"app": False}

    class AppTransport(r.FakeTransport):
        def write(self, text):
            self.written.append(text)
            line = text.strip("\r\n")
            if text == "\x1a":
                state["app"] = False
                self._buf += "\r\n" + self.prompt
            elif state["app"]:
                self._buf += "Parse error - \r\n" + line + "\r\n\r\nSMB>"
            elif line.upper() == "RUN SMBCLI":
                state["app"] = True
                self._buf += "SMB>"
            elif line.upper() == "TIM":
                self._buf += "12:00:00 25-DEC-26\r\n" + self.prompt
            elif line.upper() == "RUN OTHER":
                self._buf += "fine\r\n" + self.prompt
            else:
                self._buf += self.prompt

        def at_prompt(self):
            return self._buf.rstrip().endswith(">")          # like the real transport: SMB> looks like a prompt too

        def read_until_prompt(self, timeout_ms):
            m = re.search(r">\s*$", self._buf)
            if not m:
                raise r.TestTimeout("no prompt")
            out, self._buf = self._buf, ""
            return out

    import re
    t = AppTransport(prompt="MCR>")
    res = r.Runner(model, cfg(tmp_path), t, sleep=lambda s: None, stability_wait=0).run([])
    assert [x.status for x in res] == ["failed", "passed"], [(x.status, x.message) for x in res]
    assert "\x1a" in t.written
    assert t.written.index("\x1a") < [w.strip() for w in t.written].index("CLEAN")      # recovered before the cleanup


def test_stager_stages_a_help_file_named_in_the_command(tmp_path):
    """help/fil:SY:[APP]NAME.HLP topic: without NAME.HLP in the scratch directory HELP answers 'Unknown HELP qualifier'"""
    tree = tmp_path / "tree" / "app"; tree.mkdir(parents=True)
    (tree / "tool.hlp").write_text("1 SHOW\n")
    files = r.FakeFiles()
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    t = r.FakeTransport(repeat=True)
    done = st.stage({"name": "tool", "remoteRoot": "SY:[APP]"}, {"command": "help/fil:SY:[APP]TOOL.HLP show"}, t, lambda s: None)
    assert done == ["tool.hlp"] and "LB:[TESTME]TOOL.HLP" in files.files


def test_run_empties_the_scratch_directory_before_staging(tmp_path):
    """a killed run leaves its files in LB:[TESTME]; their versions (;2, ;5 ...) made 'pip X/co/nv=X;1' fail for the next run"""
    tree = tmp_path / "tree" / "app"; tree.mkdir(parents=True)
    (tree / "tst.tsk").write_bytes(b"1")
    files = r.FakeFiles()
    t = r.FakeTransport(repeat=True)
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    model = {"targets": [{"name": "tst", "remoteRoot": "SY:[APP]", "tests": [{"name": "go", "command": "run tst"}]}]}
    r.Runner(model, cfg(tmp_path), t, files=files, sleep=lambda s: None, stability_wait=0, stager=st).run([])
    cmds = [w.strip() for w in t.written]
    wipe = cmds.index("pip LB:[TESTME]*.*;*/de")
    assert wipe < cmds.index("pip tst.tsk/co/nv=tst.tsk;1")


def test_a_cancelled_run_leaves_the_task_prompt_and_cleans_the_scratch_directory(tmp_path):
    tree = tmp_path / "tree" / "app"; tree.mkdir(parents=True)
    (tree / "tst.tsk").write_bytes(b"1")
    files = r.FakeFiles()
    t = r.FakeTransport(repeat=True)
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    model = {"targets": [{"name": "tst", "remoteRoot": "SY:[APP]", "tests": [{"name": "go", "command": "run tst"}]}]}
    runner = r.Runner(model, cfg(tmp_path), t, files=files, sleep=lambda s: None, stability_wait=0, stager=st)

    def cancel(target, test):
        raise KeyboardInterrupt
    runner.run_test = cancel
    try:
        runner.run([])
        raise AssertionError("the interrupt must propagate")
    except KeyboardInterrupt:
        pass
    cmds = t.written
    assert "\x1a" in cmds
    last_z = max(i for i, w in enumerate(cmds) if w == "\x1a")
    assert any("testme.dir" in w for w in cmds[last_z:]), cmds      # the directory is removed after the session is back at MCR


def test_a_cancelled_run_does_not_stay_running_in_its_status_file(tmp_path):
    """a cancel before or between tests left state=running for ever: a view then shows a run that is long gone"""
    model = {"targets": [{"name": "tst", "remoteRoot": "SY:[APP]", "tests": [{"name": "go", "command": "run tst"}]}]}
    c = cfg(tmp_path)
    runner = r.Runner(model, c, r.FakeTransport(repeat=True), sleep=lambda s: None, stability_wait=0)

    def cancel(target, test):
        raise KeyboardInterrupt
    runner.run_test = cancel
    try:
        runner.run([])
        raise AssertionError("the interrupt must propagate")
    except KeyboardInterrupt:
        pass
    st = json.loads((c.results / "status" / "run.status.json").read_text())
    assert st["state"] == "failed" and st["interrupted"] is True and st["message"] == "cancelled", st
    assert st["total"] == 1 and st["completed"] == 0


def test_status_counts_completed_tests_and_groups_not_the_one_just_started(tmp_path):
    """the count a status bar shows advances when a test (and a target group) finishes, not when the next one begins"""
    model = {"targets": [
        {"name": "a", "remoteRoot": "SY:[A]", "tests": [{"name": "t1", "command": "run a"}, {"name": "t2", "command": "run a"}]},
        {"name": "b", "remoteRoot": "SY:[B]", "tests": [{"name": "t1", "command": "run b"}]}]}
    c = cfg(tmp_path)
    t = r.FakeTransport(repeat=True)
    runner = r.Runner(model, c, t, sleep=lambda s: None, stability_wait=0)
    seen = []
    orig = runner.status

    def spy(**f):
        orig(**f)
        seen.append(json.loads((c.results / "status" / "run.status.json").read_text()))
    runner.status = spy
    runner.run([])
    running = [s for s in seen if s.get("state") == "running" and "currentTest" in s]
    assert [(s["completed"], s["groupsCompleted"]) for s in running] == [(0, 0), (1, 0), (2, 1)]
    assert all(s["groupCount"] == 2 and s["total"] == 3 for s in running)
    last = seen[-1]
    assert last["completed"] == 3 and last["groupsCompleted"] == 2
    after = [s for s in seen if s.get("state") == "running" and s.get("completed") == 1 and "currentTest" not in s]
    assert after, "no status written when a test finishes"


def test_status_names_who_is_running_it(tmp_path, monkeypatch):
    """a view that did not start the run shows who did: terminal by default, or RSX_RUNNER (extension, mcp:<agent>)"""
    c = cfg(tmp_path)
    model = {"targets": [{"name": "a", "remoteRoot": "SY:[A]", "tests": [{"name": "t1", "command": "run a"}]}]}
    monkeypatch.delenv("RSX_RUNNER", raising=False)
    r.Runner(model, c, r.FakeTransport(repeat=True), sleep=lambda s: None, stability_wait=0).run([])
    st = json.loads((c.results / "status" / "run.status.json").read_text())
    assert st["runner"]["kind"] == "terminal" and st["runner"]["pid"] == os.getpid()
    assert st["runner"]["user"] and st["runner"]["host"]
    monkeypatch.setenv("RSX_RUNNER", "mcp:claude")
    r.Runner(model, c, r.FakeTransport(repeat=True), sleep=lambda s: None, stability_wait=0).run([])
    st = json.loads((c.results / "status" / "run.status.json").read_text())
    assert st["runner"]["kind"] == "mcp" and st["runner"]["name"] == "claude"


def test_fallback_files_list_falls_back_when_the_mount_shows_nothing(tmp_path):
    """an unmounted share is an empty directory: a listing of nothing is a failed mount, not an empty LB:"""
    class Empty(r.FileTransport):
        def list(self, d): return {}
    class Full(r.FileTransport):
        def list(self, d): return {"a.olb": (1, 0.0)}
    log = []
    assert r.FallbackFiles(Empty(), Full(), log.append).list("LB:[1,1]") == {"a.olb": (1, 0.0)}
    assert "falling back" in log[0]


def test_stager_finds_command_files_named_in_nested_interaction_actions(tmp_path):
    """expectInput[].actions[].sendString "@TXCMP" names a command file the test needs on the target"""
    tree = tmp_path / "tree" / "app"; tree.mkdir(parents=True)
    (tree / "txcmp.cmd").write_text("pip a.txt/li\n")
    files = r.FakeFiles()
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    test = {"name": "x", "command": "run smbcli", "expectInput": [
        {"expect": ">", "actions": [{"hostCommand": "py a.py"}, {"sendString": "@TXCMP\\r"}]},
        {"expect": "ok", "sendString": "bye\\r"}]}
    done = st.stage({"name": "app", "remoteRoot": "SY:[APP]"}, test, r.FakeTransport(repeat=True), lambda s: None)
    assert "txcmp.cmd" in done


def test_an_unmounted_share_is_not_written_to(tmp_path):
    """~/net/target.lb is a plain directory when the share is down: a put must fail (and fall back to ftp), not
    quietly copy the files onto the host's disk"""
    base = tmp_path / "target.lb"; base.mkdir()
    mt = r.MountTransport("file://" + str(base), require_mount=True)
    src = tmp_path / "a.tsk"; src.write_bytes(b"x")
    try:
        mt.put(src, "LB:[TESTME]A.TSK")
        raise AssertionError("wrote to an unmounted directory")
    except OSError:
        pass
    assert not (base / "testme").exists()
    for op in (lambda: mt.get("LB:[TESTME]A.TSK", tmp_path / "o"), lambda: mt.list("LB:[1,1]")):
        try:
            res = op()
            assert not res, "an unmounted share must not list or read"
        except OSError:
            pass


def test_open_files_requires_the_mount_when_it_has_an_ftp_fallback(tmp_path):
    base = tmp_path / "vol"; base.mkdir()
    f = r.open_files("file://" + str(base), r.Config({"TARGET_HOST": "the target.example", "TARGET_USER": "u", "TARGET_PASSWORD": "p"}, tmp_path))
    assert isinstance(f, r.FallbackFiles) and f.a.require_mount is True


def test_stager_copies_data_files_the_tree_lacks_from_the_targets_own_directory(tmp_path):
    """DIR.TXT, TEST.KEY ...: test data that lives in the target's remoteRoot (SY:[SMB]) and not in the build tree is copied
    on the target into the scratch directory, since the tests run there"""
    tree = tmp_path / "tree" / "smb"; tree.mkdir(parents=True)
    (tree / "t.cmd").write_text("pip a=b\n")

    class Files(r.FakeFiles):
        def list(self, remote_dir):
            assert remote_dir.upper().startswith("SY:[SMB]")
            return {"dir.txt": (10, 0.0), "test.key": (32, 0.0), "other.txt": (1, 0.0)}
    files = Files()
    st = r.Stager(tmp_path / "tree", files, "LB:[TESTME]")
    t = r.FakeTransport(repeat=True)
    test = {"name": "x", "command": "run smbcli", "expectInput": [{"expect": ">", "sendString": "PIP SM0:[0,0]A.TMP=DIR.TXT\\r"},
                                                                {"expect": ">", "sendString": "PIP B=TEST.KEY\\r"}]}
    done = st.stage({"name": "smb", "remoteRoot": "SY:[SMB]"}, test, t, lambda s: None)
    cmds = [w.strip().lower() for w in t.written]
    assert "pip lb:[testme]dir.txt=sy:[smb]dir.txt" in cmds
    assert "pip lb:[testme]test.key=sy:[smb]test.key" in cmds
    assert not any("other.txt" in c for c in cmds)                 # only what the test names
    assert "dir.txt" in [d.lower() for d in done]


def test_stager_does_not_copy_a_data_file_it_already_staged_from_the_tree(tmp_path):
    tree = tmp_path / "tree" / "smb"; tree.mkdir(parents=True)
    (tree / "dir.txt").write_text("x")

    class Files(r.FakeFiles):
        def list(self, remote_dir): return {"dir.txt": (1, 0.0)}
    st = r.Stager(tmp_path / "tree", Files(), "LB:[TESTME]")
    t = r.FakeTransport(repeat=True)
    st.stage({"name": "smb", "remoteRoot": "SY:[SMB]"}, {"name": "x", "command": "type dir.txt"}, t, lambda s: None)
    assert not any("=sy:[smb]dir.txt" in w.lower() for w in t.written)


def test_the_copy_is_made_once_per_scratch_directory_not_once_per_test(tmp_path):
    tree = tmp_path / "tree" / "smb"; tree.mkdir(parents=True)

    class Files(r.FakeFiles):
        def list(self, remote_dir): return {"dir.txt": (1, 0.0)}
    st = r.Stager(tmp_path / "tree", Files(), "LB:[TESTME]")
    t = r.FakeTransport(repeat=True)
    for _ in range(2):
        st.stage({"name": "smb", "remoteRoot": "SY:[SMB]"}, {"name": "x", "command": "type dir.txt"}, t, lambda s: None)
    assert sum("=sy:[smb]dir.txt" in w.lower() for w in t.written) == 1


def _skip_model(tests):
    return {"variables": {"H": {}, "U": {"value": "dflt"}, "PW": {"secure": True}},
            "targets": [{"name": "app", "tests": tests}]}


def test_a_variable_without_a_default_comes_from_the_environment(tmp_path):
    v, secure = r.resolve_variables(_skip_model([]), cfg(tmp_path, TARGET_VAR_H="host1", TARGET_VAR_PW="pw"))
    assert v["H"] == "host1" and v["U"] == "dflt" and v["PW"] == "pw"
    v, _ = r.resolve_variables(_skip_model([]), cfg(tmp_path))
    assert v["H"] == "" and v["PW"] == ""


def test_a_test_whose_required_variables_are_missing_is_skipped_with_a_warning(tmp_path):
    logs = []
    tests = [{"name": "needs", "command": "RUN APP", "requires": ["H", "PW"], "expect": "ok"},
             {"name": "plain", "command": "RUN APP", "expect": "ok"}]
    t = r.FakeTransport([("RUN APP", "ok\r\n")])
    runner = r.Runner(_skip_model(tests), cfg(tmp_path, TARGET_VAR_PW="pw"), t, sleep=lambda s: None,
                      stability_wait=0, log_file=tmp_path / "x.log")
    res = runner.run([])
    assert [x.status for x in res] == ["skipped", "passed"]
    assert "H" in res[0].message and "PW" not in res[0].message           # names what is missing, nothing else
    assert "WARNING" in (tmp_path / "x.log").read_text()
    assert sum("RUN APP" in w for w in t.written) == 1                    # the skipped test did not run


def test_a_test_with_its_required_variables_runs(tmp_path):
    tests = [{"name": "needs", "command": "RUN APP ${H}", "requires": ["H", "PW"], "expect": "ok"}]
    t = r.FakeTransport([("RUN APP host1", "ok\r\n")])
    res = r.Runner(_skip_model(tests), cfg(tmp_path, TARGET_VAR_H="host1", TARGET_VAR_PW="pw"), t,
                   sleep=lambda s: None, stability_wait=0).run([])
    assert res[0].status == "passed", res[0].message


def test_expected_prompts_may_name_variables(tmp_path):
    tests = [{"name": "p", "command": "RUN APP", "expect": "bye",
              "expectInput": [{"expect": "/home/${U}>", "sendString": "quit\\n"}]}]
    t = r.FakeTransport([("RUN APP", "/home/dflt>"), ("quit", "bye\r\n")])
    res = r.Runner(_skip_model(tests), cfg(tmp_path), t, sleep=lambda s: None, stability_wait=0).run([])
    assert res[0].status == "passed", res[0].message


def test_skipped_tests_do_not_count_as_failures(tmp_path):
    tests = [{"name": "needs", "command": "RUN APP", "requires": ["H"]}]
    runner = r.Runner(_skip_model(tests), cfg(tmp_path), r.FakeTransport([]), sleep=lambda s: None, stability_wait=0)
    runner.run([])
    assert [x.status for x in runner.results] == ["skipped"]
    assert not [x for x in runner.results if x.status not in ("passed", "skipped")]


def test_host_commands_get_the_model_variables_as_environment_variables(tmp_path):
    """A host script reads RSXVAR_<NAME> (non-alphanumerics become _): secrets stay off the command line."""
    model = {"variables": {"sshd-user": {}, "sshd-password": {"secure": True}},
             "targets": [{"name": "a", "tests": [{"name": "h", "command": "GO",
                          "expectInput": [{"expect": "ready", "hostCommand": "echo $RSXVAR_SSHD_USER:$RSXVAR_SSHD_PASSWORD"}],
                          "expectHost": "bob:s3cr3t"}]}]}
    t = r.FakeTransport([("GO", "ready")])
    runner = r.Runner(model, cfg(tmp_path, **{"TARGET_VAR_sshd-user": "bob", "TARGET_VAR_sshd-password": "s3cr3t"}), t,
                      sleep=lambda s: None, stability_wait=0)
    res = runner.run([])
    assert res[0].status == "passed", res[0].message
