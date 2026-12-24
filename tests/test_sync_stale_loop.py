"""«Окно висит на „Синхронизатор получил просьбу“»: run.lock остался от цикла, который упал или завис, — окно считало,
что цикл жив, клало просьбу «wake» и ждало бесконечно, а `sysai-agent update` отвечал «ставить нечего», хотя окно
отставало. Теперь цикл подаёт признак жизни, застрявший run.lock забирается, а отчёт говорит и про окно."""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents" / "sync"))

from sysai_agent import cli, core  # noqa: E402


def _age(home: Path, seconds: float) -> None:
    old = time.time() - seconds
    for name in ("run.lock", "state.json"):
        if (home / name).exists():
            os.utime(home / name, (old, old))


def test_a_lock_with_a_live_pid_but_no_sign_of_life_is_stale(tmp_path, monkeypatch):
    (tmp_path / "run.lock").write_text(str(os.getppid()), encoding="utf-8")
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    assert core.loop_state(tmp_path)["state"] == "running"
    _age(tmp_path, core.STALE + 60)
    assert core.loop_state(tmp_path)["state"] == "stale"
    assert core.wake(tmp_path) is False, "просьбу никто не заберёт — не кладём её и говорим об этом"
    assert not (tmp_path / "wake").exists()
    os.utime(tmp_path / "state.json")  # пульс старого цикла пишет state.json — значит, жив
    assert core.loop_state(tmp_path)["state"] == "running"
    assert core.loop_state(tmp_path / "нет")["state"] == "none"


def test_a_stale_lock_is_taken_over_by_a_new_loop(tmp_path, monkeypatch):
    lock = tmp_path / "run.lock"
    lock.write_text(str(os.getppid()), encoding="utf-8")  # номер живого процесса: раньше этого хватало, чтобы уйти
    assert core._lock(tmp_path) is None, "свежий замок живого цикла не трогаем"
    _age(tmp_path, core.STALE + 60)
    got = core._lock(tmp_path)
    assert got == lock and lock.read_text(encoding="utf-8") == str(os.getpid())


def test_the_loop_beats_and_leaves_when_its_lock_was_taken(tmp_path, monkeypatch):
    lock = tmp_path / "run.lock"
    lock.write_text(str(os.getpid()), encoding="utf-8")
    _age(tmp_path, 120)
    before = lock.stat().st_mtime
    assert core._beat(lock) is True and lock.stat().st_mtime > before
    lock.write_text("999999", encoding="utf-8")  # другой цикл забрал замок, пока этот висел
    assert core._beat(lock) is False
    naps = []
    assert core._wait(tmp_path, core.BEAT + 5, naps.append, lock=lock) == "taken"
    assert len(naps) == core.BEAT, "уходит на первом же признаке жизни, а не досыпает"


def test_update_report_tells_the_window_lags_and_the_loop_is_silent(tmp_path, capsys):
    info = {"version": "0.4.23", "build": "a" * 64, "behind": False, "due": False, "auto_update": True, "tried": "",
            "error": "", "log": "", "offer": {"version": "0.4.23", "build": "a" * 64},
            "desktop": {"version": "0.18.9"}, "desktop_offer": {"version": "0.18.11", "sha256": "c" * 64},
            "desktop_behind": True, "loop": {"state": "stale", "beat_at": "2026-12-23T11:25:00+00:00"}}
    cli._print_update(info)
    text = capsys.readouterr().out
    assert "ставить нечего" not in text, "именно это скрывало отстающее окно"
    assert "Окно агента здесь:  0.18.9  ·  SYSAI отдаёт: 0.18.11" in text
    assert "Окно отстаёт" in text
    assert "Фоновый цикл:       не отвечает" in text and "2026-12-23T11:25:00" in text
