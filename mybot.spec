# Built by build.ps1. Python and the libraries go into the exe's "runtime" folder; the bot's own source stays outside.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hidden = [*collect_submodules("uvicorn"), "websockets", "pystray._win32", "webview.platforms.winforms", "webview.platforms.edgechromium"]
a = Analysis(["launcher.py"], pathex=["."], datas=collect_data_files("rapidocr_onnxruntime"),
             hiddenimports=[*hidden, "mybot.__main__"],
             excludes=["tkinter", "pytest", "matplotlib", "IPython", "PyQt5", "PyQt6", "PySide6"])
a.pure = [entry for entry in a.pure if entry[0].split(".")[0] != "mybot"]
a.binaries = [entry for entry in a.binaries if "opencv_videoio_ffmpeg" not in entry[0]]  # video files: not used
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="MyBot", console=False, icon="mybot/mybot.ico",
          contents_directory="runtime", upx=False)
COLLECT(exe, a.binaries, a.datas, name="MyBot", upx=False)
