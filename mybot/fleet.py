"""One Runner per BlueStacks instance, so several villages can be played at the same time."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from . import emulator
from .contracts import DeviceError, Profile, RunState
from .runner import Bus, Runner, RunnerError
from .store import Store

STOPPED = {RunState.IDLE.value, RunState.SAFE_STOPPED.value}


class Fleet:
    """`instance` is a BlueStacks name such as "Pie64_1"; "" is the address in the settings page."""

    runner_class = Runner
    GAP = 20.0  # seconds between two starts: two emulators booting at once slow each other down

    def __init__(self, store: Store, device_factory: Callable, vision_factory: Callable,
                 flows: dict[str, Callable] | None = None, machines: Any = emulator):
        self.store, self.device_factory, self.vision_factory = store, device_factory, vision_factory
        self.flows, self.machines = flows, machines
        self.bus = Bus()
        self.subscribe, self.unsubscribe = self.bus.subscribe, self.bus.unsubscribe
        self._lock = threading.RLock()
        self._runners: dict[str, Runner] = {}
        self._waiting = threading.Event()  # set: whoever is starting villages one after the other gives up
        self.job: dict[str, Any] = {"state": "", "text": "", "profile_id": ""}

    # ---------- runners ----------
    def _runner(self, instance: str) -> Runner:
        with self._lock:
            if instance not in self._runners:
                self._runners[instance] = self.runner_class(self.store, self.device_factory, self.vision_factory,
                                                            self.flows, instance=instance, bus=self.bus,
                                                            address=self.machines.serial_of)
            return self._runners[instance]

    def used(self) -> list[str]:
        """Instances that have a village, the main one first."""
        return sorted({p.instance for p in self.store.list_profiles()})

    def _check_free(self) -> None:
        if self.job["state"] == "running":
            raise RunnerError("Đang tạo BlueStacks mới, chờ xong đã")

    def start(self, profile_id: str | None = None, action: str = "", instance: str = "") -> dict[str, Any]:
        self._check_free()
        if profile_id:
            instance = self._profile(profile_id).instance
        elif instance not in self.used():
            instance = self.used()[0]
        return self._runner(instance).start(profile_id, action)

    def _profile(self, profile_id: str) -> Profile:
        try:
            return self.store.get_profile(profile_id)
        except KeyError:
            raise RunnerError("Không tìm thấy làng này") from None

    def start_all(self) -> int:
        """Starts every instance that is stopped and has a village, GAP seconds apart."""
        self._check_free()
        todo = [i for i in self.used() if self.status(i)["state"] in STOPPED]
        if not todo:
            raise RunnerError("Không có BlueStacks nào đang rảnh để chạy")
        self._waiting.set()
        waiting = self._waiting = threading.Event()
        self._runner(todo[0]).start()

        def rest():
            for instance in todo[1:]:
                if waiting.wait(self.GAP):
                    return
                try:
                    self._runner(instance).start()
                except RunnerError as exc:
                    if self.status(instance)["state"] in STOPPED:  # else started by hand meanwhile
                        self.bus.publish("log", self.store.append_log(f"Không chạy được BlueStacks {instance}: {exc}", "error", "", "", {}))
        threading.Thread(target=rest, name="start-all", daemon=True).start()
        return len(todo)

    def end_all(self) -> None:
        self._waiting.set()
        threads = [threading.Thread(target=r.end) for r in list(self._runners.values())]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)

    def pause(self, instance: str = "") -> dict[str, Any]:
        return self._runner(instance).pause()

    def resume(self, instance: str = "") -> dict[str, Any]:
        return self._runner(instance).resume()

    def end(self, instance: str = "") -> dict[str, Any]:
        return self._runner(instance).end()

    def status(self, instance: str = "") -> dict[str, Any]:
        return self._runner(instance).status()

    def statuses(self) -> list[dict[str, Any]]:
        return [self.status(i) for i in sorted({*self.used(), *self._runners})]

    # ---------- a BlueStacks of its own for one village ----------
    def create_instance(self, profile_id: str) -> None:
        with self._lock:
            self._check_free()
            profile = self._profile(profile_id)
            if not profile.player_tag or not profile.account_name:
                raise RunnerError("Làng này cần tag và tên trong Supercell ID trước, để bản sao mở đúng tài khoản")
            if any(s["state"] not in STOPPED for s in self.statuses()):
                raise RunnerError("Hãy kết thúc bot ở mọi BlueStacks trước, vì phải đóng BlueStacks để sao chép")
            if all(p.id == profile_id for p in self.store.list_profiles() if p.instance == profile.instance):
                raise RunnerError("Làng này đang có BlueStacks riêng rồi")
            self._waiting.set()
            self.job = {"state": "running", "text": "Đang chuẩn bị", "profile_id": profile_id}
        threading.Thread(target=self._create, args=(profile,), name="new-instance", daemon=True).start()

    def _progress(self, text: str, state: str = "running") -> None:
        if (text, state) != (self.job["text"], self.job["state"]):
            self.job = {**self.job, "text": text, "state": state}
            self.bus.publish("job", self.job)
            if state != "running" or text:
                entry = self.store.append_log(text, "error" if state == "failed" else "info", self.job["profile_id"], "", {})
                self.bus.publish("log", entry)

    def _create(self, profile: Profile) -> None:
        try:
            self._progress("Đang đóng BlueStacks")
            glob = self.store.get_global()
            serials = {glob.serial, *(f"127.0.0.1:{i['port']}" for i in self.machines.instances())}
            self.machines.close_all([self.device_factory(glob.model_copy(update={"serial": s})) for s in sorted(serials)])
            self._progress("Đang sao chép BlueStacks, thường mất 2 đến 5 phút")
            name = self.machines.clone(self._progress)
            self.machines.tune(name, **emulator.LIGHT)
            latest = self.store.get_profile(profile.id)
            self.store.save_profile(latest.model_copy(update={"instance": name}))
            self.bus.publish("profiles", {})
            # Only the copy is open now. It still has the account of the original: change it before both play.
            self._progress(f"Đang mở bản sao và chuyển sang {profile.label}")
            runner = self._runner(name)
            runner.start(profile.id, "switch")
            while runner.status()["state"] not in STOPPED:
                time.sleep(0.2)
            result = runner.status()
            if result["state"] != RunState.IDLE.value or "đúng làng" not in result["reason"] and "Đã chuyển" not in result["reason"]:
                self._progress(f"Đã tạo bản sao nhưng chưa chuyển được sang {profile.label}: {result['reason']}", "failed")
                return
            self._progress(f"{profile.label} đã có BlueStacks riêng", "done")
        except (DeviceError, OSError, RunnerError, KeyError) as exc:
            self._progress(f"Không tạo được BlueStacks mới: {exc}", "failed")
        except Exception as exc:
            self._progress(f"Không tạo được BlueStacks mới, lỗi ngoài dự kiến: {type(exc).__name__}: {exc}", "failed")
