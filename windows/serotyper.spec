# 한 폴더에 Serotyper.exe(화면)와 SerotyperTools.exe(분석 도구 실행)를 만든다.
import os

ROOT = os.path.dirname(SPECPATH)
OPTIONS = [("X utf8", None, "OPTION")]
gui = Analysis([os.path.join(SPECPATH, "main.py")], pathex=[ROOT],
               excludes=["tkinter", "flask", "Bio", "numpy", "pandas", "PIL"])
tools = Analysis([os.path.join(SPECPATH, "toolrun.py")],
                 hiddenimports=["Bio.SeqIO", "Bio.Blast.NCBIXML", "cgecore.blaster", "cgecore.cgefinder",
                                "tabulate", "argparse", "gzip", "itertools", "json", "pickle", "pprint", "random",
                                "io", "re", "time"],
                 excludes=["tkinter", "PySide6", "distutils", "setuptools", "numpy", "pandas", "PIL"])
gui_exe = EXE(PYZ(gui.pure), gui.scripts, OPTIONS, exclude_binaries=True, name="Serotyper", console=False, upx=False)
tools_exe = EXE(PYZ(tools.pure), tools.scripts, OPTIONS, exclude_binaries=True, name="SerotyperTools", console=True, upx=False)
COLLECT(gui_exe, gui.binaries, gui.datas, tools_exe, tools.binaries, tools.datas, name="Serotyper", upx=False)
