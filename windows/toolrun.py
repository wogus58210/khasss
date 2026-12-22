"""윈도우에서 SeqSero2·SerotypeFinder를 원본 그대로 실행한다.

두 도구가 shell=True로 부르는 리눅스 명령(mkdir -p, ln, kma ...)을
cmd.exe 대신 함께 넣은 sh.exe로 보낸다. 도구 코드는 바꾸지 않는다.
사용: python toolrun.py <도구 스크립트> [인자...]
"""
import os
import runpy
import subprocess
import sys

SH = os.environ["SEROTYPER_SH"]
_Popen = subprocess.Popen


class Popen(_Popen):
    def __init__(self, args, *a, shell=False, **kw):
        if shell and isinstance(args, str):
            args, shell = [SH, "-c", args.replace("\\", "/")], False
        super().__init__(args, *a, shell=shell, **kw)


subprocess.Popen = Popen
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[0])))
runpy.run_path(sys.argv[0], run_name="__main__")
