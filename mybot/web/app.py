"""Local web UI. The page controls a real game account, so only this machine's own page may call it."""
from __future__ import annotations

import asyncio
import queue
import re
import threading
from datetime import date
from pathlib import Path
from typing import Any, Callable, Literal

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from mybot import emulator
from mybot.contracts import H, W, DeviceError, GlobalSettings, Profile, RunState
from mybot.flows import challenges, clan_capital

STATIC = Path(__file__).parent / "static"
LOCAL_HOST = re.compile(r"(localhost|127\.0\.0\.1)(:\d{1,5})?")
PROFILE_ID = re.compile(r"[a-z0-9_-]{1,32}")
INSTANCE = re.compile(r"[A-Za-z0-9_]{1,40}")
IMAGE_NAME = re.compile(r"[\w][\w.\- ]*\.(png|jpg|jpeg)", re.IGNORECASE)
STOPPED = {RunState.IDLE.value, RunState.SAFE_STOPPED.value}
SECURITY_HEADERS = [
    (b"content-security-policy", b"default-src 'self'; img-src 'self' blob: data:; frame-ancestors 'none'; "
                                 b"base-uri 'none'; form-action 'none'"),
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
]


class LocalOnly:
    """Blocks DNS rebinding (Host), other websites (Origin, Sec-Fetch-Site) and framing, for HTTP and WebSocket."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    def allowed(scope) -> bool:
        hosts = [v.decode("latin-1").lower() for k, v in scope["headers"] if k == b"host"]
        origins = [v.decode("latin-1").lower() for k, v in scope["headers"] if k == b"origin"]
        site = dict(scope["headers"]).get(b"sec-fetch-site", b"")
        if len(hosts) != 1 or not LOCAL_HOST.fullmatch(hosts[0]):
            return False
        if any(origin != f"http://{hosts[0]}" for origin in origins):
            return False
        # <img src="http://127.0.0.1/..."> on another site sends no Origin, but does send this.
        return site not in (b"cross-site", b"same-site") or not scope["path"].startswith("/api")

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if not self.allowed(scope):
            if scope["type"] == "websocket":
                await receive()
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse({"error": "Chỉ chấp nhận truy cập từ chính máy này."}, 403)(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *SECURITY_HEADERS]}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def error_text(err: dict[str, Any]) -> str:
    kind, ctx = err["type"], err.get("ctx") or {}

    def num(key: str) -> str:
        return f"{ctx[key]:,}".replace(",", ".")

    if kind == "greater_than_equal":
        return f"Phải từ {num('ge')} trở lên."
    if kind == "less_than_equal":
        return f"Không được quá {num('le')}."
    if kind in ("int_parsing", "int_type", "int_from_float"):
        return "Hãy nhập một số nguyên."
    if kind == "string_too_short":
        return "Không được để trống."
    if kind == "string_too_long":
        return f"Tối đa {ctx['max_length']} ký tự."
    if kind == "literal_error":
        return "Lựa chọn không hợp lệ."
    if kind == "missing":
        return "Thiếu giá trị này."
    if kind == "extra_forbidden":
        return "Trường không được hỗ trợ."
    if kind == "string_pattern_mismatch":
        field = err["loc"][-1]
        if field == "player_tag":
            return "Tag gồm dấu # và 3-12 chữ in hoa hoặc số, ví dụ #2ABC9Y8."
        if field == "id":
            return "Mã làng chỉ gồm chữ thường, số, dấu - hoặc _, tối đa 32 ký tự."
    return "Giá trị không hợp lệ."


def field_error(field: str, message: str, status: int = 422) -> JSONResponse:
    return JSONResponse({"error": message, "errors": [{"field": field, "message": message}]}, status)


class StartBody(BaseModel):
    profile_id: str | None = None
    instance: str = ""


class InstanceBody(BaseModel):
    instance: str = ""


class NewInstanceBody(BaseModel):
    profile_id: str


class ActionBody(BaseModel):
    action: str
    profile_id: str


class ImportBody(BaseModel):
    folder: str


class Screens:
    """The page's own look at the device. One capture at a time; reconnects when the ADB settings change."""

    def __init__(self, store, device_factory: Callable, vision_factory: Callable, instance: str = ""):
        self.instance = instance
        self.store, self.device_factory, self.vision_factory = store, device_factory, vision_factory
        self.lock = threading.Lock()
        self.device = self.vision = self.key = None

    def _connect(self, fresh: bool):
        glob = self.store.get_global()
        if self.instance:
            serial = emulator.serial_of(self.instance)
            if not serial:
                raise DeviceError("Không còn BlueStacks này.")
            glob = glob.model_copy(update={"serial": serial})
        key = (glob.adb_path, glob.adb_server_port, glob.serial, glob.game_package)
        if fresh or self.device is None or key != self.key:
            self.device = None
            device = self.device_factory(glob)
            device.connect()
            self.device, self.key = device, key
        return self.device

    def look(self, fresh: bool = False) -> tuple[np.ndarray, Any, Any]:
        with self.lock:
            try:
                device = self._connect(fresh)
                img = device.screenshot()
            except Exception:
                self.device = None
                raise
            if self.vision is None:
                self.vision = self.vision_factory()
            self.vision.slack = getattr(device, "slack", 0.0)
            return img, self.vision.identify(img), device


def create_app(store, runner, device_factory: Callable, vision_factory: Callable) -> FastAPI:
    app = FastAPI(title="MyBot", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalOnly)
    all_screens: dict[str, Screens] = {}

    def screens_of(instance: str) -> Screens:
        if instance and not INSTANCE.fullmatch(instance):
            raise HTTPException(404, "Không có BlueStacks này.")
        return all_screens.setdefault(instance, Screens(store, device_factory, vision_factory, instance))
    profiles_lock = threading.Lock()
    debug_dir = Path(store.root) / "debug"

    # ---------- errors ----------
    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": error_text(e)} for e in exc.errors()]
        return JSONResponse({"error": "Có giá trị chưa hợp lệ.", "errors": errors}, 422)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return JSONResponse({"error": str(exc.detail)}, exc.status_code)

    @app.exception_handler(DeviceError)
    async def device_error(_: Request, exc: DeviceError):
        return JSONResponse({"error": str(exc) or "Mất kết nối với giả lập."}, 503)

    # ---------- run control ----------
    def status(instance: str = "") -> dict[str, Any]:
        return jsonable_encoder(runner.status(instance))

    def command(action: Callable, *args, instance: str = "", **kwargs) -> dict[str, Any]:
        try:
            action(*args, **kwargs)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return status(instance)

    @app.get("/api/status")
    def get_status(instance: str = ""):
        return status(instance)

    @app.post("/api/start")
    def start(body: StartBody | None = None):
        if body and body.profile_id:
            return command(runner.start, body.profile_id, instance=find_profile(body.profile_id).instance)
        instance = body.instance if body else ""
        return command(lambda: runner.start(instance=instance), instance=instance)

    @app.post("/api/show")
    def show_window():
        """MyBot.exe opened a second time: bring the window that is already there to the front."""
        show = getattr(app.state, "show", None)
        return {"shown": bool(show and show())}

    # ---------- new versions ----------
    def updater():
        found = getattr(app.state, "updater", None)
        if not found:
            raise HTTPException(503, "Bản này không tự cập nhật được.")
        return found

    @app.get("/api/update")
    def update_status():
        return updater().status()

    @app.post("/api/update/check")
    def update_check():
        updater().check()
        return updater().status()

    @app.post("/api/update", status_code=202)
    def update_install():
        command(updater().install)
        return updater().status()

    @app.post("/api/start-all")
    def start_all():
        command(runner.start_all)
        return {"ok": True}

    @app.post("/api/end-all")
    def end_all():
        command(runner.end_all)
        return {"ok": True}

    @app.post("/api/action")
    def one_off(body: ActionBody):
        return command(runner.start, body.profile_id, body.action, instance=find_profile(body.profile_id).instance)

    @app.post("/api/pause")
    def pause(body: InstanceBody | None = None):
        instance = body.instance if body else ""
        return command(runner.pause, instance, instance=instance)

    @app.post("/api/resume")
    def resume(body: InstanceBody | None = None):
        instance = body.instance if body else ""
        return command(runner.resume, instance, instance=instance)

    @app.post("/api/end")
    def end(body: InstanceBody | None = None):
        instance = body.instance if body else ""
        return command(runner.end, instance, instance=instance)

    @app.get("/api/instances")
    def list_instances():
        found, main = emulator.instances(), store.get_global().serial
        return {"instances": [{**i, "main": f"127.0.0.1:{i['port']}" == main} for i in found], "job": runner.job}

    @app.post("/api/instances", status_code=202)
    def new_instance(body: NewInstanceBody):
        find_profile(body.profile_id)
        command(runner.create_instance, body.profile_id)
        return {"job": runner.job}

    # ---------- settings ----------
    def find_profile(profile_id: str) -> Profile:
        profile = None
        if PROFILE_ID.fullmatch(profile_id):
            profile = next((p for p in store.list_profiles() if p.id == profile_id), None)
        if profile is None:
            raise HTTPException(404, "Không tìm thấy làng này.")
        return profile

    @app.get("/api/schema")
    def schema():
        return {"global": GlobalSettings.model_json_schema(), "profile": Profile.model_json_schema(),
                "clan_games_kinds": challenges.KINDS,
                "verified": {"capital": getattr(clan_capital, "VERIFIED", True)}}

    @app.get("/api/settings")
    def get_settings():
        return store.get_global()

    @app.put("/api/settings")
    def put_settings(body: GlobalSettings):
        with profiles_lock:
            if body.active_profile not in {p.id for p in store.list_profiles()}:
                return field_error("active_profile", "Làng này không còn tồn tại.")
            store.save_global(body)
            return store.get_global()

    @app.get("/api/profiles")
    def get_profiles():
        return store.list_profiles()

    @app.post("/api/profiles", status_code=201)
    def add_profile(body: Profile):
        with profiles_lock:
            if any(p.id == body.id for p in store.list_profiles()):
                return field_error("id", "Mã làng này đã có.", 409)
            store.save_profile(body)
            return body

    @app.put("/api/profiles/{profile_id}")
    def put_profile(profile_id: str, body: Profile):
        with profiles_lock:
            find_profile(profile_id)
            if body.id != profile_id:
                return field_error("id", "Không đổi được mã của làng đã tạo.")
            store.save_profile(body)
            return body

    @app.delete("/api/profiles/{profile_id}")
    def remove_profile(profile_id: str):
        with profiles_lock:
            if status(find_profile(profile_id).instance)["state"] not in STOPPED:
                raise HTTPException(409, "Hãy kết thúc bot trước khi xoá làng.")
            try:
                store.delete_profile(profile_id)  # also moves active_profile
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"ok": True}

    @app.post("/api/import")
    def import_legacy(body: ImportBody):
        folder = Path(body.folder.strip().strip('"'))
        if not folder.is_absolute() or not folder.is_dir():
            return field_error("folder", "Không tìm thấy thư mục này.")
        if (folder / "profiles").is_dir():  # the old app's own folder was given
            folder = folder / "profiles"
        try:
            with profiles_lock:
                result = store.import_legacy(folder)
        except (OSError, ValueError, KeyError) as exc:
            return field_error("folder", f"Không đọc được cài đặt cũ: {exc}")
        return {"result": jsonable_encoder(result)}

    @app.get("/api/villages")
    def villages():
        return {p.id: store.get_village(p.id) for p in store.list_profiles()}

    @app.post("/api/villages/{profile_id}/read")
    def read_village(profile_id: str):
        """Only looks at the picture; never touches the game."""
        instance = find_profile(profile_id).instance
        screens = screens_of(instance)
        if status(instance)["state"] not in STOPPED:
            raise HTTPException(409, "Bot đang chạy và sẽ tự cập nhật thông tin mỗi vòng.")
        img, screen, _ = screens.look()
        if screen.name != "home":
            raise HTTPException(409, "Game chưa ở màn hình làng. Hãy về làng, đóng hết popup rồi thử lại.")
        return store.save_village(profile_id, screens.vision.village_info(img))

    # ---------- records ----------
    @app.get("/api/stats")
    def stats():
        return {p.id: jsonable_encoder(store.get_stats(p.id)) for p in store.list_profiles()}

    @app.get("/api/dashboard")
    def dashboard(first: date | None = Query(None, alias="from"), last: date | None = Query(None, alias="to"),
                  profile: str = "", place: Literal["home", "builder"] = "home"):
        if first and (first.year < 2000 or first > (last or date.today())):
            raise HTTPException(400, "Ngày bắt đầu phải trước ngày kết thúc.")
        return store.dashboard(first, last, profile, builder=place == "builder")

    @app.get("/api/sessions")
    def sessions():
        return store.sessions()

    @app.get("/api/logs")
    def logs(limit: int = 300):
        return store.recent_logs(max(1, min(limit, 2000)))

    @app.get("/api/debug")
    def debug_images():
        if not debug_dir.is_dir():
            return []
        files = [(f.stat(), f.name) for f in debug_dir.iterdir() if f.is_file() and IMAGE_NAME.fullmatch(f.name)]
        files.sort(key=lambda item: item[0].st_mtime, reverse=True)
        return [{"name": name, "time": st.st_mtime, "size": st.st_size} for st, name in files[:200]]

    @app.get("/api/debug/{name}")
    def debug_image(name: str):
        path = debug_dir / name
        if not IMAGE_NAME.fullmatch(name) or path.resolve().parent != debug_dir.resolve() or not path.is_file():
            raise HTTPException(404, "Không tìm thấy ảnh.")
        return FileResponse(path)

    # ---------- device ----------
    @app.get("/api/screenshot")
    def screenshot(instance: str = ""):
        img, screen, _ = screens_of(instance).look()
        ok, jpg = cv2.imencode(".jpg", cv2.resize(img, (1280, 720), interpolation=cv2.INTER_AREA),
                               [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            raise DeviceError("Không mã hoá được ảnh màn hình.")
        return Response(jpg.tobytes(), media_type="image/jpeg",
                        headers={"X-Screen": screen.name, "X-Confidence": f"{screen.confidence:.2f}"})

    @app.post("/api/connection")
    def connection(body: InstanceBody | None = None):
        img, screen, device = screens_of(body.instance if body else "").look(fresh=True)
        h, w = img.shape[:2]
        return {"ok": (w, h) == (W, H), "width": w, "height": h, "screen": screen.name,
                "game_in_foreground": device.game_in_foreground()}

    # ---------- live events ----------
    @app.websocket("/api/events")
    async def events(ws: WebSocket):
        await ws.accept()
        inbox = await asyncio.to_thread(runner.subscribe)

        async def forward():
            for one in await asyncio.to_thread(runner.statuses):
                await ws.send_json({"type": "status", **jsonable_encoder(one)})
            while True:
                try:
                    await ws.send_json(jsonable_encoder(inbox.get_nowait()))
                except queue.Empty:
                    await asyncio.sleep(0.1)

        sender = asyncio.create_task(forward())
        try:
            while True:  # nothing is accepted from the page; this only notices the disconnect
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            runner.unsubscribe(inbox)  # no await before this: a cancelled connection would skip it
            await asyncio.gather(sender, return_exceptions=True)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
