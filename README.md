# MIDLANE LAB

Dota 2 中路对线复盘工具：输入比赛编号，从录像战斗日志分析双方中单的平 A、技能伤害、挨打来源、击杀和恢复道具状态。

## 下载与运行

在 [Releases](https://github.com/butterbowz1211-dsq/midlane-lab/releases) 下载 Windows 便携包，完整解压后双击 `DotaMidlane.exe`。

- 支持 Windows 10/11，无需安装 Python。
- **exe 旁边的 `_internal` 文件夹必须保留**；便携目录方式无需在每次启动时解压到临时目录。
- 用 Edge 应用模式打开界面；找不到 Edge 时使用默认浏览器。
- 输入最近比赛的纯数字编号，选择 6 / 10 / 15 分钟，点击“开始分析”。
- 自动识别中单失败或比赛换线时，在高级选项选择天辉、夜魇各一名中单。
- 报告自动保存在本机，支持报告库回看和复制 Markdown。

## 功能与口径

| 项目 | 内容 |
|---|---|
| 平 A 互拼 | 命中次数、伤害、每击均伤、每分钟分布；排除双方幻象 |
| 技能伤害 | 按施法者和技能/法球来源分组 |
| 挨打来源 | 小兵、野怪、防御塔、其他单位及游走英雄 |
| 英雄击杀 | 与中单有关的英雄死亡，排除幻象和复活触发 |
| 恢复状态 | 读取清晰、大药、魔瓶、吃树的实际 buff 目标、持续时间和移除事件 |

统计窗口为 `[0, N 分钟)`。伤害是护甲/魔抗结算后的日志值；没有伤害事件的未命中不计入平 A。恢复观察会延伸至窗口之后，以检查窗口末尾开始的恢复。提前移除且附近有伤害仅标为**疑似伤害打断**，不能排除驱散等原因；证据不足时不会默认判为完整。

## 源码运行

需要 Python 3.12；以下命令在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

只运行本地服务：

```powershell
.\.venv\Scripts\python.exe app.py --serve-only --port 8899
```

然后打开 `http://127.0.0.1:8899`。服务仅监听本机回环地址。

命令行分析：

```powershell
# 将 MATCH_ID 替换为你的比赛编号
.\.venv\Scripts\python.exe midlane.py MATCH_ID --minutes 6 --fast
```

可使用 `--mid hero_a,hero_b` 指定两名中单，英雄名称须匹配比赛阵容；`--reparse` 强制重新解析。`--fast` 解析到所选窗口之后一分钟，事件缓存会记录覆盖范围，不足时重新解析。

## 数据与网络

程序读取 OpenDota 官方公共 API 和 Valve 官方录像服务；不需要私人 API 密钥，不上传本地录像或报告。联网请求会向这些官方服务发送所查询的比赛编号，首次分析需要下载录像。

在线录像通常只保留约两周。已下载的本地录像或足够完整的事件缓存可以继续复用。支持按文件头识别 zstd、bzip2、gzip 压缩录像。

| 运行方式 | 默认数据目录 |
|---|---|
| Windows exe | `%LOCALAPPDATA%\DotaMidlane` |
| 源码 | 仓库内 `cache/`、`replay/`、`reports/` |

通过 `app.py --data-dir PATH` 或 `MIDLANE_DATA` 环境变量指定数据目录。缓存、录像、报告、个人截图、凭据和本地构建产物均不纳入本仓库。

## 测试与构建

```powershell
.\.venv\Scripts\python.exe -m unittest test_regressions -v
node test_ui.js
.\.venv\Scripts\python.exe -m PyInstaller build.spec --noconfirm
```

构建产物位于 `dist/DotaMidlane/`，必须分发整个目录。GitHub Actions 在推送后测试和构建；版本标签会生成可下载的 Windows Release。

回归测试覆盖提交按钮、失败任务状态、非法输入、短窗口缓存、损坏元数据、截断解压、本地录像复用、幻象、统计边界和恢复状态。单元测试使用合成数据，不包含个人比赛记录。

## 限制

- OpenDota 未提供中单位置时需要手动选择；工具不判断英雄是否一直位于中路。
- 特殊单位和机制受战斗日志标记限制，结果不等于引擎完整行为记录。
- 恢复打断属于基于日志的推断，界面会区分证据不足。
- 无本地数据且在线录像已过期时，无法重新分析。

代码采用 MIT License。英雄头像和 Dota 2 数据属于 Valve，本项目与 Valve 无隶属关系。
