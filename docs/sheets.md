# 手写笔记：`data/sheets/<赛季>/`

面板的海克斯评级和阵容表有两个来源，读的时候合在一起：

| 文件夹 | 是什么 | 谁写 | 在 git 里吗 |
|---|---|---|---|
| `data/ext/academy/<赛季>/` | 从 TFT Academy 导入的专家榜单 | `setup`、`sheets import`，面板开着时每 12 小时 | 不在 |
| `data/sheets/<赛季>/` | 你自己的笔记 | 只有你（`sheets init` 只在你要时写一份骨架） | 不在 |

两个文件夹里都是同样的两个文件：`augments.yaml`（每个海克斯一条笔记）和 `comps.yaml`（阵容列表）。合并的规则：

- 你的笔记里标 `source: user` 的条目永远优先，导入的榜单不会盖掉它。
- 其余条目（`source: draft`，或不写 `source`）遇到导入榜单里同一个 id 时，用榜单的。
- 只在你的笔记里有的条目照样显示。

刚装好的机器上 `data/sheets/` 是空的，面板只用导入的榜单。仓库不带任何榜单：导入的内容是 TFT Academy 的，只存在你自己的机器上。

## 开始写

```powershell
.venv\Scripts\python.exe -m cloudpeak sheets init      # 写一份骨架：这个赛季的每个海克斯一条，评级 ?
.venv\Scripts\python.exe -m cloudpeak sheets check     # 校验：id 对不对得上赛季数据
```

`sheets init` 只补缺的，已经写了的不动。改完存盘，开着的面板几秒内自己重读。

## 格式

评级是 `S`、`A`、`B`、`C`、`D` 或 `?`（没评）。海克斯和棋子的 id 用赛季数据里的（`sheets init` 写出的骨架里就是；下面例子里的 id 是编的，换成真的）。

`augments.yaml`：

```yaml
augments:
  DA_ExampleAugment:
    rating: A
    stages: {2-1: A, 3-2: B, 4-2: '?'}   # 每个三选一回合各一个评级，可省略
    summary: 一句话说它做什么
    tags: [经济]
    comps: [example_comp]                # 适合的阵容 id
    note: 前期拿到就转向
    source: user
```

`comps.yaml`：

```yaml
comps:
- id: example_comp
  name: 示例阵容
  tier: B
  style: 慢 D 三星
  difficulty: 2
  traits: [TFT19_ExampleTrait]
  units:
  - TFT19_ExampleUnitA
  - id: TFT19_ExampleUnitB
    role: 主C
    items: [TFT_Item_ExampleItem]
    star: 3
  early: [TFT19_ExampleUnitA]
  augments: [DA_ExampleAugment]
  tempo: 6 级慢 D 到 50 金以上
  when: 前两个商店有两张 ExampleUnitB
  notes: 自己的备注
  source: user
```

每一项都可以省略，只有阵容的 `id` 必须有。文件写错（YAML 解析不了、类型不对）时面板沿用上一版能读的，控制台和 `doctor` 会说哪个文件哪一项。
