from pathlib import Path
import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile
from importlib.metadata import distribution

root=Path(__file__).resolve().parents[1]
os.chdir(root)
out=root/"release"/"v1.2.1-beta"
out.mkdir(exist_ok=True,parents=True)
dist=root/"dist"/"LocalGuard"
for args in (["-m","pip","check"],["-m","unittest"],["monitor.py","--self-test"]):
    subprocess.run([sys.executable,*args],check=True)

src=out/"LocalGuard-Source.zip"
binary=out/"LocalGuard-Windows-x64.zip"
files="""LICENSE README.md .gitignore LocalGuard.cmd setup.cmd Test.cmd requirements.txt assets/LocalGuard.ico
monitor.py tests/__init__.py tests/test_monitor.py
localguard/__init__.py localguard/dashboard.py localguard/device_info.py localguard/disk_control.py localguard/display_ports.py localguard/monitor.py localguard/notifications.py localguard/ports.py localguard/profiles.py localguard/runtime_service.py localguard/settings_ui.py localguard/storage.py localguard/storage_log.py localguard/usb_devices.py
tools/build.cmd tools/release.py docs/使用说明.txt""".split()
with zipfile.ZipFile(src,"w",zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(name,"LocalGuard/"+name)

with zipfile.ZipFile(binary,"w",zipfile.ZIP_DEFLATED) as z:
    for path in dist.rglob("*"):
        if path.is_file():
            rel=path.relative_to(dist)
            if (rel.parts[0]!="_internal" and rel.name!="LocalGuard.exe") or ".db" in path.name.lower():
                raise ValueError(rel)
            z.write(path,"LocalGuard/"+rel.as_posix())
    z.write("docs/使用说明.txt","LocalGuard/使用说明.txt")
    z.write("LICENSE","LocalGuard/LICENSE")
    z.write("Test.cmd","LocalGuard/Test.cmd")
    for dep in Path("requirements.txt").read_text().splitlines():
        pkg=distribution(dep.split("==")[0])
        for file in pkg.files or []:
            if ".dist-info/" in str(file) and "license" in str(file).lower():
                z.write(pkg.locate_file(file),"LocalGuard/licenses/"+str(file))
    z.write(Path(sys.base_prefix)/"LICENSE.txt","LocalGuard/licenses/Python.txt")

with tempfile.TemporaryDirectory(dir=root/"build",prefix="解压测试 ") as tmp:
    with zipfile.ZipFile(binary) as z:
        z.extractall(tmp)
    folder=Path(tmp)/"LocalGuard"
    subprocess.run([str(folder/"LocalGuard.exe"),"--self-test"],cwd=folder,
                   env=dict(os.environ,PATH=os.environ["SystemRoot"]+r"\System32"),check=True,timeout=35)
with (out/"SHA256.txt").open("w",encoding="ascii") as f:
    for path in (binary,src):
        with zipfile.ZipFile(path) as z:
            assert not z.testzip()
            assert not any("events.db" in n or ".venv/" in n for n in z.namelist())
        print(path.name,path.stat().st_size)
        print(hashlib.sha256(path.read_bytes()).hexdigest(),path.name,file=f)
