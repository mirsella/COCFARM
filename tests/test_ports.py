"""Another emulator holding LDPlayer's ADB port is closed automatically."""

from pathlib import Path

import pytest

from farmbot import bluestacks, ldplayer, ports
from farmbot.config import DeviceConfig
from farmbot.device import DeviceError

NETSTAT = """
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    0.0.0.0:5555           0.0.0.0:0              LISTENING       38652
  TCP    127.0.0.1:5037         0.0.0.0:0              LISTENING       42572
  TCP    127.0.0.1:55550        127.0.0.1:5555         ESTABLISHED     100
"""


def test_who_listens_on_a_port():
    assert ports.listening_pid(5555, NETSTAT) == 38652
    assert ports.listening_pid(5037, NETSTAT) == 42572
    assert ports.listening_pid(55550, NETSTAT) is None  # a connection, not a listener
    assert ports.listening_pid(5556, NETSTAT) is None


def _installs(tmp_path):
    return [ldplayer.Install(tmp_path / "LDPlayer14", 14), ldplayer.Install(tmp_path / "LDPlayer9", 9)]


def test_which_emulator_a_program_is(tmp_path):
    ld14, ld9 = _installs(tmp_path)
    installs = [ld14, ld9]
    assert ldplayer.emulator_of(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"), installs) == ("ldplayer", ld9)
    assert ldplayer.emulator_of(ld14.path / "vbox64" / "VBoxNetNAT.exe", installs) == ("ldplayer", ld14)
    assert ldplayer.emulator_of(Path(r"C:\Program Files\BlueStacks_nxt\HD-Player.exe"), installs)[0] == "bluestacks"
    assert ldplayer.emulator_of(Path(r"C:\Program Files\Netease\MuMuPlayer\nx_device\MuMuVMMHeadless.exe"),
                                installs)[0] == "mumu"
    assert ldplayer.emulator_of(Path(r"C:\Tools\server.exe"), installs)[0] == "other"


class Ports:
    """Port 5555 held by ``holder`` until something is closed."""

    def __init__(self, holder):
        self.holder = holder

    def __call__(self, port):
        return self.holder if port == 5555 else None


def _instance(running=False):
    return ldplayer.Instance(0, "LDPlayer", running, 860, 672, 240)


def test_the_other_ldplayer_is_closed(tmp_path, caplog):
    ld14, ld9 = _installs(tmp_path)
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    calls = []

    def run(cmd):
        calls.append(cmd)
        held.holder = None  # LDPlayer 9 lets go
        return ""

    with caplog.at_level("WARNING"):
        assert ldplayer.clear_port(ld14, _instance(), [ld14, ld9], run, lambda s: None, held)
    assert [c for c in calls if c[1] == "quit"] == [[str(ld9.console), "quit", "--index", "0"]]  # 9's console
    assert "Closing LDPlayer 9: it is using port 5555, which LDPlayer 14 needs" in caplog.text


def test_its_own_port_is_left_alone(tmp_path):
    ld14, ld9 = _installs(tmp_path)
    calls = []
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    assert not ldplayer.clear_port(ld9, _instance(True), [ld14, ld9], calls.append, lambda s: None, held)
    assert not ldplayer.clear_port(ld9, _instance(), [ld14, ld9], calls.append, lambda s: None, Ports(None))
    assert [c for c in calls if c[1] != "list2"] == []


def test_bluestacks_holding_the_port_is_closed(tmp_path, monkeypatch):
    ld14, ld9 = _installs(tmp_path)
    held = Ports(Path(r"C:\Program Files\BlueStacks_nxt\HD-Player.exe"))
    stopped = []
    monkeypatch.setattr(bluestacks, "stop_player", lambda sleep: stopped.append(1) or setattr(held, "holder", None))
    assert ldplayer.clear_port(ld9, _instance(), [ld14, ld9], lambda c: "", lambda s: None, held)
    assert stopped == [1]


def test_an_unknown_program_is_never_closed(tmp_path):
    ld14, ld9 = _installs(tmp_path)
    calls = []
    with pytest.raises(DeviceError, match="server.exe .* is using port 5555, which LDPlayer 9 needs"):
        ldplayer.clear_port(ld9, _instance(), [ld14, ld9], calls.append, lambda s: None,
                            Ports(Path(r"C:\Tools\server.exe")))
    assert calls == []


def test_an_emulator_that_wont_let_go(tmp_path):
    ld14, ld9 = _installs(tmp_path)
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    with pytest.raises(DeviceError, match="LDPlayer 9 did not close"):
        ldplayer.clear_port(ld14, _instance(), [ld14, ld9], lambda c: "", lambda s: None, held)


def test_open_restarts_an_instance_that_started_second(tmp_path):
    # LDPlayer 14 is open but LDPlayer 9 got the port first: 9 is closed, and
    # 14 started again so it gets the connection.
    ld14, ld9 = _installs(tmp_path)
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    state = {"running": True}
    calls = []

    def run(cmd):
        calls.append((Path(cmd[0]).parent.name, *cmd[1:]))
        if cmd[1] == "quit":
            if Path(cmd[0]).parent == ld9.path:
                held.holder = None
            else:
                state["running"] = False
        if cmd[1] == "launch":
            state["running"] = True
        return f"0,LDPlayer,1,2,{int(state['running'])},99,98,860,672,240\n" if cmd[1] == "list2" else ""

    class Answers:
        def __init__(self, serial, adb):
            pass

        def connect(self):
            pass

        def shell(self, *args):
            return "1" if args[-1] == "sys.boot_completed" else ""

        def foreground_package(self):
            return "com.android.launcher3"

    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", enable_adb=False)
    ldplayer.open_device(cfg, run=run, find=lambda: [ld14, ld9], make=Answers, sleep=lambda s: None, owner_of=held)
    quits_and_launches = [c for c in calls if c[1] in ("quit", "launch")]
    assert quits_and_launches == [("LDPlayer9", "quit", "--index", "0"), ("LDPlayer14", "quit", "--index", "0"),
                                  ("LDPlayer14", "launch", "--index", "0")]


def test_another_farms_emulator_is_never_closed(tmp_path, monkeypatch):
    from farmbot import instances
    from farmbot.config import DeviceConfig
    from farmbot.device import DeviceError

    ld14, ld9 = _installs(tmp_path)
    monkeypatch.setattr(instances, "active", {2: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9")})
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    calls = []
    with pytest.raises(DeviceError, match="farm 2's LDPlayer 9 is using port 5555"):
        ldplayer.clear_port(ld14, _instance(), [ld14, ld9], calls.append, lambda s: None, held)
    assert [c for c in calls if c[1] != "list2"] == []


def test_the_farm_named_is_the_one_on_the_clashing_instance(tmp_path, monkeypatch):
    # Farm 4 plays LDPlayer 9's second instance (port 5557), farm 2 its first
    # (5555): LDPlayer 14's first instance clashes with farm 2, not farm 4.
    from farmbot import instances

    ld14, ld9 = _installs(tmp_path)
    monkeypatch.setattr(instances, "active", {
        4: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=1),
        2: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0),
        3: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", ldplayer_index=0)})
    monkeypatch.setattr(instances, "current", lambda: 3)
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    with pytest.raises(DeviceError, match="farm 2's LDPlayer 9 is using port 5555, which LDPlayer 14 instance 1"):
        ldplayer.clear_port(ld14, _instance(), [ld14, ld9], _lists({"LDPlayer9"}), lambda s: None, held)


def _lists(running):
    """A runner whose list2 shows instance 0 running in the installs named."""
    def run(cmd):
        if cmd[1] == "list2":
            on = Path(cmd[0]).parent.name in running
            return f"0,LDPlayer,1,2,{int(on)},99,98,860,672,240" + chr(10)
        return ""
    return run


def test_ldplayer_14_holding_the_shared_box_is_its_own(tmp_path):
    # LDPlayer 14 runs its machines from ldplayer9box too: with 14's instance
    # running and 9's not, the port is 14's and nothing is closed.
    ld14, ld9 = _installs(tmp_path)
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    assert not ldplayer.clear_port(ld14, _instance(True), [ld14, ld9], _lists({"LDPlayer14"}), lambda s: None, held)


def test_ldplayer_14_running_is_closed_for_9(tmp_path, caplog):
    ld14, ld9 = _installs(tmp_path)
    held = Ports(Path(r"C:\Program Files\ldplayer9box\VBoxNetNAT.exe"))
    lists = _lists({"LDPlayer14"})
    quits = []

    def run(cmd):
        if cmd[1] == "quit":
            quits.append(Path(cmd[0]).parent.name)
            held.holder = None
        return lists(cmd)

    with caplog.at_level("WARNING"):
        assert ldplayer.clear_port(ld9, _instance(), [ld14, ld9], run, lambda s: None, held)
    assert quits == ["LDPlayer14"]


class TwoLDPlayers:
    """ldconsole for LDPlayer 9 and 14 side by side: their instances by number,
    and whether each runs. A new one (add, copy) takes the lowest free number."""

    def __init__(self, ld9=(0, 1), ld14=(0,), running=()):
        self.vms = {"LDPlayer9": {i: f"LDPlayer-{i}" for i in ld9}, "LDPlayer14": {i: f"LDPlayer-{i}" for i in ld14}}
        self.running = set(running)  # ("LDPlayer14", 0), ...
        self.calls = []

    def __call__(self, cmd):
        ld, verb = Path(cmd[0]).parent.name, cmd[1]
        self.calls.append((ld, *cmd[1:]))
        vms = self.vms[ld]
        if verb == "list2":
            return "".join(f"{i},{t},1,2,{int((ld, i) in self.running)},99,98,860,672,240\n"
                           for i, t in sorted(vms.items()))
        if verb in ("add", "copy"):
            vms[next(k for k in range(len(vms) + 1) if k not in vms)] = cmd[3]
        if verb == "remove":
            vms.pop(int(cmd[3]))  # (the others keep their numbers)
        if verb == "quit":
            self.running.discard((ld, int(cmd[3])))
        if verb == "launch":
            self.running.add((ld, int(cmd[3])))
        return ""


class Answers:
    def __init__(self, serial, adb):
        self.serial = serial

    def connect(self):
        pass

    def shell(self, *args):
        return "1" if args[-1] == "sys.boot_completed" else ""

    def foreground_package(self):
        return "com.android.launcher3"


def _farms(monkeypatch, me, active, connected=()):
    from farmbot import instances

    monkeypatch.setattr(instances, "active", active)
    monkeypatch.setattr(instances, "connected", set(connected))
    monkeypatch.setattr(instances, "current", lambda: me)


def test_the_later_farm_moves_to_an_instance_with_a_port_of_its_own(tmp_path, monkeypatch):
    # Farm 2: LDPlayer 9's instance 1 (port 5555); farm 4: its instance 2 (5557).
    # Farm 3 on LDPlayer 14's instance 1 would share 5555: it's copied to
    # instance 3 (5559), past an empty spare holding number 2 (LDPlayer 9's 5557).
    ld14, ld9 = _installs(tmp_path)
    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", ldplayer_index=0, enable_adb=False)
    _farms(monkeypatch, 3, {2: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0),
                            4: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=1), 3: cfg})
    ld = TwoLDPlayers(running={("LDPlayer14", 0), ("LDPlayer9", 0), ("LDPlayer9", 1)})
    device = ldplayer.open_device(cfg, run=ld, find=lambda: [ld14, ld9], make=Answers, sleep=lambda s: None,
                                  owner_of=lambda port: None)
    assert cfg.ldplayer_index == 2 and device.serial == "127.0.0.1:5559"
    assert ("LDPlayer14", "add", "--name", "COCFARM spare 2") in ld.calls
    assert ld.vms["LDPlayer14"] == {0: "LDPlayer-0", 2: "LDPlayer-1"}  # the spare goes once the copy is made
    assert ("LDPlayer14", "quit", "--index", "0") in ld.calls  # closed to be copied
    assert ("LDPlayer14", "copy", "--name", "LDPlayer-1", "--from", "0") in ld.calls
    assert not [c for c in ld.calls if c[0] == "LDPlayer9" and c[1] != "list2"]
    assert 0 in ld.vms["LDPlayer14"]  # the old instance is kept


def test_the_earlier_farm_waits_for_the_later_to_move(tmp_path, monkeypatch):
    ld14, ld9 = _installs(tmp_path)
    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0, enable_adb=False)
    theirs = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", ldplayer_index=0)
    _farms(monkeypatch, 2, {2: cfg, 3: theirs})
    ld = TwoLDPlayers(running={("LDPlayer9", 0)})
    waits = []

    def sleep(s):
        waits.append(s)
        if len(waits) == 3:
            theirs.ldplayer_index = 2  # farm 3 has moved

    device = ldplayer.open_device(cfg, run=ld, find=lambda: [ld14, ld9], make=Answers, sleep=sleep,
                                  owner_of=lambda port: None)
    assert cfg.ldplayer_index == 0 and device.serial == "127.0.0.1:5555"
    assert len(waits) >= 3 and not [c for c in ld.calls if c[1] in ("copy", "add")]
    # It started while farm 3 held the port: started again to get its connection.
    assert [c[1] for c in ld.calls if c[1] in ("quit", "launch")] == ["quit", "launch"]


def test_a_farm_already_playing_is_never_moved(tmp_path, monkeypatch):
    # Farm 3 is connected on the shared port: farm 2, starting now, moves.
    ld14, ld9 = _installs(tmp_path)
    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0, enable_adb=False)
    _farms(monkeypatch, 2, {2: cfg, 3: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", ldplayer_index=0)},
           connected={3})
    ld = TwoLDPlayers(ld9=(0,), running={("LDPlayer14", 0)})
    device = ldplayer.open_device(cfg, run=ld, find=lambda: [ld14, ld9], make=Answers, sleep=lambda s: None,
                                  owner_of=lambda port: None)
    assert cfg.ldplayer_index == 1 and device.serial == "127.0.0.1:5557"
    assert ("LDPlayer14", 0) in ld.running  # farm 3's left alone


def test_stop_while_waiting_for_the_other_farm(tmp_path, monkeypatch):
    from farmbot import instances
    from farmbot.game import Stopped

    ld14, ld9 = _installs(tmp_path)
    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0, enable_adb=False)
    _farms(monkeypatch, 2, {2: cfg, 3: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", ldplayer_index=0)})
    said = []
    monkeypatch.setattr(instances, "hooks", {2: {"stopped": lambda: True, "status": said.append}})
    with pytest.raises(Stopped):
        ldplayer.open_device(cfg, run=TwoLDPlayers(), find=lambda: [ld14, ld9], make=Answers, sleep=lambda s: None,
                             owner_of=lambda port: None)
    assert said == ["Waiting for farm 3 to move to an emulator instance of its own…"]


def test_the_window_hears_of_the_move_before_it_connects(tmp_path, monkeypatch):
    from farmbot import instances

    ld14, ld9 = _installs(tmp_path)
    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 14", ldplayer_index=0, enable_adb=False)
    _farms(monkeypatch, 3, {2: DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0), 3: cfg})
    heard = []
    monkeypatch.setattr(instances, "hooks", {3: {"moved": lambda was, now: heard.append((was, now))}})

    class Never(Answers):
        def connect(self):
            assert heard == [(0, 1)]  # told first

    ldplayer.open_device(cfg, run=TwoLDPlayers(ld9=(0,)), find=lambda: [ld14, ld9], make=Never,
                         sleep=lambda s: None, owner_of=lambda port: None)
    assert heard == [(0, 1)] and cfg.ldplayer_index == 1


def test_a_farm_whose_port_another_farms_mumu_holds_moves(tmp_path, monkeypatch):
    # MuMu's first instance listens on 5555 too: farm 2, on LDPlayer 9's
    # instance 1 (5555), is copied to one whose port is free, not stopped.
    ld14, ld9 = _installs(tmp_path)
    mumu = Path(r"C:\Program Files\Netease\MuMuPlayer\nx_device\MuMuVMMHeadless.exe")
    cfg = DeviceConfig(mode="ldplayer", ldplayer="LDPlayer 9", ldplayer_index=0, enable_adb=False)
    _farms(monkeypatch, 2, {1: DeviceConfig(mode="mumu"), 2: cfg})
    ld = TwoLDPlayers(ld9=(0,), ld14=(0, 1))  # LDPlayer 14's 2 is taken (5557)
    device = ldplayer.open_device(cfg, run=ld, find=lambda: [ld14, ld9], make=Answers, sleep=lambda s: None,
                                  owner_of=lambda port: mumu if port == 5555 else None)
    assert cfg.ldplayer_index == 2 and device.serial == "127.0.0.1:5559"
    assert ld.vms["LDPlayer9"] == {0: "LDPlayer-0", 2: "LDPlayer-1"}  # (its spare gone again)
    assert not [c for c in ld.calls if c[0] == "LDPlayer14" and c[1] != "list2"]
