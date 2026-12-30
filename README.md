# ActionMod · 终末地动作助手

基于 [ApplepieManager](https://github.com/zonemodAE/ApplepieManager) 的 Windows x64 动作实验插件。当前原型为 0.0.17，支持右臂动作编辑、离线预览、实机播放和肩部目标输入。

## 构建

安装 Visual Studio 2022 的 C++ 桌面开发工具和 Python 3。将 ApplepieManager 放在本仓库的同级目录，开发基线为 a237d96。在仓库根目录运行以下命令。

```powershell
.\build.bat
```

也可以用 ` .\build.bat D:\ApplepieManager\sdk` 指定 SDK。生成的 `bin\ActionModProbe.dll` 包含构建机的采集目录路径，换机器后请重新构建。

## 试用和验证

- 运行 `ArmStudio.bat`，打开 `actions/high-wave.json` 编辑和预览挥手动作。
- 实机操作见 [路线图](ROADMAP.MD)。F8 仅读取 120 帧，切换干员后需重新采集。
- 运行 `test.bat` 构建本地测试程序。Python 测试可用 `python -m unittest discover -s tests` 运行。部分测试和报告链接依赖本地采集日志或生成文件，仓库未附带这些文件。

[时序报告](SKELETON-TIMING-REPORT.md) 记录了梨诺的实机验证。四名干员的离线测试使用代理躯干，其他干员仍需实机验证。实时输入示例使用合成关键点。
