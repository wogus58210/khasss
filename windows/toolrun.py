"""윈도우에서 SeqSero2·SerotypeFinder를 원본 그대로 실행한다 (SerotyperTools.exe).

두 도구가 shell=True로 부르는 리눅스 명령(mkdir -p, ln, kma ...)을
cmd.exe 대신 함께 넣은 sh.exe로 보낸다. 도구 코드는 바꾸지 않는다.
사용: SerotyperTools.exe <도구 스크립트> [인자...]
"""
import os
import runpy
import shutil
import subprocess
import sys
import types

_Popen = subprocess.Popen


class Popen(_Popen):
    def __init__(self, args, *a, shell=False, **kw):
        if shell and isinstance(args, str):
            args, shell = [os.environ["SEROTYPER_SH"], "-c", args.replace("\\", "/")], False
        super().__init__(args, *a, shell=shell, **kw)


def main():
    # 파이썬 3.12에서 없어진 distutils 가운데 두 도구가 쓰는 이름만 채운다.
    # LooseVersion은 이 프로그램이 쓰지 않는 allele 모드에서만 호출된다.
    spawn = types.ModuleType("distutils.spawn")
    spawn.find_executable = shutil.which
    version = types.ModuleType("distutils.version")
    version.LooseVersion = None
    pkg = types.ModuleType("distutils")
    pkg.spawn, pkg.version, pkg.__path__ = spawn, version, []
    sys.modules.update({"distutils": pkg, "distutils.spawn": spawn, "distutils.version": version})
    subprocess.Popen = Popen
    sys.argv = sys.argv[1:]
    sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[0])))
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
