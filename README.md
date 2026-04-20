# 视频批量延展与本地化工具

一个基于 `Python + Tkinter + ffmpeg` 的本地 GUI 工具，用于批量处理视频本地化任务。

## 功能

- 读取 CSV 规则文件
- 根据视频目录自动匹配主视频
- 批量叠加无敌话、右上角包边、POV
- 批量拼接落版
- 支持输出命名和输出目录规则
- 支持任务预览和执行日志

## 当前版本

当前仓库初始版本使用文件：

- `video_localization_gui_v1_1_dev.py`
- `启动视频本地化工具_v1_1_dev.bat`

## 使用方式

1. 安装 Python 3
2. 安装依赖：

```bash
pip install pillow pandas openpyxl
```

3. 安装 `ffmpeg`，并加入系统 `PATH`
4. 双击启动：

```text
启动视频本地化工具_v1_1_dev.bat
```

## 说明

- 建议将启动器和 Python 脚本放在同一目录
- 本地配置文件 `video_localization_config.json` 不建议提交个人路径
