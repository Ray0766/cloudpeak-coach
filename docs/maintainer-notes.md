# 作者的待办和备注

这份文档是 2026-11-27 从 README 里移出来的：它是作者给自己记的事，对第一次来的人没有用。文字原样搬来，写于 2026-11-24 到 11-26 之间，**没有重新核对**，有的可能已经做完或不再成立。

## 还要你来做的

- **4K 截帧**：军械库「选择一个」面板（普通、TrueDamage 变体、3 选项的，选完后再截一张）；备战阶段右侧玩家列表的交叉双剑标记（最好含刚有人出局的一回合、野怪回合前一回合）；装备栏里有散件、海克斯框里有银色 / 棱彩和带 + 版本的帧，以及一张有光明版装备的；萨勒芬妮、拉露恩、悠米、奇亚娜播报的局开局遭遇横幅。
- **客户端核对**：阵容规划里粘贴 `023fc4183ee4123f63fb3f5000000000TFTSet19`（应显示艾克、玛尔扎哈、拉露恩、蕾欧娜、布隆、蒙多医生、纳什男爵）和 `02449000000000000000000000000000TFTSet19`（看 449 显示成纳瑟斯、格雷福斯还是莫德凯撒）；10 级（能到的话 11 级）商店概率；连胜 / 连败火焰提示里每档给多少金；第 5 阶段输一场掉多少血、对方剩几个棋子；2-1 选海克斯时每张卡是不是 2 次刷新。
- **开着 live 打一局**：生成逐回合快照（`logs/games/<对局号>.snapshots.jsonl`），曲线和“决策时你排第几”才有多个点；同时确认屏幕读取节奏（timeline 每 5 分钟一条 perf）、4-2 选完后出现 `augment_pick`（来源 screen）、军械库窗口期能读到选项。（本机的旧账本已在 2026-11-24 改写成当前的棋子 id，改写前的副本在 `logs/backup/games-before-remap-20261124/`。）
- **Riot API 密钥**（可选）：LP 曲线要用（`personal.lp_state()` 现在是空壳；PBE 没有排位分）。
- 开机启动本机已装（2026-11-24；`autostart status` 查看，`autostart remove` 删除）。在 `/review` 继续标不一致的决策点（攒到 10 条再看“建议对”的比例，决定要不要关局内建议）。

## 原来写在这一节末尾的边界

不做：模拟键鼠或任何替你操作的功能；读游戏内存、注入；任何专门躲避反作弊的手段。账号风险（Riot 把“游戏中替你下结论”列为违规）由使用者自己承担；局内显示建议会提高这一风险。不想在局内看经济建议：`config.yaml` 写 `advisor: {show_live: false}`，建议只记日志。

（现在的说法在 README 的「风险和边界」一节。）

## 这一轮（2026-11-27）留给作者定的

- 项目的公开名字、许可证：作者 2026-11-27 定了，名字「云巅教练」（发布名 `cloudpeak-coach`），许可证 GPL-3.0-or-later（`LICENSE`、`pyproject.toml`）；要改成 GPL-3.0-only，只改 `pyproject.toml` 的 `license` 和 README「许可证」一节的那一句。
- 用现在的代码开着面板打一局：README「还没验证的」第一条（真实鼠标点游戏条的按钮、「读不到：X」、更新后的等级标签）和按窗口截图那一条都等这一局。
- 仓库里 `data/sheets/18`、`19` 的榜单快照（TFT Academy 的内容）：作者 2026-11-27 定了移走。`data/sheets/` 不再进 git，导入的榜单在 `data/ext/academy/<赛季>/`，笔记的格式在 `docs/sheets.md`。
- 公开仓库首提交用哪个身份：这个仓库现有的提交都用个人邮箱，`tools/publish_check.py` 对它们报 `commit-email`（这也是公开仓库从新的首提交开始的原因之一）。首提交用 GitHub 的 noreply 地址做，检查就不报；用别的地址也可以，是你的决定。
- README「风险和边界」是草稿，措辞待定；Riot《Legal Jibber Jabber》第 6 节要求的声明原文已照 Riot 页面加上（2026-11-27 读取），开头的 `[The title of your Project]` 已换成「云巅教练 (cloudpeak-coach)」；安装包的 NOTICE.txt 里是同一段（`tools/build_app.py`），改措辞时两处一起改。

## 公开仓库：新的首提交和第一个发布（2026-11-28 写的步骤，还没做过）

这个仓库的历史不推到公开仓库：里面的提交都用个人邮箱，旧提交的说明里还有对局号和机器上的路径，更早的文件里有过 PUUID（`tools/publish_check.py` 不加 `--no-commits` 时对它们报 `commit-email`、`game-id`、`machine-path`）。公开仓库从一个新的首提交开始，第一次推送和第一个发布一起做，都等作者明确说可以了再做：

1. 在要发布的分支上跑全套测试，再跑 `.venv\Scripts\python.exe tools\publish_check.py --ref <分支> --no-commits --private-from <本机检出>`（这里只查文件：这个分支的提交本来就不推出去），要 `findings: none`。
2. 在仓库外面建一个**新文件夹**（不在这个检出里面，也不是它的工作树），只放导出的文件：`git -C <本机检出> archive --format=zip -o <新文件夹的上一级>\export.zip <分支>`，解压到新文件夹。导出的只有 git 跟踪的文件：没有 `.git`、`data/`、`logs/`、`config.yaml`、`.claude/`。
3. 在新文件夹里 `git init -b main`，`git add -A`，提交**一次**，作者和提交者都用 GitHub 账号的 noreply 地址（`<数字 id>+<用户名>@users.noreply.github.com`，在 GitHub 的邮箱设置里能看到）：`git config user.name "<名字>"`、`git config user.email "<noreply 地址>"` 写进这个新仓库自己的设置，再 `git commit -m "云巅教练 0.1.0"`。
4. 在新文件夹里跑 `<本机检出>\.venv\Scripts\python.exe tools\publish_check.py --private-from <本机检出> --list`：这次不加 `--no-commits`，连那一个提交一起查，要 `findings: none`；再把 `--list` 列出的文件清单从头看一遍。
5. 安装包从这个新提交打：在新文件夹里 `py -3.11 tools\build_app.py`（`_build.py` 记下的就是公开仓库的这个提交；NOTICE.txt 写的源代码出处是公开仓库加标签 `v0.1.0`）。发布的只能是这一步打的包：之前打的（比如 2026-11-28 的集成构建，打自 `afe4247`）缺之后的改动，页面上还有源代码版的说法。打完在 `dist` 里 `sha256sum -c SHA256SUMS.txt`（Git Bash）核一遍；装一次、开着对局用一次，再发。
6. 在 GitHub 上建空的仓库 `Ray0766/cloudpeak-coach`（不让它生成 README、LICENSE 或 .gitignore），在**新文件夹**里加 remote，**只推 main**：`git push -u origin main`。不要 `--all`、不要 `--mirror`，也不要从这个私人检出推任何东西：私人的历史（个人邮箱、旧的 PUUID 和对局号）一旦到了那个远端就收不回来。
7. 和第一次推送一起发第一个发布：`git tag v0.1.0`、`git push origin v0.1.0`，在这个标签上建 Release，附件是第 5 步的 `CloudpeakCoach-Setup.exe`（名字一个字都不能改：README 的下载链接 `releases/latest/download/CloudpeakCoach-Setup.exe` 和程序的更新检查都靠它）和 `SHA256SUMS.txt`。没有 Release 之前，README 的下载链接是 404，程序的更新检查也是 404（只在 `app.log` 里记一行，不提示）。
8. 发完以后，在仓库主页的 About 里把网址设成 Releases 页（`https://github.com/Ray0766/cloudpeak-coach/releases`）：这是账号里的设置，作者自己点。

以后的提交也在这个新文件夹里做（同一个 noreply 身份），每次推之前跑一遍第 4 步。
