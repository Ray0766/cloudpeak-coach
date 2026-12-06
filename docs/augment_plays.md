# 海克斯玩法表（augment playbook）

2026-11-30 写。每个海克斯一条：它是什么类、对选阵容意味着什么、怎么玩、出处。数据在 `cloudpeak/data/augment_plays_19.json`（随包和安装版发），由 `tools/augment_plays.py` 生成，`cloudpeak/augplay.py` 读它。

- 重新生成（只读本机 `data/`，不联网）：`.venv\Scripts\python.exe tools\augment_plays.py`；`--check` 只比对不写。
- 生成用到：赛季数据 `data/sets/19/setdata.json`（描述、标签），应用导入的阵容攻略（`data/ext/academy/19/comps.yaml`、`data/ext/metatft/comp-augment-tiers-pbe.json`、`data/ext/blitz/bundle-19.json`：哪些阵容列了这张海克斯、主C 是谁、什么节奏），和 `tools/augment_research_19.py`（逐个查到的玩法，最后合并、覆盖生成的条目）。
- 数据文件里不写网址：数据文件写了数据源的域名会被 `tools/publish_check.py` 当成导入的清单（third-party-list）。网址写在代码里：`augplay.SOURCES`（固定来源）和 `tools/augment_research_19.py`（逐条来源）。

## 每条的字段

| 字段 | 意思 |
|---|---|
| `kinds` | 它做什么，取自文件里的 `kinds` 词表，主类在前：`unit_3star` 保证三星 / `unit_grant` 给指定弈子 / `unit_random` 随机弈子 / `unit_stream` 之后持续给 / `emblem` 指定纹章 / `emblem_unit_trait` 所给弈子的羁绊纹章 / `emblem_random` 随机纹章 / `spatula` 铲子锅冠冕 / `hero` 英雄海克斯 / `trait` 羁绊海克斯 / `trait_quest` 棱彩巡演 / `unlock` / `duplicator` / `reroll` / `econ` / `xp` / `items_component` / `items_completed` / `items_artifact` / `combat` / `positioning` / `random_augment` / `board_change` / `not_offered` |
| `unit` | 游戏运行时才定的弈子：`rule`（`granted_at_pick` 选时给的 / `random_at_pick` 随机 / `next_1cost_bought` 下一个买的 1 费 / `first_3star` 第一个三星）、`pool`（候选弈子 id）、`star_now`、`star_final`、`final_by`（"3-1"、{"rounds_after_pick": N}、"pick"、"next_purchase"、"first_3star"）、`certain`、`emblem_traits`（候选弈子各自可能给的纹章羁绊）、`copies_at_pick`、`copies_per_round`。其余为 null |
| `emblem` | `{trait, count}`，或 `{from: granted_unit_trait / granted_unit_class / granted_unit_last_trait}` |
| `hero` / `traits` | 英雄海克斯的弈子；海克斯关联的羁绊 |
| `grants` / `grants_need_trait` | 羁绊 / 纹章海克斯送的弈子，和它们只在「以这个羁绊为主羁绊」的阵容里才算的那个羁绊（巨星能量送的莉莉娅是 K/DA + 护卫，不能把人拉去护卫 · 贾克斯） |
| `comp.mode` | 对阵容的要求：`carry_3star` 围绕三星弈子当主C / `hero_carry` / `trait_vertical` 该羁绊做主羁绊 / `play_trait` 要有该羁绊 / `flex_emblem` 按拿到的纹章 / `reroll` 偏低费搜三星 / `fast_level` 偏速 8 速 9 / `none` |
| `comp.*` | `must_carry_3star`、`trait_vertical`、`prefer_traits`、`prefer_units`、`prefer_style`（"reroll" / "fast" / null）、`avoid`（风格）、`max_trait_count`（小分队：3）、`short`（一句话效果，拼成 reason_text：「名字：short，玩某羁绊」）、`note`（给人看的一句玩法） |
| `play` | 怎么玩：`tempo`（`reroll_1` 1 费 5 级慢 D / `reroll_2` 6 级 / `reroll_3` 7 级 / `fast8` / `fast9` / `standard`，文件里 `tempos` 词表）、`tempo_text`、`favours`（适合的主C / 弈子 id）、`take_when`、`skip_when` |
| `sources` | `[{key, ...}]`：`desc` 描述本身；`academy_comps` / `metatft_guides` / `blitz_comps` 列了它的阵容（带 `carries`）；`tftninja`、`metatft_roles`；`research`（`read` 日期、`claim` 一句话，网址在研究文件里） |
| `researched` | true：玩法查过（单位、纹章、英雄、羁绊类在 2026-11-30 做了；研究文件里的条目合并后也是 true）；false：只是按描述读出来的，`play` 是空的，等着查 |

## 怎么查一个（给并行的代理）

1. 每个 id 先读它的描述：`data/sets/19/setdata.json` → `augments`（只读）。描述说清楚的部分（给什么、什么时候给）不用再查。
2. 查玩法：什么节奏（速 8 / 速 9 / 几级 D）、适合几费的阵容、偏向哪些主C / 装备、什么时候拿、什么时候不拿。只认第 19 赛季（棱彩音乐盛典，PBE，正式服约 12-01 到 12-03）的资料，以前赛季同名海克斯的评价不算证据。
3. 2026-11-30 实际有用的来源：
   - `https://tft.ninja/sets/19/augments`：全部海克斯的英文效果（页面写 Updated Nov 24, 2026，PBE 19.1.0.6018196），没有玩法建议；WebFetch 能读，页面长，要用 offset 分段。
   - 本机已导入的攻略（只读）：`data/ext/academy/19/comps.yaml`（TFT Academy 48 套阵容，每套的 `augments`、`style`、`tempo`、`notes`）、`data/ext/academy/19/augments.yaml`（各轮次字母评级）、`data/ext/metatft/comp-augment-tiers-pbe.json`（MetaTFT 攻略里的 S / A 海克斯和攻略标题，例如 "Kayn > EARLY LEARNINGS > lvl 5 reroll"）、`data/ext/blitz/bundle-19.json`（每套阵容的常用海克斯和升级节奏）。生成器已经把「谁列了它」写进 `sources`；查的时候看这些阵容的 `style` / `tempo` 就能定节奏。
   - `https://data.metatft.com/lookups/TFTSet19_pbe_en_us.json`：英雄的 `role`（坦克 / 非坦克），1.3 MB。
4. 试过、没用的：blitz.gg 和 mobalytics.gg 的海克斯页（403）；tactics.tools 的海克斯页（还是第 18 赛季 18.7）；中文搜索「棱彩音乐盛典 海克斯 金色星光秀 / 值得等待」只搜到赛季介绍（17173、什么值得买、B 站视频标题），没有逐个海克斯的玩法；英文「TFT set 19 PBE "Star of the Show"」只搜到效果表。值得再试的搜索词：海克斯英文名 + "TFT" + "set 19"、"PBE" + 海克斯英文名 + "reroll" / "fast 8"、中文名 + "云顶" + "S19" / "金铲铲"、B 站「S19 海克斯 推荐」；正式服上线后 MetaTFT / tactics.tools 的海克斯统计页（每个海克斯的均名和常配阵容）。
5. 每查一个，在 `tools/augment_research_19.py` 的 `RESEARCH` 里加一条（Python，不是 JSON），只写查到的东西：

```python
"DA_LevelUp": {
    "comp": {"mode": "fast_level", "prefer_style": "fast", "note": "立刻 10 经验、买经验多 2：2-1 拿就 3-2 上 6、4-1 上 8，走 4 费速 8。"},
    "play": {"tempo": "fast8", "favours": ["DA_Jinx19"], "take_when": "要走速 8 的阵容、血量健康时", "skip_when": "要 5 级 D 的 1 费三星阵容"},
    "sources": [{"url": "https://...", "read": "2026-12-01", "claim": "页面原话的一句概括"}],
},
```

   - `kinds` / `comp.mode` / `play.tempo` 只能用上面的词表，生成器遇到词表外的值直接报错；`favours` 写弈子 id（`data/sets/19/setdata.json` → `champions`）。
   - 一个海克斯只要描述就够（例如纯给金币），也要写 `play`：节奏、适合什么阵容、什么时候拿；`sources` 写 `[{"url": null, "read": "日期", "claim": "按描述：..."}]`，并在 `claim` 里说明没有找到网上资料。
   - 每批合并后跑一次 `tools\augment_plays.py`（重新生成 JSON）和 `tests\test_augplay.py`。

## 运行时：哪个海克斯给了哪个弈子

`augplay.augment_units` / `augplay.UnitTracker`，规则见 `cloudpeak/augplay.py` 开头。一句话：候选池（费用 + 坦克与否）→ 拿到的纹章的羁绊 → 棋盘上买的个数凑不出的星级（选之前那一回合的棋盘已经有的不算）→ 客户端日志的购买 / 升星语音；只剩一个才认定。金色星光秀的心之钢纹章在 1 费非坦克里只对应凯隐，舞者（凯隐 / 卡特琳娜）、迅击鼓手（芸阿娜 / 吉格斯）、法师（吉格斯 / 佐伊）要靠棋盘或日志再分。

## 还没查的海克斯

共 269 个（按主类排列，每批约 30 个即可分给一个代理）。

| # | id | 名字 | 阶 | 主类 | 出现轮次 |
|---|---|---|---|---|---|
| 1 | `DA_18_FOURcing` | 四之力 | 黄金 | unit_random | 3-2 |
| 2 | `DA_BirthdayReunion` | 生日聚会 | 黄金 | unit_random | 2-1 |
| 3 | `DA_BoosterBox` | 强化宝盒 | 棱彩 | unit_random | 2-1 |
| 4 | `DA_BoosterPack` | 扩展包 | 黄金 | unit_random | 2-1 |
| 5 | `DA_BoosterPackPlus` | 扩展包+ | 黄金 | unit_random | 3-2 |
| 6 | `DA_BoosterPackPlusPlus` | 扩展包++ | 黄金 | unit_random | 4-2 |
| 7 | `DA_ChampDelivery` | 弈子配送 | 白银 | unit_random | 2-1 |
| 8 | `DA_ChampDeliveryPlus` | 弈子配送+ | 白银 | unit_random | 3-2 |
| 9 | `DA_ChampDeliveryPlusPlus` | 弈子配送++ | 白银 | unit_random | 4-2 |
| 10 | `DA_ChampionAirdrop` | 弈子空投 | 黄金 | unit_random | 2-1 |
| 11 | `DA_ClutteredMind` | 纷乱头脑 | 黄金 | unit_random | 2-1 |
| 12 | `DA_CognitiveOverload` | 认知过载 | 黄金 | unit_random | 3-2 |
| 13 | `DA_DuoQueue` | 双排 | 黄金 | unit_random | 4-2 |
| 14 | `DA_FourFourTime` | 四分之四拍 | 白银 | unit_random | 3-2 |
| 15 | `DA_FutureFocused` | 高瞻远瞩 | 白银 | unit_random | 2-1 |
| 16 | `DA_GildedSteel` | 镀金钢铁 | 黄金 | unit_random | 4-2 |
| 17 | `DA_GoodFOURtune` | 四喜临门 | 黄金 | unit_random | 4-2 |
| 18 | `DA_KickStart` | 博弈开启 | 白银 | unit_random | 2-1 |
| 19 | `DA_LuxurySubscription` | 奢侈品订购 | 棱彩 | unit_random | 3-2 |
| 20 | `DA_MissedConnections` | 别再错过 | 白银 | unit_random | 3-2 / 4-2 |
| 21 | `DA_OneTwoFive` | 一，二，五！ | 白银 | unit_random | 4-2 |
| 22 | `DA_OneTwosThree` | 一二二三 | 白银 | unit_random | 2-1 |
| 23 | `DA_PandorasBench` | 潘朵拉的备战席 | 白银 | unit_random | 2-1 / 3-2 |
| 24 | `DA_ReunionShowI` | 重聚演出 | 白银 | unit_random | 3-2 |
| 25 | `DA_ReunionShowII` | 重聚演出 II | 黄金 | unit_random | 3-2 |
| 26 | `DA_SliceOfLife` | 人生切片 | 白银 | unit_random | 2-1 |
| 27 | `DA_ThreeFourTime` | 四分之三拍 | 白银 | unit_random | 2-1 |
| 28 | `DA_ThreeStepsAhead` | 武者之心，灭而后生 | 棱彩 | unit_random | 4-2 |
| 29 | `DA_Warpath` | 征战之路 | 黄金 | unit_random | 2-1 |
| 30 | `DA_BirthdayPresent` | 生日礼物 | 棱彩 | unit_stream | 2-1 |
| 31 | `DA_CaretakersAlly` | 游神的盟友 | 白银 | unit_stream | 2-1 |
| 32 | `DA_Cloning` | 克隆 | 棱彩 | unit_stream | 2-1 |
| 33 | `DA_Pilfer` | 挖角 | 黄金 | unit_stream | 3-2 |
| 34 | `DA_CursedCrown` | 诅咒冠冕 | 棱彩 | board_change | 2-1 / 3-2 |
| 35 | `DA_Dummify` | 假人化 | 白银 | board_change | 3-2 |
| 36 | `DA_Expedition` | 远征 | 白银 | board_change | 2-1 |
| 37 | `DA_PandorasBox` | 潘朵拉的盒子 | 棱彩 | board_change | 3-2 |
| 38 | `DA_Recombobulator` | 变形重组器 | 白银 | board_change | 3-2 |
| 39 | `DA_SoloLeveling` | 独自升级 | 黄金 | board_change | 2-1 |
| 40 | `DA_DuplicatorDeal` | 盗宗逆徒 | 棱彩 | duplicator | 4-2 |
| 41 | `DA_HeroicGrabBag` | 英勇福袋 | 黄金 | duplicator | 2-1 |
| 42 | `DA_HeroicGrabBagPlus` | 英勇福袋+ | 黄金 | duplicator | 3-2 |
| 43 | `DA_HeroicGrabBagPlusPlus` | 英勇福袋++ | 黄金 | duplicator | 4-2 |
| 44 | `DA_OneBuffTwoBuff` | 1个霸符，2个霸符 | 棱彩 | duplicator | 3-2 / 4-2 |
| 45 | `DA_TeamBuilding` | 团队建设 | 白银 | duplicator | 2-1 / 3-2 |
| 46 | `DA_GoldDestiny` | 黄金命运 | 黄金 | random_augment | 2-1 |
| 47 | `DA_GoldDestinyPlus` | 黄金命运+ | 黄金 | random_augment | 3-2 |
| 48 | `DA_PrismaticDestiny` | 棱彩命运 | 棱彩 | random_augment | 2-1 |
| 49 | `DA_PrismaticDestinyPlus` | 棱彩命运+ | 棱彩 | random_augment | 3-2 |
| 50 | `DA_SilverDestiny` | 白银命运 | 白银 | random_augment | 2-1 |
| 51 | `DA_SilverDestinyPlus` | 白银命运+ | 白银 | random_augment | 3-2 |
| 52 | `DA_SilverDestinyPlusPlus` | 白银命运++ | 白银 | random_augment | 4-2 |
| 53 | `DA_VIPAccess` | 蒙上你的眼 | 白银 | random_augment | 2-1 |
| 54 | `DA_VIPAccessII` | 盲盒 II | 黄金 | random_augment | 2-1 |
| 55 | `DA_VIPAccessIIPlus` | 盲盒 II | 黄金 | random_augment | 3-2 |
| 56 | `DA_VIPAccessPlus` | 盲盒 | 白银 | random_augment | 3-2 |
| 57 | `DA_VIPAccessPlusPlus` | 盲盒 | 白银 | random_augment | 4-2 |
| 58 | `DA_CookingPot` | 金色炊具 | 黄金 | spatula | 2-1 |
| 59 | `DA_Royalties` | 版税 | 棱彩 | spatula | 4-2 |
| 60 | `DA_SalvageBin` | 打捞桶 | 黄金 | spatula | 2-1 |
| 61 | `DA_SalvageBinPlus` | 打捞桶+ | 黄金 | spatula | 3-2 / 4-2 |
| 62 | `DA_URF` | 厨神阿福 | 黄金 | spatula | 2-1 / 3-2 / 4-2 |
| 63 | `DA_UrfsGrabBag` | 阿福的百宝袋 | 棱彩 | spatula | 3-2 / 4-2 |
| 64 | `DA_19_AimHigh` | 志存高远 | 黄金 | unlock | 4-2 |
| 65 | `DA_19_RareCollection` | 稀有珍藏 | 黄金 | unlock | 3-2 / 4-2 |
| 66 | `DA_AllThatShimmers` | 闪若金鳞 | 黄金 | items_artifact | 2-1 |
| 67 | `DA_AllThatShimmers+` | 闪若金鳞+ | 黄金 | items_artifact | 3-2 |
| 68 | `DA_ChaliceOfPowerAugment` | 能量圣杯 | 黄金 | items_artifact | 3-2 / 4-2 |
| 69 | `DA_ExclusiveCustomization` | 专属定制 | 黄金 | items_artifact | 3-2 / 4-2 |
| 70 | `DA_ForgedInStrength` | 神力天铸 | 棱彩 | items_artifact | 2-1 |
| 71 | `DA_GoldenGamble` | 黄金赌约 | 棱彩 | items_artifact | 2-1 |
| 72 | `DA_GoldenGamblePlus` | 黄金赌约+ | 棱彩 | items_artifact | 3-2 |
| 73 | `DA_GoldenGamblePlusPlus` | 黄金赌约++ | 棱彩 | items_artifact | 4-2 |
| 74 | `DA_InfinityProtection` | 三相庇护 | 黄金 | items_artifact | 2-1 |
| 75 | `DA_LatentForge` | 休眠锻炉 | 白银 | items_artifact | 2-1 |
| 76 | `DA_LivingForge` | 活体锻炉 | 棱彩 | items_artifact | 2-1 |
| 77 | `DA_NestingAnvils` | 锻造器套娃 | 棱彩 | items_artifact | 3-2 |
| 78 | `DA_NestingAnvilsPlus` | 锻造器套娃+ | 棱彩 | items_artifact | 4-2 |
| 79 | `DA_PandorasItemsIII` | 潘朵拉的装备 III | 棱彩 | items_artifact | 2-1 / 3-2 |
| 80 | `DA_PortableForge` | 便携锻炉 | 黄金 | items_artifact | 2-1 / 3-2 / 4-2 |
| 81 | `DA_RadiantRascal` | 光明无赖 | 棱彩 | items_artifact | 3-2 / 4-2 |
| 82 | `DA_RadiantRelic` | 光明圣物 | 棱彩 | items_artifact | 2-1 / 3-2 / 4-2 |
| 83 | `DA_RanduinsOmenAugment` | 兰顿之兆 | 黄金 | items_artifact | 3-2 / 4-2 |
| 84 | `DA_ShimmerscaleEssence` | 金鳞精萃 | 棱彩 | items_artifact | 2-1 |
| 85 | `DA_SweetTreats` | 甜点 | 棱彩 | items_artifact | 3-2 / 4-2 |
| 86 | `DA_TheGoldenDragon` | 金霖龙 | 黄金 | items_artifact | 3-2 |
| 87 | `DA_ZZRotAugment` | 兹若特传送门 | 黄金 | items_artifact | 2-1 / 3-2 / 4-2 |
| 88 | `DA_ZekesHeraldAugment` | 基克的先驱 | 黄金 | items_artifact | 3-2 / 4-2 |
| 89 | `DA_ArmedAndGenerous` | 悬枪济世 | 黄金 | items_completed | 2-1 / 3-2 / 4-2 |
| 90 | `DA_ArmorStand` | 盔甲架 | 黄金 | items_completed | 2-1 / 3-2 |
| 91 | `DA_BandOfThieves` | 窃贼帮派 | 白银 | items_completed | 2-1 / 3-2 / 4-2 |
| 92 | `DA_BandOfThievesII` | 窃贼帮派 II | 棱彩 | items_completed | 2-1 |
| 93 | `DA_BandOfThievesIIPlus` | 窃贼帮派 II+ | 棱彩 | items_completed | 3-2 |
| 94 | `DA_BandOfThievesIIPlusPlus` | 窃贼帮派 II++ | 棱彩 | items_completed | 4-2 |
| 95 | `DA_BeltSmith1` | 带之工匠 | 白银 | items_completed | 4-2 |
| 96 | `DA_BeltSmith2` | 带之工匠 II | 黄金 | items_completed | 4-2 |
| 97 | `DA_CaretakersFavor` | 游神的眷顾 | 黄金 | items_completed | 2-1 |
| 98 | `DA_ComponentBuffet` | 基础装备自助餐 | 白银 | items_completed | — |
| 99 | `DA_CraftedCrafting` | 精心打造 | 白银 | items_completed | 2-1 |
| 100 | `DA_DeadlierBlades` | 更要命的战刃 | 棱彩 | items_completed | 2-1 |
| 101 | `DA_DeadlierCaps` | 更要命的帽子 | 棱彩 | items_completed | 2-1 |
| 102 | `DA_HeartOfSteel` | 心之钢 | 黄金 | items_completed | 2-1 |
| 103 | `DA_IronAssets` | 黑铁资产 | 白银 | items_completed | 2-1 |
| 104 | `DA_ItemGrabBag` | 装备百宝袋 | 白银 | items_completed | 2-1 |
| 105 | `DA_LuckyGloves` | 幸运手套 | 棱彩 | items_completed | 2-1 |
| 106 | `DA_LuckyGlovesPlus` | 幸运手套+ | 棱彩 | items_completed | 3-2 / 4-2 |
| 107 | `DA_PromisedProtection` | 承诺之护 | 黄金 | items_completed | 2-1 / 3-2 |
| 108 | `DA_Retribution` | 正义报复 | 棱彩 | items_completed | 3-2 / 4-2 |
| 109 | `DA_SeraphimsStaff` | 炽天使之拥 | 黄金 | items_completed | 2-1 / 3-2 |
| 110 | `DA_SoloPlate` | 单身板甲 | 黄金 | items_completed | 2-1 / 3-2 |
| 111 | `DA_SpeedyDoubleKill` | 一波带走俩 | 黄金 | items_completed | 2-1 |
| 112 | `DA_SpiritOfRedemption` | 救赎盔甲 | 黄金 | items_completed | 2-1 / 3-2 |
| 113 | `DA_StaffSmith1` | 杖之工匠 | 白银 | items_completed | 4-2 |
| 114 | `DA_Staffsmith` | 杖之工匠 II | 黄金 | items_completed | 4-2 |
| 115 | `DA_SwordSmith1` | 剑之工匠 | 白银 | items_completed | 4-2 |
| 116 | `DA_Swordsmith` | 剑之工匠 II | 黄金 | items_completed | 4-2 |
| 117 | `DA_WorldTour` | 世界巡演 | 白银 | items_completed | 2-1 |
| 118 | `DA_BackupBows` | 战时补给：反曲之弓 | 白银 | items_component | 2-1 |
| 119 | `DA_BeltOverflow` | 腰带溢流 | 棱彩 | items_component | 3-2 / 4-2 |
| 120 | `DA_BigGrabBag` | 大百宝袋 | 黄金 | items_component | 3-2 / 4-2 |
| 121 | `DA_BuriedTreasuresIII` | 珍藏财宝 III | 棱彩 | items_component | 2-1 |
| 122 | `DA_CarveAPath` | 战时补给：暴风大剑 | 白银 | items_component | 2-1 |
| 123 | `DA_CasterApprentice` | 法师学徒 | 白银 | items_component | 3-2 |
| 124 | `DA_ComponentQuest` | 基础装备大冒险 | 棱彩 | items_component | 2-1 |
| 125 | `DA_CryMeARiver` | 泪流成河 | 黄金 | items_component | 2-1 / 3-2 |
| 126 | `DA_CyberneticImplants_Gold` | 源计划植入 | 黄金 | items_component | 3-2 / 4-2 |
| 127 | `DA_CyberneticUplink_Gold` | 源计划上行链路 | 黄金 | items_component | 3-2 / 4-2 |
| 128 | `DA_ExtraBuckles` | 战时补给：巨人腰带 | 白银 | items_component | 2-1 |
| 129 | `DA_FighterApprentice` | 战士学徒 | 白银 | items_component | 3-2 |
| 130 | `DA_FlowingTears` | 战时补给：女神之泪 | 白银 | items_component | 2-1 |
| 131 | `DA_MarksmanApprentice` | 射手学徒 | 白银 | items_component | 3-2 |
| 132 | `DA_Min_Max` | 可大可小 | 棱彩 | items_component | 3-2 |
| 133 | `DA_PandorasItemsI` | 潘朵拉的装备 | 白银 | items_component | 2-1 / 3-2 / 4-2 |
| 134 | `DA_PandorasItemsIIMinus` | 潘朵拉的装备 II | 黄金 | items_component | 2-1 |
| 135 | `DA_PandorasItemsIIPlus` | 潘朵拉的装备 II+ | 黄金 | items_component | 3-2 |
| 136 | `DA_PandorasItemsIIPlusPlus` | 潘朵拉的装备 II++ | 黄金 | items_component | 4-2 |
| 137 | `DA_Pinata` | 皮纳塔 | 黄金 | items_component | 2-1 / 3-2 |
| 138 | `DA_Replication` | 反响 | 黄金 | items_component | 2-1 / 3-2 |
| 139 | `DA_SmallGrabBag` | 小小福袋 | 白银 | items_component | 3-2 / 4-2 |
| 140 | `DA_SwordOverflow` | 大剑溢流 | 棱彩 | items_component | 3-2 / 4-2 |
| 141 | `DA_TankApprentice` | 坦克学徒 | 白银 | items_component | 3-2 |
| 142 | `DA_ThatsThatEspresso` | 浓缩咖啡 | 黄金 | items_component | 2-1 / 3-2 / 4-2 |
| 143 | `DA_WandOverflow` | 法杖溢流 | 棱彩 | items_component | 3-2 / 4-2 |
| 144 | `DA_WovenMagic` | 纺织魔法 | 黄金 | items_component | 2-1 |
| 145 | `DA_BundleOShrooms` | 蘑菇大礼包 | 白银 | xp | 2-1 |
| 146 | `DA_ClearMind` | 清晰头脑 | 黄金 | xp | 2-1 |
| 147 | `DA_CognitiveTax` | 认知税 | 白银 | xp | 2-1 |
| 148 | `DA_CognitiveTaxPlus` | 认知税+ | 白银 | xp | 3-2 |
| 149 | `DA_Epoch` | 新纪元 | 黄金 | xp | 2-1 |
| 150 | `DA_EpochPlus` | 新纪元+ | 黄金 | xp | 3-2 |
| 151 | `DA_ExplosiveGrowth` | 爆炸式增长 | 黄金 | xp | 3-2 |
| 152 | `DA_ExplosiveGrowthPlus` | 爆炸式增长+ | 黄金 | xp | 4-2 |
| 153 | `DA_GainGold` | 知识下载 II | 黄金 | xp | 4-2 |
| 154 | `DA_GoingLong` | 遥遥领先 | 棱彩 | xp | 2-1 |
| 155 | `DA_KnowledgeDownload` | 知识下载 | 白银 | xp | 4-2 |
| 156 | `DA_LateGameScaling` | 后期收益 | 黄金 | xp | 2-1 |
| 157 | `DA_LevelUp` | 升级咯！ | 棱彩 | xp | 2-1 |
| 158 | `DA_PatientStudy` | 耐心学习 | 黄金 | xp | 2-1 |
| 159 | `DA_SilverSpoon` | 银汤匙 | 白银 | xp | 2-1 |
| 160 | `DA_Slammin` | 物尽其用 | 黄金 | xp | 2-1 |
| 161 | `DA_SlamminPlus` | 物尽其用+ | 黄金 | xp | 3-2 |
| 162 | `DA_TimeSkip` | 时间跳跃 | 黄金 | xp | 2-1 |
| 163 | `DA_UpwardMobility` | 上进心 | 棱彩 | xp | 2-1 |
| 164 | `DA_CalculatedLoss` | 存心失利 | 黄金 | reroll | 2-1 |
| 165 | `DA_CommerceCore` | 贸易中心 | 棱彩 | reroll | 4-2 |
| 166 | `DA_DoubleTrouble` | 好事成双 | 黄金 | reroll | 2-1 / 3-2 |
| 167 | `DA_EpicRolldown` | 8级D干的传说 | 黄金 | reroll | 3-2 |
| 168 | `DA_InvestedPlus` | 投资+ | 棱彩 | reroll | 3-2 |
| 169 | `DA_InvestedPlusPlus` | 投资++ | 棱彩 | reroll | 4-2 |
| 170 | `DA_MaxBuild` | 顶尖构筑 | 黄金 | reroll | 4-2 |
| 171 | `DA_PatienceIsAVirtue` | 耐心是一种美德 | 白银 | reroll | 2-1 |
| 172 | `DA_PrismaticTicket` | 棱彩门票 | 棱彩 | reroll | 2-1 / 3-2 |
| 173 | `DA_RollingForDays` | D个痛快！ | 白银 | reroll | 3-2 / 4-2 |
| 174 | `DA_ShoppingSpree` | 大买特买 | 棱彩 | reroll | 2-1 |
| 175 | `DA_Steamroll` | 跟上节奏 | 白银 | reroll | 2-1 |
| 176 | `DA_TradeSector` | DD街区 | 黄金 | reroll | 2-1 |
| 177 | `DA_TradeSectorPlus` | DD街区+ | 黄金 | reroll | 3-2 |
| 178 | `DA_19_PyramidScheme` | 金字塔骗局 | 棱彩 | econ | 4-2 |
| 179 | `DA_AdvancedLoan` | 高级贷款 | 黄金 | econ | 2-1 |
| 180 | `DA_AdvancedLoanPlus` | 高级贷款+ | 黄金 | econ | 3-2 |
| 181 | `DA_AugmentedPower` | 强化之能量 | 白银 | econ | 3-2 |
| 182 | `DA_BonusGift` | 意外之礼 | 黄金 | econ | 2-1 |
| 183 | `DA_BonusGiftPlus` | 意外之礼+ | 黄金 | econ | 3-2 |
| 184 | `DA_CallToChaos` | 混沌召唤 | 棱彩 | econ | 4-2 |
| 185 | `DA_CalledShot` | 进攻宣告 | 白银 | econ | 2-1 |
| 186 | `DA_CapitalGainsI` | 资本利得 | 白银 | econ | 2-1 |
| 187 | `DA_CapitalGainsII` | 资本利得 II | 黄金 | econ | 2-1 |
| 188 | `DA_CheatCode` | 作弊码 | 白银 | econ | 2-1 |
| 189 | `DA_CheatCodeGold` | 作弊代码II | 黄金 | econ | 2-1 |
| 190 | `DA_CheatCodePrismatic` | 作弊码 III | 棱彩 | econ | 2-1 |
| 191 | `DA_CritQuintessence` | 暴击符文+ | 白银 | econ | 3-2 |
| 192 | `DA_ExpectedUnexpectedness` | 意料之中的意外 | 棱彩 | econ | 2-1 |
| 193 | `DA_FeelingLucky` | 手气不错+ | 白银 | econ | 4-2 |
| 194 | `DA_GoldenEgg` | 金蛋 | 棱彩 | econ | 4-2 |
| 195 | `DA_GoodForSomethingI` | 有用之材 | 白银 | econ | 2-1 |
| 196 | `DA_HardBargain` | 砍价高手 | 黄金 | econ | 2-1 |
| 197 | `DA_HedgeFund` | 对冲基金 | 棱彩 | econ | 2-1 |
| 198 | `DA_Hustler` | 花到上头 | 黄金 | econ | 2-1 |
| 199 | `DA_InvestmentStrategy` | 投资策略 II | 棱彩 | econ | 2-1 |
| 200 | `DA_InvestmentStrategyI` | 投资策略 | 黄金 | econ | 2-1 |
| 201 | `DA_ItsMeBaby` | 是我，宝贝！ | 黄金 | econ | 3-2 / 4-2 |
| 202 | `DA_Kingslayer` | 弑君突刺 | 白银 | econ | 2-1 / 3-2 |
| 203 | `DA_LateGameSpecialist` | 后期专家 | 白银 | econ | 3-2 |
| 204 | `DA_LoadedDice` | 灌铅骰子 | 白银 | econ | 2-1 |
| 205 | `DA_MagicRoll` | 魔法投掷 | 黄金 | econ | 3-2 |
| 206 | `DA_MaliciousMonetization` | 恶意货币化 | 黄金 | econ | 4-2 |
| 207 | `DA_MoneyHungryPlus` | 贪财+ | 黄金 | econ | 3-2 |
| 208 | `DA_MoneyHungry_NotBroken` | 贪财 | 黄金 | econ | 2-1 |
| 209 | `DA_MoneyMonsoon` | 摇钱树 | 棱彩 | econ | 4-2 |
| 210 | `DA_QuickStreaks` | 连败连胜才能连鸡 | 白银 | econ | 2-1 |
| 211 | `DA_SlightlyMagicRoll` | 轻量魔法投掷 | 白银 | econ | 2-1 |
| 212 | `DA_YoungAndWildAndFree` | 不拘一格 | 白银 | econ | 2-1 |
| 213 | `DA_BoxingLessons` | 拳击课程 | 白银 | positioning | 3-2 / 4-2 |
| 214 | `DA_FindYourCenter` | C位的觉悟 | 白银 | positioning | 3-2 / 4-2 |
| 215 | `DA_GlassCannon_Gold` | 玻璃大炮 II | 黄金 | positioning | 3-2 / 4-2 |
| 216 | `DA_GlassCannon_Silver` | 玻璃大炮 | 白银 | positioning | 3-2 / 4-2 |
| 217 | `DA_GroupHugI` | 拥抱 | 白银 | positioning | 3-2 / 4-2 |
| 218 | `DA_GroupHugII` | 拥抱 II | 黄金 | positioning | 3-2 / 4-2 |
| 219 | `DA_HoldTheLine` | 坚守防线 | 棱彩 | positioning | 3-2 / 4-2 |
| 220 | `DA_ArcaneViktory` | 双城赢家 | 黄金 | combat | 3-2 / 4-2 |
| 221 | `DA_Ascension` | 飞升 | 黄金 | combat | 3-2 / 4-2 |
| 222 | `DA_BaronsLair` | 男爵幻域 | 棱彩 | combat | 3-2 / 4-2 |
| 223 | `DA_BattleOfTheBands` | 乐队之战 | 黄金 | combat | 3-2 / 4-2 |
| 224 | `DA_BodyguardTraining` | 利落保镖 | 黄金 | combat | 2-1 |
| 225 | `DA_BronzeForLifeI` | 终身黄铜 | 黄金 | combat | 3-2 / 4-2 |
| 226 | `DA_BronzeForLifeII` | 终身黄铜 II | 棱彩 | combat | 3-2 / 4-2 |
| 227 | `DA_CelestialBlessingI` | 星界赐福 | 白银 | combat | 3-2 / 4-2 |
| 228 | `DA_CelestialBlessingII` | 星界赐福 II | 黄金 | combat | 3-2 / 4-2 |
| 229 | `DA_CelestialBlessingIII` | 星界赐福 III | 棱彩 | combat | 3-2 / 4-2 |
| 230 | `DA_ChallengersGrace` | 挑战者的优雅 | 黄金 | combat | 3-2 / 4-2 |
| 231 | `DA_ClockworkAccelerator` | 发条增速器 | 黄金 | combat | 3-2 / 4-2 |
| 232 | `DA_ComebackStory` | 绝境反击 | 棱彩 | combat | 2-1 |
| 233 | `DA_Corrosion` | 腐蚀 | 白银 | combat | 3-2 / 4-2 |
| 234 | `DA_DangerousDuet` | 奇异二重奏 | 白银 | combat | 3-2 / 4-2 |
| 235 | `DA_DangerousDuetII` | 奇异二重奏 II | 黄金 | combat | 3-2 / 4-2 |
| 236 | `DA_DangerousDuetIII` | 奇异二重奏 III | 棱彩 | combat | 3-2 / 4-2 |
| 237 | `DA_EarlyLearnings` | 宝宝学院 | 黄金 | combat | 2-1 |
| 238 | `DA_ElectrochargeI` | 电火花 | 白银 | combat | 2-1 / 3-2 / 4-2 |
| 239 | `DA_ElectrochargeII` | 电火花 II | 黄金 | combat | 2-1 / 3-2 / 4-2 |
| 240 | `DA_FighterFlight` | 战斗机编队 | 白银 | combat | 3-2 / 4-2 |
| 241 | `DA_FighterFlightII` | 战斗机编队 II | 黄金 | combat | 3-2 / 4-2 |
| 242 | `DA_FocusedFire` | 集中火力 | 白银 | combat | 3-2 / 4-2 |
| 243 | `DA_GiantAndMighty` | 大而有力 | 棱彩 | combat | 3-2 / 4-2 |
| 244 | `DA_HealingOrbsI` | 治疗法球 | 白银 | combat | 3-2 / 4-2 |
| 245 | `DA_HealingOrbsII` | 治疗法球 II | 黄金 | combat | 3-2 / 4-2 |
| 246 | `DA_JeweledLotus_I` | 珠光莲花 | 黄金 | combat | 3-2 / 4-2 |
| 247 | `DA_JeweledLotus_II` | 珠光莲花 II | 棱彩 | combat | 3-2 / 4-2 |
| 248 | `DA_KnowYourEnemy` | 了解你的敌人 | 黄金 | combat | — |
| 249 | `DA_MadScience` | 科学狂人 | 棱彩 | combat | 3-2 / 4-2 |
| 250 | `DA_MakeshiftArmorI` | 应急护甲 | 白银 | combat | 3-2 |
| 251 | `DA_MakeshiftArmorII` | 应急护甲 II | 黄金 | combat | 3-2 |
| 252 | `DA_NoScoutNoPivot` | 不侦察，不变阵 | 黄金 | combat | 2-1 |
| 253 | `DA_Omelas` | 假人祭品 | 黄金 | combat | 2-1 / 3-2 / 4-2 |
| 254 | `DA_PartialAscension` | 部分飞升 | 白银 | combat | 3-2 / 4-2 |
| 255 | `DA_PlotArmor` | 应急护盾 | 黄金 | combat | 3-2 / 4-2 |
| 256 | `DA_SoulAwakening` | 灵魂唤醒 | 棱彩 | combat | 3-2 / 4-2 |
| 257 | `DA_StandUnited` | 联合作战 | 白银 | combat | 3-2 / 4-2 |
| 258 | `DA_StatsOnStats` | 属性叠属性 | 白银 | combat | 2-1 |
| 259 | `DA_StatsOnStatsII` | 属性叠属性 II | 黄金 | combat | 2-1 |
| 260 | `DA_SubmitToThePit` | 冲进舞池 | 黄金 | combat | 3-2 / 4-2 |
| 261 | `DA_TheDrop` | Drop | 白银 | combat | 3-2 / 4-2 |
| 262 | `DA_TheDropGold` | Drop II | 黄金 | combat | 3-2 / 4-2 |
| 263 | `DA_TheTower` | 高塔 | 白银 | combat | 2-1 / 3-2 / 4-2 |
| 264 | `DA_TonsOfStatsI` | 成吨的属性 | 黄金 | combat | 3-2 / 4-2 |
| 265 | `DA_TonsOfStatsII` | 成吨的属性！ | 棱彩 | combat | 3-2 / 4-2 |
| 266 | `DA_TwinGuardians` | 双子守护神 | 白银 | combat | 3-2 / 4-2 |
| 267 | `DA_VerticalityI` | 纵深 | 白银 | combat | 3-2 / 4-2 |
| 268 | `DA_VerticalityII` | 纵深 II | 黄金 | combat | 3-2 / 4-2 |
| 269 | `DA_VerticalityIII` | 纵深 III | 棱彩 | combat | 3-2 / 4-2 |
