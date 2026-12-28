"""MuMu Player: its manager's JSON, the settings it needs, and connecting."""

import json

import pytest

from farmbot import mumu
from farmbot.config import Config
from farmbot.device import DeviceError

ONE = {"index": "0", "name": "Android Device", "is_android_started": True, "is_process_started": True,
       "adb_host_ip": "127.0.0.1", "adb_port": 16384}
SETTINGS_DONE = {"resolution_mode": "custom", "resolution_width.custom": "860.000000",
                 "resolution_height.custom": "672.000000", "resolution_dpi.custom": "240.000000",
                 "performance_mode": "custom", "performance_cpu.custom": "2", "performance_mem.custom": "4.000000",
                 "max_frame_rate": "60", "dynamic_adjust_frame_rate": "false", "vertical_sync": "false",
                 "phone_brand": "OnePlus", "phone_model": "OnePlus 10 Pro", "phone_miit": "NE2211",
                 "phone_imei": "868517049207404"}  # the instance COCFARM was tested on


def test_info_for_one_instance_or_several():
    one = mumu.parse_info(json.dumps(ONE))
    assert [(i.index, i.running, i.serial) for i in one] == [(0, True, "127.0.0.1:16384")]
    several = mumu.parse_info(json.dumps({"0": dict(ONE), "1": {"index": "1", "name": "Second",
                                                                 "is_android_started": False}}))
    assert [(i.index, i.running, i.serial) for i in several] == [(0, True, "127.0.0.1:16384"),
                                                                 (1, False, "127.0.0.1:16416")]


def test_settings_it_needs():
    assert mumu.setup_needed(SETTINGS_DONE) == {}
    changed = dict(SETTINGS_DONE, **{"resolution_width.custom": "2560.000000", "performance_cpu.custom": "4",
                                     "max_frame_rate": "120", "vertical_sync": "true", "phone_brand": "Xiaomi"})
    assert mumu.setup_needed(changed) == {"resolution_width.custom": "860", "performance_cpu.custom": "2",
                                          "max_frame_rate": "60", "vertical_sync": "false", "phone_brand": "OnePlus"}
    assert "phone_imei" not in mumu.WANTED  # its own identifiers are never copied


class FakeManager:
    """MuMuManager: an instance that starts when launched."""

    def __init__(self, started=False, settings=None):
        self.started = started
        self.settings = dict(settings or SETTINGS_DONE)
        self.calls = []

    def __call__(self, cmd):
        args = cmd[1:]
        self.calls.append(args)
        if args[:1] == ["info"]:
            return json.dumps(dict(ONE, is_android_started=self.started, is_process_started=self.started))
        if args[:1] == ["setting"] and "-a" in args:
            return json.dumps(self.settings)
        if args[:1] == ["setting"]:
            keys, values = args[4::4], args[6::4]
            self.settings.update(zip(keys, values))
            return "{}"
        if args[-1] == "launch":
            self.started = True
        if args[-1] == "shutdown":
            self.started = False
        return '{"errcode": 0}'


class FakeAdb:
    made = []

    def __init__(self, serial, adb):
        self.serial = serial
        FakeAdb.made.append(serial)

    def connect(self):
        pass

    def shell(self, *args):
        return "1"

    def foreground_package(self):
        return "com.android.launcher"


def test_open_starts_it_and_connects_on_its_address():
    manager = FakeManager(started=False)
    device = mumu.open_device(Config().device, run=manager, sleep=lambda s: None, clock=lambda: 0,
                              find=lambda: mumu.Install(mumu.Path("C:/MuMu/nx_main")), make=FakeAdb)
    assert device.serial == "127.0.0.1:16384"
    assert ["control", "-v", "0", "launch"] in manager.calls


def test_open_sets_the_screen_up_first():
    manager = FakeManager(started=True, settings={"resolution_mode": "tablet.1", "performance_mode": "middle"})
    mumu.open_device(Config().device, run=manager, sleep=lambda s: None, clock=lambda: 0,
                     find=lambda: mumu.Install(mumu.Path("C:/MuMu/nx_main")), make=FakeAdb)
    order = [c[-1] if c[0] == "control" else c[0] for c in manager.calls if c[0] in ("control", "setting")]
    assert order.index("shutdown") < order.index("launch")
    assert manager.settings["resolution_width.custom"] == "860" and manager.settings["resolution_mode"] == "custom"
    assert manager.settings["performance_cpu.custom"] == "2" and manager.settings["performance_mem.custom"] == "4"
    assert mumu.setup_needed(manager.settings) == {}  # everything is written in the one restart


def test_missing_mumu_or_instance():
    with pytest.raises(DeviceError, match="MuMu Player was not found"):
        mumu.open_device(Config().device, run=FakeManager(), find=lambda: None)
    cfg = Config().device
    cfg.mumu_index = 3
    with pytest.raises(DeviceError, match=r"has no instance 4 \(have: 1\)"):
        mumu.open_device(cfg, run=FakeManager(), find=lambda: mumu.Install(mumu.Path("C:/MuMu/nx_main")))


def test_touches_turn_with_a_portrait_touchscreen():
    from farmbot.device import TouchScreen, _rotation, _scaled
    portrait = TouchScreen("/dev/input/event4", 672, 860, rotation=1)  # MuMu: 860 x 672 shown, rotated 90
    assert _scaled(0, 0, (860, 672), portrait) == (672, 0)  # top left of the screen
    assert _scaled(859, 671, (860, 672), portrait) == (0, 860)
    assert _scaled(200, 450, (860, 672), portrait) == (221, 200)
    turned = TouchScreen("/dev/input/event4", 672, 860, rotation=3)
    assert _scaled(0, 0, (860, 672), turned) == (0, 860)
    assert _scaled(100, 50, (860, 672), TouchScreen("x", 859, 671)) == (100, 50)  # as the screen: unchanged
    assert _rotation("    mCurrentRotation=ROTATION_90") == 1 and _rotation("mCurrentRotation=ROTATION_270") == 3


class StateManager(FakeManager):
    """MuMuManager reporting a player_state: ``states`` are what info says, in turn."""

    def __init__(self, states, **kw):
        super().__init__(**kw)
        self.states = list(states)

    def __call__(self, cmd):
        args = cmd[1:]
        if args[:1] == ["info"]:
            self.calls.append(args)
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            started = state not in ("", "stopped")
            return json.dumps(dict(ONE, is_android_started=state == "start_finished", is_process_started=started,
                                   player_state=state, pid=4242))
        return super().__call__(cmd)


def test_an_instance_still_closing_is_waited_for_then_launched():
    manager = StateManager(["stopping", "stopping", "stopped", "starting_vm", "start_finished"])
    mumu.open_device(Config().device, run=manager, sleep=lambda s: None, clock=lambda: 0,
                     find=lambda: mumu.Install(mumu.Path("C:/MuMu/nx_main")), make=FakeAdb)
    assert ["control", "-v", "0", "launch"] in manager.calls


def test_a_virtual_machine_hung_starting_is_given_up_on_early():
    from farmbot.device import NoAnswer

    now = [0.0]

    def sleep(s):
        now[0] += s

    manager = StateManager(["starting_vm"])
    cfg = Config().device
    cfg.launch_timeout = 600
    with pytest.raises(NoAnswer, match="hung while starting"):
        mumu.open_device(cfg, run=manager, sleep=sleep, clock=lambda: now[0],
                         find=lambda: mumu.Install(mumu.Path("C:/MuMu/nx_main")), make=FakeAdb)
    assert mumu.VM_STUCK <= now[0] < mumu.VM_STUCK + 10


def test_an_instance_that_wont_close_has_its_process_ended(monkeypatch):
    killed = []
    monkeypatch.setattr(mumu.subprocess, "run", lambda cmd, **kw: killed.append(cmd))
    manager = StateManager(["stopping"])
    inst = mumu.parse_info(manager(["x", "info", "-v", "0"]))[0]
    out = mumu._wait_stopped(mumu.Install(mumu.Path("C:/MuMu/nx_main")), inst, manager, sleep=lambda s: None)
    assert not out.started
    assert killed and killed[0][:3] == ["taskkill", "/PID", "4242"]


def test_a_taskkill_that_hangs_is_given_up_on(monkeypatch):
    def hangs(cmd, **kw):
        raise mumu.subprocess.TimeoutExpired(cmd, kw["timeout"])  # (no timeout given: a KeyError)

    monkeypatch.setattr(mumu.subprocess, "run", hangs)
    manager = StateManager(["stopping"])
    inst = mumu.parse_info(manager(["x", "info", "-v", "0"]))[0]
    with pytest.raises(mumu.DeviceError, match="didn't close"):
        mumu._wait_stopped(mumu.Install(mumu.Path("C:/MuMu/nx_main")), inst, manager, sleep=lambda s: None)


def test_a_hang_names_ldplayers_leftover_service():
    hint = mumu._rival_hint(lambda: '"Ld9BoxSVC.exe","18300","Console","1","26,596 K"\n')
    assert "LDPlayer" in hint and "Task Manager" in hint
    assert mumu._rival_hint(lambda: '"explorer.exe","1","Console","1","9 K"\n') == ""


class NeverInFront(FakeAdb):
    def foreground_package(self):
        return ""


def _stalled(states, make, timeout=120.0):
    from farmbot.device import NoAnswer

    now = [0.0]

    def sleep(s):
        now[0] += s

    cfg = Config().device
    cfg.launch_timeout = timeout
    with pytest.raises(NoAnswer) as caught:
        mumu.open_device(cfg, run=StateManager(states), sleep=sleep, clock=lambda: now[0],
                         find=lambda: mumu.Install(mumu.Path("C:/MuMu/nx_main")), make=make)
    return str(caught.value), now[0]


def test_a_start_making_no_progress_is_given_up_on_early():
    message, waited = _stalled(["start_finished"], NeverInFront)
    assert "made no progress starting for 75s" in message
    assert "no app in front yet" in message  # what it was stuck at
    assert mumu.NO_PROGRESS <= waited < mumu.NO_PROGRESS + 10


def test_a_slow_boot_isnt_cut_short():
    message, waited = _stalled(["starting_android"], NeverInFront, timeout=120)
    assert "did not answer over ADB within 120s" in message
    assert waited >= 120


def test_a_start_that_keeps_changing_waits_the_whole_timeout():
    states = ["starting_vm"] * 10 + ["starting_android"] * 20 + ["start_finished"]  # progress, then stuck
    message, waited = _stalled(states, NeverInFront, timeout=60)
    assert "did not answer over ADB within 60s (MuMu says starting_android, Android not up)" in message


class SlowCloseManager(StateManager):
    """Still closing for a while after shutdown; writes that come before it has closed are lost."""

    def __call__(self, cmd):
        args = cmd[1:]
        if args[:1] == ["setting"] and "-a" not in args and self.states[0] not in ("", "stopped"):
            self.calls.append(["lost", *args])
            return "{}"
        if args[-1:] == ["shutdown"]:
            self.calls.append(args)
            return '{"errcode": 0}'
        return super().__call__(cmd)


def _install():
    return mumu.Install(mumu.Path("C:/MuMu/nx_main"))


def test_settings_are_written_only_once_it_has_closed():
    manager = SlowCloseManager(["start_finished", "stopping", "stopping", "stopped"], started=True,
                               settings=dict(SETTINGS_DONE, **{"resolution_dpi.custom": "10.000000"}))
    inst = mumu.instances(_install(), manager)[0]
    mumu.set_up(_install(), inst, {"resolution_dpi.custom": "240"}, run=manager, sleep=lambda s: None)
    assert not any(c[0] == "lost" for c in manager.calls)
    assert mumu.setup_needed(manager.settings) == {}


def test_a_setting_that_didnt_take_is_written_again_then_warned_about(caplog):
    class Stubborn(FakeManager):
        def __init__(self, ignore, **kw):
            super().__init__(**kw)
            self.ignore = ignore  # writes ignored, before they take

        def __call__(self, cmd):
            args = cmd[1:]
            if args[:1] == ["setting"] and "-a" not in args and self.ignore:
                self.ignore -= 1
                self.calls.append(["ignored", *args])
                return "{}"
            return super().__call__(cmd)

    wrong = dict(SETTINGS_DONE, **{"resolution_dpi.custom": "10.000000"})
    once = Stubborn(1, settings=wrong)
    mumu.set_up(_install(), mumu.instances(_install(), once)[0], {"resolution_dpi.custom": "240"},
                run=once, sleep=lambda s: None)
    assert mumu.setup_needed(once.settings) == {}

    never = Stubborn(9, settings=wrong)
    with caplog.at_level("WARNING"):
        mumu.set_up(_install(), mumu.instances(_install(), never)[0], {"resolution_dpi.custom": "240"},
                    run=never, sleep=lambda s: None)
    assert "kept resolution_dpi.custom=10.000000 instead of resolution_dpi.custom=240" in caplog.text
