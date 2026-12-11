# PyInstaller spec - run from the repo root:  pyinstaller packaging/ppi_attendance.spec --noconfirm
from PyInstaller.utils.hooks import collect_submodules, collect_data_files
import os

root = os.path.abspath(os.getcwd())
hidden = (collect_submodules("app") + collect_submodules("uvicorn") + collect_submodules("aiogram")
          + collect_submodules("apscheduler") + collect_submodules("sqlalchemy.dialects.sqlite")
          + collect_submodules("fpdf") + ["uharfbuzz", "pystray._win32", "multipart", "python_multipart", "tzdata"])
datas = [(os.path.join(root, "app", "web", "templates"), "app/web/templates"),
         (os.path.join(root, "app", "web", "static"), "app/web/static")]
datas += collect_data_files("tzdata") + collect_data_files("segno")

a = Analysis([os.path.join(root, "run_app.py")], pathex=[root], datas=datas, hiddenimports=hidden,
             excludes=["pytest", "tkinter"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PPI-Attendance", console=False,
          icon=os.path.join(root, "packaging", "icon.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="PPI-Attendance", upx=False)
