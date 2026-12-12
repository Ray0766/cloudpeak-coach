# 从源代码运行和开发

普通用户用安装包（见 [README](../README.md)），不需要这份文档。这里是从源代码运行的完整说明：2026-11-28 从 README 移过来的（那时 README 改成了给安装版用户看），大部分文字原样，改了已经不成立的几处（演示的循环、`setup --check-channel` 的输出日期、全屏版的版式见 README），另加了几段（按窗口截图、桌面应用、测试开的窗口、发布、`for_player`）。数字都来自作者一台机器（Windows 11，4K 屏）。

项目名是「云巅教练」，发布名 `cloudpeak-coach`（`pyproject.toml` 的 `name`）；命令和代码里的包名是 `cloudpeak`（`python -m cloudpeak …`，用 `pip install .` 装的还有同名的命令 `cloudpeak`）。

从源代码运行和安装版是同一份代码，主要的区别：数据放在检出的文件夹里（或环境变量 `CLOUDPEAK_HOME` 指的文件夹），不是 `%LOCALAPPDATA%\CloudpeakCoach`；面板端口 8770（安装版 8780，两个可以同时开）；全屏版是浏览器里的一个标签页，没有托盘图标、没有准备数据的页面、不查新版本（`python -m cloudpeak app` 例外，见[桌面应用](#桌面应用)）；能用 AI 教练（安装版不带）；取数据和自检是命令（安装版是托盘的「重新取数据」和「自检」），面板上叫你做什么的话也按这个分两种说法（见[开发](#开发)的 `for_player`）。

下面的命令都写成 `.venv\Scripts\python.exe -m cloudpeak …`；每条命令做什么、面板每一块怎么算：[reference.md](reference.md)。

## 你需要

- Windows 10 或 11（只在 Windows 11 上跑过）。
- 云顶之弈的 Riot 独立客户端，简体中文。游戏设成「无边框」或「窗口」：独占全屏时截到的是黑屏，游戏条也盖不上去。画面 16:9，1920×1080 或更高。
- [Python 3.11](https://www.python.org/downloads/)，安装时勾上 “Add python.exe to PATH”。3.12 和 3.13 也装得上锁定的依赖、测试通过（2026-11-27，作者机器，各一次），但 `setup.bat` 的整套流程和面板本身只在 3.11 上跑过。
- Microsoft Edge（Windows 自带）：游戏条用它开窗口。没有 Edge 就只有浏览器里的全屏版。
- 能联网；约 400 MB 磁盘。

## 安装：`setup.bat`

**1. 下载。** `git clone <仓库地址>`，或在仓库页面下载 ZIP 后解压。文件夹的完整路径不要超过 100 个字符（例如放在 `C:\tft`）：Windows 默认限制路径长度，太长时 pip 装不上某些包。

**2. 双击 `setup.bat`**（在终端里是 `.\setup.bat`）。它依次做三件事，每一步都会说自己在做什么：

1. 在这个文件夹里建一个虚拟环境 `.venv`（不动你系统里的 Python）；
2. 按 `requirements.txt` 里锁定的版本装依赖：下载约 120 MB，装好后 `.venv` 约 360 MB；
3. 取数据：赛季静态数据、专家榜单、MetaTFT 统计、Blitz 阵容、图标（约 750 个请求、20 MB，只读公开数据）。

全程约 4–6 分钟（作者机器上五次：212、236、261、265 秒，2026-11-28 在一个新克隆里 369 秒，其中取数据 323 秒：MetaTFT 162 秒、图标 160 秒）。结尾写「都取好了」就是装完了。某一样数据没取到时，它会写「没成功」、原因和单独重试那一步的命令，其余照常继续，退出码是 1；网络好了再运行一次 `setup.bat` 即可：装过的不重装，下过的图标不重下（几小时内再跑一次约 10 秒）。`setup.bat` 实际运行的是 `tools\install.py`。

**3. 开面板：双击 `start-panel.bat`。** 它打开一个控制台窗口，并在浏览器里打开全屏版 `http://127.0.0.1:8770/`。然后进游戏打一局：对局一开始，游戏条自己出现在游戏画面左上角，对局结束自己消失。不用了，在那个控制台窗口里按 Ctrl+C（或直接关掉它）。8770 被占用时它会说「端口 … 已被占用」并退出；换一个端口：`.venv\Scripts\python.exe -m cloudpeak live --port 8771`（`start-panel.bat` 不带参数，`demo` 也有 `--port`）。

## 不开游戏先看看：`demo`

```powershell
.venv\Scripts\python.exe -m cloudpeak demo
```

演示不截屏、不读游戏，只用本机已有的数据，玩家名换成 P1..P8。它用最近录下的、读得出来的一局：把你放回备战回合、血量记成 46，循环播放 备战 → 选秀 → 三选一 → 刷新后 → 刚选完 → 军械库（数据里没有的阶段跳过）；最近那局的结算文件读不出来或找不到你时用再早的一局，启动的第一行会说。还没录过对局时，用本机的阵容数据拼一桌虚构的对局（只有备战和选秀）；连阵容数据都没有时只有局外的首页。演示里的置顶和锁定只在内存里，不写 `data/plan.json`。

不开游戏试游戏条：演示开着时，另开一个终端运行

```powershell
.venv\Scripts\python.exe -m cloudpeak strip open --seconds 8
```

它出现在主显示器左上角，8 秒后自己关（不带 `--seconds` 就开到你按 Ctrl+C；`start-strip.bat` 就是 `strip open`）。浏览器里打开 `http://127.0.0.1:8770/strip` 也行，锁定 / 换一套都能点。

## 哪里不对：`doctor`

```powershell
.venv\Scripts\python.exe -m cloudpeak doctor
```

每行一项：`[OK]` 正常；`[!!]` 要处理，这一行会写怎么办；`[--]` 只是说明（没开游戏、没装可选的包）。装好、没开游戏的机器上，最后一行是「都正常（标 -- 的只是说明，不用处理）」，退出码 0；有 `[!!]` 时退出码 1。进了对局再跑一次，它会多检查游戏窗口、截屏和读屏，还说现在用哪种截图方式、为什么。

## 客户端更新之后：`selfcheck`

更新后的第一局，在备战阶段另开一个终端：

```powershell
.venv\Scripts\python.exe -m cloudpeak selfcheck --expect planning
```

它对当前的游戏画面把每个读数跑一遍，一项两行：读到没有、读到的值、看的是画面的哪一块、在那里看到了什么字。例如：

```text
[读到] 等级：3
        看的是 x 16.0–23.5% y 80.0–86.5%（像素 307,864–451,934）；徽标处的文字「Lvl.3」；经验条 4/6 对应 3 级；概率条对应 3 级
……
结论：11 项读到，没有该读到却没读到的
```

每项开头是 `[读到]`、`[推出]`（没直接读到，由别的读数推出来的）、`[没读到]`、`[不在画面]` 或 `[没法查]`。末尾另有两行「客户端文件」：日志和结算文件找到没有、认出多少条记录。

| 退出码 | 意思 |
|---|---|
| 0 | 该读到的都读到了 |
| 1 | 有读数没读到，或一个都没读到，或画面上是对局而客户端日志里没有对局 |
| 2 | 没法检查：没开游戏（「未找到云顶窗口」）、给的文件不是图片、没有静态数据；或没加 `--expect` 而底栏一项都没读到 |

也可以给它一张存图或一个文件夹（每帧一行，末尾是每个读数「读到 / 该读到」的汇总表）；`--annotate <路径>` 把每个读数看的区域画在图上；`--expect offer`、`--expect armory` 用于三选一和军械库的画面。截图和标注图是原画面，带着其他玩家的名字，贴出去之前要打码。

没读到时：等级、经验、概率条那几行写「不在升级经验表里」「不在概率表里」或「对不上」，是代码里的两张表过期了（见下一节）。金币靠一张金币图标的模板，连胜靠火焰的颜色：客户端换了图标或配色，要改代码才能修。读屏的位置都按 16:9 画面的比例标定，在 1080p 和 4K 的存帧上验证过；读屏只认简体中文和英文。

**按窗口截图**：`capture.method: auto`（默认）且已开启实时辅助时，`live` 在对局中自己查（`cloudpeak/autocap.py`，见 [reference.md](reference.md)「截图方式」）：TFT.log 说对局在进行、屏幕上是一回合（读到了顶栏和底栏）、游戏在前台、没被挡住时，每 2 秒顺着一次平常的截图比一次，拿游戏条当遮挡（不开自己的窗口），游戏条展开时 4 次、约 6 秒查完（收起、关着时等它，不开会话、不截），成立就写结论（`made: auto`）、下一次截图起换成按窗口截；游戏被挡住、不在前台时再量「被挡住时还在更新」。Windows 10（build 20348 之前，会话关不掉黄框）上、查到过黄框的 build 上、没有游戏条可当遮挡时（关着、点击穿透）、`capture.method` 不是 `auto` 时不自己查，`doctor` 写明原因。下面的命令是手动复查。`selfcheck --capture` 开着对局（最好在备战阶段，游戏用无边框窗口）逐项查按窗口截图（Windows Graphics Capture）：截不截得到、和屏幕截图一不一样、盖在游戏上的窗口进不进画面、被挡住和不在前台时游戏还画不画、有没有黄框、每帧多少毫秒。它在游戏条的位置盖一块品红色方块约 2 秒（本工具自己的置顶窗口，不抢焦点，点击穿过它，不向游戏发送任何东西）；「被挡住、不在前台时还在更新」那一项要你在 `--wait` 秒内（默认 30）把别的窗口切到前面、盖住游戏至少 25%。退出码 0 = 需要的项都成立，1 = 有一项不成立，2 = 没法查（不写结论，之前的结论不变）。结论写进 `data/capture_check.json`，`capture.method: auto`（默认）从下一次截图起照它办，不用重启面板；它只对这台电脑、这个 Windows 版本和同样的游戏窗口（窗口类、客户区大小、无边框还是带标题栏、显示缩放）有效，换了就回到屏幕截图。安装版托盘的「自检」跑的是同一个检查（不查被挡住那一项）。

## 每个补丁、每个赛季

默认设置是第 19 赛季、PBE 数据（`cloudpeak/config.py` 的 `set`）。

**每个补丁之后**（名字、数值、图标会变）：再运行一次 `setup.bat`，或者

```powershell
.venv\Scripts\python.exe -m cloudpeak setup
```

面板开着时，默认每 6 小时刷新 MetaTFT，每 2 小时刷新 Blitz、TFT Academy 和 OP.GG；赛季静态数据和图标只在 setup 时取。然后按上一节在第一局做一次自检。

**新赛季**：在这个文件夹的 `config.yaml`（没有就新建）里写新赛季的编号，再运行 `setup.bat`：

```yaml
set: {key: "20", channel: pbe}
```

另外核对代码里的两张表，新赛季常改它们：`cloudpeak/econ.py` 的 `XP_TO_NEXT`（各级升级要的经验）和 `cloudpeak/pool.py` 的 `SHOP_ODDS`（各级的商店概率）。

**正式服数据和 PBE 数据**：默认读 MetaTFT 的排位队列（`set.channel: latest`）。新赛季先只在 PBE 队列里有统计，那时在 `config.yaml` 写 `set: {channel: pbe}`；什么时候换回 `latest` 不看日期，看排位队列是不是已经换成了你的赛季。查：

```powershell
.venv\Scripts\python.exe -m cloudpeak setup --check-channel
```

2026-12-06 的输出（第 19 赛季已经在排位队列里，默认设置对得上）：

```text
MetaTFT 现在每个队列的阵容数据是第几赛季（要的是第 19 赛季，现在的通道是 latest）：
  排位队列（通道 latest）：第 19 赛季，63 套阵容
  PBE 队列（通道 pbe）：第 19 赛季，63 套阵容
结论：通道 latest 的队列有第 19 赛季的数据，现在的设置不用改。
```

等「排位队列」那一行写的是你的赛季（那时结论下面那行会写怎么换），就把 `config.yaml` 里的 `channel: pbe` 删掉（或写 `latest`），再运行一次 `setup.bat`。换早了，setup 的 MetaTFT 那一步会写「数据是第 N 赛季，不是第 M 赛季，跳过」，没成功、退出码 1，已有的统计留着；把通道改回 `pbe` 再运行一次 setup 就恢复了。这条命令只发两个请求，不取数据、不写文件；退出码 0 = 现在的通道对得上，1 = 对不上或没查到。

## 赛后

- 对账页 `http://127.0.0.1:8770/review`：每局 8 个人的血量和强度曲线、终局棋盘、每个决策点上「建议」和「你实际做的」，不一致的可以逐条标「建议对 / 我对 / 说不清」。
- 名次列表：`.venv\Scripts\python.exe -m cloudpeak games`
- 把录下来的对局用现在的代码重放一遍：`.venv\Scripts\python.exe -m cloudpeak replaygame`（最近一局，逐回合列出目标阵容；要先开着面板打过一局）。见 README 的「实测数字」。
- AI 教练（可选，默认不装，安装版不带）：在对账页就某一局提问，这一局匿名化（玩家名换成 P1–P8）后的数据会发给 Anthropic 的 Claude。要你自己的 API 密钥（环境变量 `Thesis_ANTHROPIC_API_KEY`），按次计费。装：`.venv\Scripts\python.exe -m pip install -r requirements-coach.txt`。不装不影响其余功能。这是从源代码运行时唯一会把对局内容发出去的功能。

## 数据放在哪

都在这个文件夹里：

- `data/ext/`：MetaTFT、Blitz、TFT Academy 的缓存和图标；`data/sets/`：赛季静态数据；`data/stats.db`：本地统计库。
- `logs/`：时间线、对局记录、截图。
- `config.yaml`：你的设置；`data/local_identity.json`：认出的本机账号；`data/plan.json`：置顶和锁定的阵容；`data/capture_check.json`：对局中自己查出（`made: auto`）或 `selfcheck --capture` 手动查出（`made: hand`）的按窗口截图结论。`data/cloudpeak.ico`：`shortcut install` 写的快捷方式图标。
- `data/sheets/<赛季>/`：你自己手写的笔记（标 `source: user` 的条目永远优先，导入不会改这两个文件；格式见 [sheets.md](sheets.md)）。刚装好时是空的：仓库不带任何榜单，TFT Academy 的榜单由 setup 导入到 `data/ext/academy/`。

这些都被 `.gitignore` 排除，不进 git。想放到别处：把环境变量 `CLOUDPEAK_HOME` 设成一个文件夹，`data/`、`logs/`、`config.yaml` 就都在那里。

**不要公开的：`logs/` 里的任何东西。** `logs/frames/` 的截图和 `logs/games/` 的结算记录里有同局其他玩家的名字；`selfcheck --annotate` 画出来的标注图也是原画面。提问题要贴图时先打码。`config.yaml` 和 `data/local_identity.json` 里是你自己的账号。

## 配置

在这个文件夹里放一个 `config.yaml`，只写要改的键（安装版的在 `%LOCALAPPDATA%\CloudpeakCoach\config.yaml`，键一样）。全部可调项和默认值在 `cloudpeak/config.py` 的 `DEFAULTS` 里，每一项旁边有说明。常用的：

```yaml
server: {port: 8770}            # 面板的端口（被占用时换一个；安装版是 app: {port: 8780}）
strip: {controls: false}        # 游戏条不要按钮，只显示；enabled: false = 不开游戏条
advisor: {show_live: false}     # 禁止从面板开启实时辅助
set: {key: "19", channel: latest}  # 赛季和数据通道，见「每个补丁、每个赛季」
capture: {method: screen}       # 只用屏幕截图（默认 auto：对局中自己查过、成立之后按窗口截）
```

游戏条还可以自己定位置（`follow_game: false` 加 `x`、`y`、`w`、`h`）、让点击穿透到游戏（`click_through: true`）、开热键（`hotkeys`，默认关；开了以后那几个组合键在游戏条显示期间被 Windows 占用，游戏收不到）。面板认不出哪个玩家是你时：`player: {riot_id: "名字#标签"}`。不想让它在后台联网：把 `ext`、`blitz`、`sheets` 的 `refresh_hours` 写成 0，数据就只在你运行 setup 时取。

全部子命令：`.venv\Scripts\python.exe -m cloudpeak -h`。

## 桌面应用

从 0.3.0 起，`app` 和 `live` 都只启动数据平台。公开资料刷新由 `publicdata.py` 负责，`session.py` 仅在本机确认开启后创建监测器。关闭时等待读取线程退出，关闭游戏条并发布全新的数据状态。默认 `advisor.show_live: true` 允许手动开启，设为 false 禁止开启。托盘自检只查资料和环境。下文的 `doctor`、`selfcheck` 等开发者命令仍可主动访问游戏或屏幕。

`python -m cloudpeak app` 用源代码跑安装包里的那个程序（托盘图标、第一次运行时的准备数据页面、更新提示，然后同 `live`），数据仍在检出的文件夹里；`--selftest` 是托盘「自检」做的检查。打安装包：`py -3.11 tools\build_app.py`（要 Windows 64 位上的 CPython 3.11，别的版本它会说并退出；它自己在 `build\app\venv` 建构建环境、下载便携版的 NSIS 3.11，不装任何东西；`build\` 打完约 670 MB，可以删），细节、实测和没测过的见 [app.md](app.md)。

**快捷方式**：`.venv\Scripts\python.exe -m cloudpeak shortcut install` 在桌面放一个「云巅教练（源代码）」快捷方式（`--start-menu` 放进开始菜单，和 `--desktop` 一起给就两处都放；`--dir 文件夹` 放到别处）。双击它在检出的文件夹里运行 `.venv\Scripts\pythonw.exe -m cloudpeak app`：不开控制台（输出写在 `logs\app.log`），托盘里是程序的图标，全屏版开在它自己的 Edge 窗口里；程序开着时再双击，是把全屏版拿到前面。退出：托盘菜单的「退出」，或 `.venv\Scripts\python.exe -m cloudpeak app --quit`。快捷方式的图标是 `data\cloudpeak.ico`（每次 `install` 按 `cloudpeak\appicon.py` 重写；`remove` 不删它，约 55 KB）。`shortcut status` 读出快捷方式运行的是什么、和这个检出一不一致；`shortcut remove` 删掉。名字和安装版的「云巅教练」分开：安装包装的时候写、卸载的时候删那个名字的快捷方式（桌面和开始菜单，不问），这个不受影响，两个可以同时放着。那里已经有一个同名、打开别的程序的（比如另一个检出的），`install` 不覆盖、`remove` 不删，要加 `--force`。还没有 `.venv` 时 `install` 照样写，但会提醒先运行 `setup.bat`。`live`（`start-panel.bat`、开机启动的 `autostart`）和这个快捷方式打开的 `app` 互相不拦：若同时手动开启两边的辅助，两个都会读屏和记录，可能出现两条游戏条，只开一个；`install` 看到开机启动装着时会提醒。2026-11-28 在作者机器上：用这条命令往一个临时文件夹里写了一个，再用 WScript.Shell 读回（目标、参数、工作目录、图标、说明都对）；`pythonw.exe -m cloudpeak app --no-view --no-tray` 在一个不显示的桌面上跑，1.1–1.7 秒后面板答 200，`--quit` 让它退出（退出码都是 0），输出进了 `logs\app.log`。真正的桌面和开始菜单上没放过，双击快捷方式本身也没试过。

## 开发

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

- 测试不联网，也不读写这个文件夹里的 `data/`、`logs/` 和 `config.yaml`（测试自己的数据放在临时目录）。结尾有 `network guard` 和 `write guard` 两行，括号里写着 `all by the guard's own tests` 才是正常。没有本机数据时约半分钟，有几项跳过。按窗口截图的几项测试（`tests/test_wgc.py`、`tests/test_capcheck.py` 里的一项）开一个测试自己的窗口，放在所有显示器下面、从不激活；不在屏幕显示的那个桌面上跑时（远程服务、`CreateDesktop` 建的桌面、锁屏），那里没有桌面合成，它们跳过。
- 界面版式检查（`tests/ui/`）另外要 Node.js、Microsoft Edge 和本机的真实数据（`data/sets`、`data/ext`，和录下来的对局 `logs/games`：刚跑完 `setup.bat` 的克隆里还没有，要先开着面板打过一局），缺一样就跳过。它用当天的数据拼页面，结果会随数据变：2026-11-27 在一个刚装好的克隆里它报了一处 24 像素的截断（2560×1360，局内合成纹章那一行），同一天换一份数据是 0 处。
- 依赖：清单在 `pyproject.toml`；锁定的版本在 `requirements.txt`（运行）、`requirements-dev.txt`（测试）、`requirements-coach.txt`（AI 教练），是从一个测试通过的环境生成的，不要手改。升级依赖后：装进 `.venv`、跑测试，再运行 `.venv\Scripts\python.exe tools\lock_requirements.py` 重新生成这三份（加 `--check` 只比较、不写），和 `pyproject.toml` 一起提交。生成用的环境要同时装了测试和 AI 教练两份依赖。
- 已有公开版本如遇玩家名与旧代码的普通词重名，逐条审阅后可以加 `--public-baseline <已公开的完整提交哈希>`。仅复用同路径上已核实的原行。新行、文件名、提交说明、对局号和 PUUID 仍须检查。
- 每次推到公开仓库之前：`.venv\Scripts\python.exe tools\publish_check.py`。它列出这次会公开的文件，查机器上的绝对路径、指到仓库外的路径、来自游戏画面的图和其他二进制文件、导入的第三方榜单、代理自己的文件；本机有 `logs/games` 和 `data/local_identity.json` 时再查录下来的对局 id、玩家名和 PUUID（文件内容和文件路径都查）；在没有它们的文件夹里（新的克隆、公开仓库的新文件夹）用 `--private-from <有它们的检出>` 指过去，否则这一项不查，最后一行写 `findings: none (without the private checks: …)`。推送也会带上提交本身，所以它还查这次会推出去的每个提交：作者和提交者的邮箱不是 noreply 地址的报 `commit-email`，提交说明按文件的同样规则查。GitHub 给每个账号一个 noreply 地址（`users.noreply.github.com` 下），用它做提交，个人邮箱就不会出现在公开仓库里；用哪个身份由你定（报了 `commit-email` 又想换：`git config user.email <noreply 地址>`，再改写还没推出去的那几个提交）。作者这个私人仓库的历史本身会报 `commit-email` 和 `machine-path`：它不推出去，公开仓库从新的首提交开始。只查文件、不查提交（比如检查一个历史不会推出去的分支）：加 `--no-commits`。只说在哪个文件哪一行、是哪一类，不打印值；有发现时退出码 1。测试里也跑不需要私人数据的那一半。它按形状找，是一张网，不是证明：换了写法的内容拦不住（压缩后再编码的图、拆成几段拼起来的路径、写成代码或文字的榜单）。所以推送前还要用 `--list` 把要公开的文件清单看一遍。公开仓库从一个新的首提交开始，步骤见 [maintainer-notes.md](maintainer-notes.md)。
- 发布：GitHub Release 的标签是 `v<版本>`（`cloudpeak/__init__.py` 的 `__version__`），附件的名字必须正好是 `CloudpeakCoach-Setup.exe`：README 的下载链接（`releases/latest/download/CloudpeakCoach-Setup.exe`）和程序的更新检查（比较 `tag_name` 和 `__version__`）都靠它；安装包里 NOTICE.txt 写的源代码出处也是这个标签。
- `.bat` 文件只能有 ASCII 字符、CRLF 换行：cmd 读带中文的批处理会跳行，有测试守着。安装过程中给人看的中文在 `tools\install.py`、`tools\no-python.txt`、`tools\no-venv.txt` 里。
- 面板、游戏条、对账页上给玩家看的话要是说到该做什么（「运行 python -m cloudpeak …」），安装版里要换成安装版能做的：用 `cloudpeak/config.py` 的 `for_player(源代码版的说法, 安装版的说法)`（安装版的说法用 `APP_REFETCH`「从托盘图标的菜单点「重新取数据」」、`APP_SELFTEST`「开着对局从托盘图标的菜单点「自检」」），它按 `config.is_app()` 选一句：只有安装版里有 `cloudpeak/_build.py`。`tests/test_app_texts.py` 守着：面板读的那些模块里，每个写到 `python -m cloudpeak` 的字符串都要是 `for_player` 的第一个参数，`web/` 的页面里不能自己写这条命令。命令行、doctor、selfcheck、setup 和回放是源代码版自己的；安装版的自检把 doctor 的提示换成安装版的做法（`desktop.app_hints`）。
- 图标：程序、安装包、托盘和快捷方式的图标，网页的标签页图标，README 顶上的字标，都出自 `cloudpeak/appicon.py` 里的同一份几何（见 [app.md](app.md#图标)）。.ico 由代码画；`cloudpeak/web/logo.svg`、`docs/wordmark-light.svg`、`docs/wordmark-dark.svg` 是用同一份数字写出的 SVG 文字文件：改了数字运行 `.venv\Scripts\python.exe -m cloudpeak.appicon` 重写它们，`tests/test_desktop.py` 守着提交的文件和代码一致。仅允许两张经过 SHA-256 校验的原创主题背景图，其余图片不可提交；字标里的字用读者系统里的字体，不带字体文件。
- 模块分工、面板每一块的算法、时间线记录的格式：[reference.md](reference.md)。作者自己的待办：[maintainer-notes.md](maintainer-notes.md)。
