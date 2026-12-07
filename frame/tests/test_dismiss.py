"""Button D: dismiss the warning map (POST /dismiss), and show it again."""

from test_frame import run_main, stub_network
from test_radar_mode import _posts


def test_rest_returns_d_on_a_d_press(frame, monkeypatch):
    for b in ("a", "b", "c"):
        monkeypatch.setattr(getattr(frame.inky, "button_" + b), "raw", lambda: False)
    seq = [False, False, True]
    monkeypatch.setattr(frame.inky.button_d, "raw", lambda: seq.pop(0) if seq else False)
    assert frame.rest(1) == "d"


def test_rest_ignores_d_already_held_at_entry(frame, monkeypatch):
    clock = [0]
    monkeypatch.setattr(__import__("time"), "ticks_ms", lambda: clock.__setitem__(0, clock[0] + 20000) or clock[0])
    monkeypatch.setattr(frame.inky.button_d, "raw", lambda: True)
    assert frame.rest(1) is None


def test_d_while_waiting_dismisses_and_redraws(frame, monkeypatch):
    frame.inky.rtc_wake = True
    calls = run_main(frame, monkeypatch, presses=["d"], cycles=2)
    assert calls[1]["dismiss"] is True and calls[1]["force"] is True and calls[1]["mode"] is None
    assert calls[0]["dismiss"] is False
    assert "button d" in frame.logged


def test_d_that_woke_the_board_counts(frame, monkeypatch):
    frame.inky.rtc_wake = True
    frame.inky.button_d.pressed = True
    calls = run_main(frame, monkeypatch, cycles=1)
    assert calls[0]["dismiss"] is True


def test_cycle_posts_dismiss_then_draws(frame, monkeypatch):
    shown = stub_network(frame, monkeypatch, info={"hash": "h1", "size": 1, "sleep_minutes": 60})
    sent = _posts(frame, monkeypatch)
    frame.cycle({"hash": "h1"}, force=True, dismiss=True)
    assert sent == ["/dismiss"] and len(shown) == 1


def test_an_older_server_without_dismiss_still_redraws(frame, monkeypatch):
    shown = stub_network(frame, monkeypatch, info={"hash": "h1", "size": 1, "sleep_minutes": 60})
    _posts(frame, monkeypatch, fail=OSError("404"))
    frame.cycle({"hash": "h1"}, force=True, dismiss=True)
    assert len(shown) == 1 and any("dismiss failed" in line for line in frame.logged)
