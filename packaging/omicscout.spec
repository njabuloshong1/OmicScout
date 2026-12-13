# PyInstaller recipe for the OmicScout desktop app.
# Build (from the repository root):  pyinstaller packaging/omicscout.spec --noconfirm
# Result: dist/OmicScout/ (Windows: OmicScout.exe inside; macOS: dist/OmicScout.app)
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
hidden = collect_submodules("omicscout") + collect_submodules("anndata")
try:
    hidden += collect_submodules("webview")
except Exception:
    pass
datas = collect_data_files("omicscout") + collect_data_files("anndata") + collect_data_files("docx")
hidden += ["pypdf", "docx"]

a = Analysis([str(ROOT / "packaging" / "launch.py")], pathex=[str(ROOT / "src")], datas=datas,
             hiddenimports=hidden, excludes=["tkinter", "IPython", "jupyter", "notebook", "pytest"])
pyz = PYZ(a.pure)
icon = str(ROOT / "packaging" / ("icon.icns" if sys.platform == "darwin" else "icon.ico"))
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OmicScout", console=False, icon=icon)
coll = COLLECT(exe, a.binaries, a.datas, name="OmicScout")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="OmicScout.app", icon=icon, bundle_identifier="org.omicscout.app",
                 info_plist={"NSHighResolutionCapable": True})
