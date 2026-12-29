"""Run a narrowly scoped USB disk operation with interactive Windows elevation."""
import ctypes as c
from ctypes import wintypes as w
import re
import subprocess
from pathlib import Path
from PySide6.QtCore import QThread, Signal

USB_ID = re.compile(r"USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4}\\[A-Z0-9_.&+-]{1,160}", re.I)
RESULT = {0:"已禁用", 1:"操作失败", 2:"未找到唯一的直连 USB 存储磁盘",
          3:"系统盘、启动盘或无法确认磁盘安全性", 4:"磁盘正在使用或无法锁定，请关闭相关程序后重试",
          5:"Windows 未确认状态，请检查设备管理器", 6:"设备已断开或身份发生变化",
          7:"未完成管理员授权", 8:"设备检查失败", 9:"需要重启后核实", 10:"已恢复"}


def eligible(key, info):
    return bool(USB_ID.fullmatch(key) and info and "类型=存储设备" in info[1].split(" · "))


# Only an allowlisted instance ID and a boolean enter this fixed script.
SCRIPT = r"""
$ErrorActionPreference='Stop'
try {
    $env:PSModulePath="$PSHOME\Modules"
    function TargetDisk {
        $found = @(Get-PnpDevice -PresentOnly -Class DiskDrive | Where-Object {
            $_.InstanceId.StartsWith('USBSTOR\DISK&',[StringComparison]::OrdinalIgnoreCase) -and
            (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_Parent).Data -eq $target
        })
        if ($found.Count -ne 1) {exit 2}
        return $found[0]
    }
    $node = TargetDisk
    $id = $node.InstanceId
    if ($id -notmatch '^USBSTOR\\DISK&[a-zA-Z0-9_&. +\-]+\\[a-zA-Z0-9_&. +\-]+$') {exit 2}
    $code = (Get-PnpDeviceProperty -InstanceId $id -KeyName DEVPKEY_Device_ProblemCode).Data
    if ($null -eq $code) {exit 8}
    if ($restore) {
        if ($code -eq 0) {exit 10}
        if ($code -ne 22) {exit 5}
        $verb = '/enable-device'
    } else {
        if ($code -eq 22) {exit 0}
        if ($code -ne 0) {exit 5}
        $disk = @(Get-CimInstance Win32_DiskDrive | Where-Object PNPDeviceID -eq $id)
        if ($disk.Count -ne 1) {exit 3}
        $drive = Get-Disk -Number $disk[0].Index
        if ($drive.BusType -ne 'USB' -or $drive.IsSystem -ne $false -or $drive.IsBoot -ne $false -or $drive.IsOffline -ne $false) {exit 3}
        $parts = @(Get-Partition -DiskNumber $drive.Number)
        if (!$parts.Count) {exit 3}
        foreach ($part in $parts) {
            if ($part.IsSystem -ne $false -or $part.IsBoot -ne $false -or !$part.DriveLetter) {exit 3}
        }
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public class VolumeCheck {
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode)]
 public static extern SafeFileHandle CreateFile(string p,uint a,uint s,IntPtr sa,uint d,uint f,IntPtr t);
 [DllImport("kernel32.dll")]
 public static extern bool DeviceIoControl(SafeFileHandle h,uint op,IntPtr x,uint n,IntPtr y,uint m,out uint r,IntPtr o);
 public static SafeFileHandle Lock(string letter){
    var h=CreateFile(@"\\.\"+letter+":",0xC0000000,3,IntPtr.Zero,3,0,IntPtr.Zero);
    uint r;
    if(!h.IsInvalid && DeviceIoControl(h,0x90018,IntPtr.Zero,0,IntPtr.Zero,0,out r,IntPtr.Zero)) return h;
    h.Dispose(); return null;
 }
}
'@
        $locks=@()
        try {
            foreach ($part in $parts) {
                if ($part.DriveLetter -notmatch '^[A-Z]$') {exit 3}
                $lock=[VolumeCheck]::Lock([string]$part.DriveLetter)
                if (!$lock) {exit 4}
                $locks+=$lock
            }
            if ((TargetDisk).InstanceId -ne $id) {exit 6}
        } finally {
            foreach ($handle in $locks) {$handle.Dispose()}
        }
        $verb='/disable-device'
    }
    & "$PSHOME\..\..\pnputil.exe" $verb $id | Out-Null
    if ($LASTEXITCODE -eq 3010) {exit 9}
    if ($LASTEXITCODE -ne 0) {exit 5}
    for ($i=0;$i -lt 10;$i++) {
        Start-Sleep -Milliseconds 250
        if ((TargetDisk).InstanceId -ne $id) {exit 6}
        $state=(Get-PnpDeviceProperty -InstanceId $id -KeyName DEVPKEY_Device_ProblemCode).Data
        if ($restore -and $state -eq 0) {exit 10}
        if (!$restore -and $state -eq 22) {exit 0}
    }
    exit 5
} catch {exit 8}
"""


class Launch(c.Structure):
    _fields_ = [("size",w.DWORD),("mask",w.ULONG),("hwnd",w.HWND),("verb",w.LPCWSTR),
                ("file",w.LPCWSTR),("args",w.LPCWSTR),("directory",w.LPCWSTR),("show",c.c_int),
                ("instance",w.HINSTANCE),("items",c.c_void_p),("cls",w.LPCWSTR),("key",w.HKEY),
                ("hotkey",w.DWORD),("icon",w.HANDLE),("process",w.HANDLE)]


def command(key, restore):
    if not USB_ID.fullmatch(key):
        raise ValueError("Invalid USB device")
    script = "$target='"+key+"'\n$restore="+("$true" if restore else "$false")+"\n"+SCRIPT
    return subprocess.list2cmdline(["-NoProfile","-NonInteractive","-Command",script])


def execute(key, restore):
    kernel=c.WinDLL("kernel32")
    directory=c.create_unicode_buffer(1024)
    if not kernel.GetSystemDirectoryW(directory,len(directory)):
        return 8
    path=Path(directory.value)/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    launch=Launch(c.sizeof(Launch),0x40|0x100,None,"runas",str(path),command(key,restore),directory.value,0)
    if not c.WinDLL("shell32").ShellExecuteExW(c.byref(launch)):
        return 7
    process=w.HANDLE(launch.process)
    try:
        code=w.DWORD()
        if kernel.WaitForSingleObject(process,0xffffffff)!=0 or not kernel.GetExitCodeProcess(process,c.byref(code)):
            return 5
        return code.value
    finally:
        kernel.CloseHandle(process)


class DiskTask(QThread):
    result=Signal(str,bool,int)

    def __init__(self,key,restore,parent):
        super().__init__(parent)
        self.key,self.restore=key,restore

    def run(self):
        try:
            if hasattr(self,"storage") and not self.storage.released.wait(5):
                code=4
            else:
                code=execute(self.key,self.restore)
        except (OSError,ValueError):
            code=8
        self.result.emit(self.key,self.restore,code)
