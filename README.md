# LocalGuard

Windows x64 本地端口监控工具。使用 PySide6、SQLite 和 QtAwesome。

## 测试许可

LocalGuard 目前仅供非商业测试、评估和学习，源码公开，采用自定义[测试许可](LICENSE)，并非开源许可证。允许本地修改测试和反馈问题。未经书面授权，禁止商用、生产部署、出售或分发原版及修改版。可分享官方链接。测试版按现状提供，不提供担保。第三方组件适用各自许可。

## 试用

普通用户下载 LocalGuard-Windows-x64.zip，完整解压后双击 LocalGuard.exe。
双击 Test.cmd 执行基本自检。具体操作和数据目录见 [使用说明](tools/使用说明.txt)。

## 源码运行

使用 Windows x64 和 CPython 3.11（已测试 3.11.9），首次运行需要联网。
双击 LocalGuard.cmd 自动创建 .venv、安装依赖并打开窗口。
需要仅显示悬浮条时运行 LocalGuard.cmd --compact。更新依赖后重新运行 setup.cmd。
源码版本使用项目目录 events.db，与免安装版独立。请勿将使用后的目录直接转发。

开发者可在项目根目录运行以下命令。

```powershell
.\setup.cmd
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\python.exe monitor.py --self-test
.\.venv\Scripts\python.exe monitor.py
```

## 目录

- monitor.py 负责入口、事件处理和信任管理
- dashboard.py、settings_ui.py 负责界面、托盘、悬浮条和设置
- ports.py、display_ports.py 负责 Windows 接口检测
- test_monitor.py 包含回归测试
- tools 包含发布脚本与测试说明
- release 存放可分享的压缩包，build 和 dist 为构建目录

## 生成测试包

在独立源码目录运行，构建会替换 dist 下的同名产物。先退出正在使用该目录的程序。

```powershell
.\setup.cmd
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.22.3
.\tools\build.cmd
.\.venv\Scripts\python.exe tools\release.py
```

发布脚本检查依赖、运行回归测试、生成源码和 Windows 测试包，
再从临时目录执行解压后的自检。仅分享 release 中的 ZIP。
