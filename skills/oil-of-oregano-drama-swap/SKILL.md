---
name: 电视剧-resilia牛至油换NutriSecret牛至油
description: 电视剧-resilia牛至油换NutriSecret牛至油（原 Oil of Oregano-drama-swap，Antigravity 原生看听版，默认零外部 Gemini 调用）：将竞品牛至油/黑种草籽油（如 Resilia）竖屏戏剧短视频广告换成 NutriSecret® Oil of Oregano（4合1软胶囊，300 Softgels，8,500 mg Equivalent）成片。完整沿用 lymphloop-drama-swap 工作链路；全链路（首生与穿帮补做）统一走 100x 渠道 `100x-seedance-2.0`（`standard` / `720P` / `9:16`），不再使用 `minimax-h3`；因竞品与我方同为自立袋+软胶囊形态，首生与穿帮补做均默认采用原视频参考生（`--mode reference`，严禁改走人物卡兜底，保留原片人物样貌、机位、光影与音色）；未改词替换段默认保留原片无损人声音轨，仅改词句做局部音频嫁接，彻底杜绝生成对话重叠与杂音；保留重合成分（含 Carvacrol、Oregano Oil、Ethiopian Black Seed Oil）与常规促销/贴纸话术（70% OFF、30-DAY MONEY-BACK GUARANTEE、LINK BELOW），4 音节精准替换品牌名 Resilia → NutriSecret；纯吞服金琥珀软胶囊且无竞品包装镜头直接保留原片；自立袋镜头严格挂无手正反面拼接图 + 实拍真手持袋比例图，并逐镜以镜头内人脸/手掌/实物作偏小巧袋身尺寸锚点；字幕嫁接 `oil-of-oregano-song-swap` 像素级原样补字幕方案（自动像素拟合原片字体/字号/描边/阴影/逐词高亮色块与精准位置，按改词后文本重画，无原字幕镜头不画）；漂浮水印默认盖 `NUTRISECRET`；每批任务终审后必须交付单页三栏 Range HTTP 批量审片看板（`compare_board.py --runs ... --serve`，无首页跳转，左侧批量视频导览 + 顶部实时词级改词对照条 + 右侧跟随播放自动跳转与逐段意见输入框 + 一键复制全部意见）。触发词：电视剧-resilia牛至油换NutriSecret牛至油、Oil of Oregano-drama-swap、Resilia 牛至油戏剧换品、牛至油电视剧换品。
---

# 电视剧-resilia牛至油换NutriSecret牛至油（Antigravity 原生看听 + 全链路 100x Seedance 2.0 原视频参考生版）

本插件沿用 `lymphloop-drama-swap` 的全链路架构，专为 **NutriSecret® Oil of Oregano（4合1牛至油黑种草籽油橄榄叶生姜软胶囊，300 Softgels）** 定制：
- **默认零外部 Gemini 模式**（`scripts/agent_native.py`）：当前 Agent 直接用 `read_file` 原声视听看 `.mp4` 视频与听音轨，配合本地 `faster-whisper`、LaMa 去字幕、Apple Vision / RapidOCR 与比例量尺完成全链路。
- **全链路统一模型与参考模式**：**首生与所有穿帮单镜补做均统一固定使用 100x `100x-seedance-2.0`（`standard` / `720P` / `9:16`）与原视频参考生模式（`--mode reference`，`@视频1`）**——**不再使用 `100x-minimax-h3`，不再使用人物卡模式（`cards.py` / `--mode cards`）兜底**，确保竞品与我方同形态（自立袋 + 软胶囊）换品时人物样貌、机位构图、光影与声音高度还原原片。
- **杜绝对话音频重叠与机械音（原音轨保真 + 改词局部嫁接）**：
  - `100x-seedance-2.0` 原视频参考生对 `@视频1` 口型严格 `0ms` 帧对齐，但模型重编码音轨易引入背景叠音、轻笑/杂音或拼缝重音。
  - **未改词的替换段**（`rewrites` 为空）：`swap.py select` 默认自动使用 **`--sound source`**，直接挂回原片干净无损人声，彻底杜绝音频重叠与音色失真。
  - **含改词的替换段**（如 `Resilia → NutriSecret`）：`swap.py select` 默认自动使用 **`--sound graft`**，仅在消音改词窗口内接入 Seedance 新口播（30ms 余弦平滑交叉淡入淡出），其余所有未改台词全部保留原片原声！
- **像素级原样补字幕（嫁接自 `音乐剧-resilia牛至油换NutriSecret牛至油`）**：
  - 废除旧版易花边/丢词的像素抠图复制（`caption_matte.py`）和 Whisper 盲猜换行重画（`caption_burn.py`）。
  - 改为 `scripts/caption_render.py`：直接读取原片替换区间的逐帧字幕时间轴与像素，自动拟合原片真实字体/字重/字号/黑色描边/柔影/高亮色块颜色与圆角边距，精确识别每一帧任意位置的当前高亮词（不仅限于行尾），按改词规则替换为新词（大小写与标点严格对齐）后全新高清重画；原片无字幕的镜头（如纯贴纸片尾）严格不画假字幕。
- **独立插件副本**：与 `lymphloop-drama-swap`、`mocktale-drama-swap` 完全隔离，互不修改。

> **核心规范文档**：对白/旁白/成分/促销与偏小袋身人脸参照规范见 [oregano-copy-rules.md](references/oregano-copy-rules.md)；完整规则与步骤延续 [rules-now.md](references/rules-now.md)、[workflow.md](references/workflow.md)、[controlled-edit.md](references/controlled-edit.md)、[detection.md](references/detection.md)。

---

## NutriSecret Oil of Oregano 固定产品事实、参考图与动作铁律

1. **产品外观与真实偏小体量**：
   - **品牌与品名**：`NutriSecret®` `OIL OF OREGANO` `+ BLACK SEED OIL`（绿标签 `OLIVE LEAF`、橙标签 `GINGER`，`4-IN-1 BOTANICAL FORMULA`，`8,500 mg EQUIVALENT** PER SERVING`，`300 SOFTGELS | DIETARY SUPPLEMENT`）。
   - **自立袋外观**：深橄榄绿双侧边 + 弧形米白中间竖条正面；背面整体深橄榄绿底，左侧白框 `Supplement Facts`（含 `20:1 extract` / `10:1 extract` 与 `NON-GMO / GLUTEN FREE / THIRD-PARTY TESTED / GMP` 4 徽章），右侧 `Why NutriSecret Oil of Oregano?` 与右下白色条码框。
   - **真实偏小比例（基于实物与人脸实拍对照）**：**袋身整体实际感受偏小巧紧凑**，不是大号蛋白粉袋——袋身**总高度明显短于成年人整张脸**（大致相当于从额头发际线到嘴唇/上唇的长度，约成年人伸直手掌从腕纹到中指尖的长度）；**袋宽略窄于成年人双颊人脸宽度**（约人脸宽的五分之四、略宽于单个成人手掌宽度），立面端正略呈竖长方（高宽比约 `1.32`）。
   - **内部剂型**：半透明**金琥珀色椭圆形软胶囊**（`Softgels`），每日 2 粒（150 份/袋）。
2. **注册产品参考图铁律（`assets/product/profile.json`）**：
   - **自立袋镜头固定挂两张核心图**：
     - **`@图片1` `pouch_views`**（`assets/product/pouch-views.jpg`）：**无手正面 + 背面拼接图**，无任何手部遮挡，锁定完整正反面印刷文字与图案（提示词必须写明“不采用左右并排双图版式和灰色背景，画面里只有 1 袋”）。
     - **`@图片2` `pouch_scale`**（`assets/product/pouch-scale.jpg`）：**实拍真手持正反面比例图**（纯浅灰底），锁定偏小巧的紧凑袋身相对成年人真手的比例、哑光软袋微弧质感与自然手指接触阴影（同样写明“不采用左右双图版式、图中的手与灰底”）。
   - **掌心两粒软胶囊参考图**：`softgels_handheld`（`assets/product/softgels-handheld.jpg`），用于袋口倒出 2 粒琥珀软胶囊或掌心托 2 粒的特写镜补充参考。
   - **手机商品页**：`phone_page`（`assets/product/landing-page-phone.jpg`，NutriSecret Shop 详情页）。
   - **成分表特写**：`supplement_facts`（`assets/product/supplement-facts.jpg`）。
3. **每镜大小参照与空间光影铁律（沿用 `lymphloop-drama-swap` 参照物法则）**：
   - **每镜必写 `大小参照：`**（严禁厘米数、严禁拿被移除的竞品袋作参照）：画面里有人脸就**先拿人脸作参照**（“自立袋高度比画面中人物的整张脸略短一截、大约从额头到嘴唇高度，宽度略窄于人物脸宽”），再补充离产品最近的实际物体（手指握持开合幅度、手掌宽窄、桌面水杯/手机/纸箱/台面宽度），防止模型把袋子画得忽大忽小或拉大成巨型粉袋。
   - **正反面严格对应**：翻看背面或正反打切换时，明确指定哪一镜露**正面**（`@图片1` 左图）、哪一镜露**背面**（`@图片1` 右图）。
   - **区分旧杂牌与竞品**：剧情前段主角吃过无效的普通橙色药瓶/杂牌白瓶属于剧情道具（**严禁误换**）；只替换目标竞品（如 Resilia）自立袋、屏内竞品袋与前景虚焦边缘露出的竞品袋。
4. **对白、旁白、成分与促销保留原则**（详见 [oregano-copy-rules.md](references/oregano-copy-rules.md)）：
   - **品牌名 4 音节精准对齐**：`Resilia`（4 音节）→ `NutriSecret`（4 音节），唇形与节奏天然严丝合缝。
   - **成分与产地保留**：`Carvacrol`、`Oregano Oil`、`Black Seed Oil`、`Ethiopian Black Seed Oil`（用户确认**不用改**）、`Thymoquinone`、`Olive Leaf`、`Ginger` 全部合法保留。
   - **剂型与服用量零冲突**：`two softgels every morning` 及纯吞服金琥珀软胶囊（无竞品包装入镜）镜头**直接原片保留，不重生成**。
   - **促销与贴纸原样保留**：`70% OFF`、`30-DAY MONEY-BACK GUARANTEE`、`LINK BELOW` 等促销口播与视觉贴纸**原样保留**（若参考片去贴纸重生成了干净产品镜，后期按原样复刻补回贴纸）。
   - **漂浮水印**：如原片出现漂浮水印，默认盖白色 **`NUTRISECRET`**（无水印则 `watermark none`）。
5. **单页三栏批量审片看板交付铁律（每批必出，禁止首页跳转）**：
   - 凡单条或批量任务跑完终审，**必须**通过 `scripts/compare_board.py --runs RUN1 RUN2 ... --serve --port <可用端口>`（单条用 `--run RUN --serve`）交付**统一单页三栏 Range HTTP 对比看板**，严禁退回“首页链接列表再点进子页”的旧版跳转格式。
   - 看板强制具备四大固定区块与交互：① **左侧栏**竖排批量视频导览（显示编号/ID/时长/替换段数/改词数/代表片或复用标/已填意见角标，点击无刷新切换）；② **顶部中栏**实时改词对照条（随播放与跳转自动同步当前段词级改词高亮，无需滑动即可直看改词，无改词段提供本片改词段快捷直达按钮）；③ **中部主区**原片 vs 成片双播 + 时间轴 + 自动居中段芯片；④ **右侧栏**替换段卡片随播放自动高亮居中跳转 + 每段独立意见输入框与「▶ 播」按钮 + 自动持久化至 `localStorage` 和 `board_feedback.json`（`/api/feedback`）+ 顶部「一键复制全部修改意见」。

---

## 全链路执行顺序（`scripts/swap.py` 子命令）

| 步 | 命令 | 要点 |
|---|---|---|
| 0–1 | `init --video V --run RUN --out OUT` → `prepare` | 探帧、非整数帧率/VFR 自动规范化为严格整数 CFR |
| 1b | `competitor` → 原声视听建竞品档案 → `competitor --accept` | 标出品牌（Resilia）、自立袋外观、前景虚焦/屏内/背面等难例；排除非竞品旧药瓶 |
| 2 | `watermark none`（或 `watermark scan` → `apply`） | 无漂浮水印用 `watermark none`；有水印则盖白色 `NUTRISECRET` |
| 3–6 | `shots` → `detect-pro --import-nodes` → `screen --import-verdicts` → `merge` | 纯剧情、3D 动画、纯吞服软胶囊与旧杂牌药瓶保持 `keep`；只标含竞品袋或改品牌词的镜头 |
| 7–7b | `scenes.py RUN` → `plan` → `swap_design.py observe` → `decide` | 切 `<15s` 段并自动吸附边界防闪回；规则表映射自立袋正反面与倒软胶囊动作 |
| 8–9 | `generate --refs-only` → 填五段式 + 镜内人脸/手掌 `大小参照：` → `generate --prepare-only --mute ...` → `x100_gen.py` | 仅对改品牌词句消音并听审上传片；统一提交至 **`100x-seedance-2.0`（`standard` / `720P` / `9:16`）** |
| 10–10c | `read_file` 原声视听直看直听 `.mp4` → `select --audit` → 穿帮走 `shot_regen.py --mode reference` 原视频参考补做 | 未改词段自动挂原片音轨（`--sound source`），改词段仅局部嫁接改词句（`--sound graft`）；严禁人物卡兜底与 `minimax-h3` |
| 11–12 | `finish.py --run RUN` → 审闪回与产品帧板 → `flashback-review --clean` & `product-review --clean` → `finish.py --from board` | 裁定格 → `caption_render.py` 像素级原样补改词字幕 → 回剪 → 听写门禁 → 生成单片 `board_data.json` 与 `对比看板` |
| 13 | `compare_board.py --runs RUN1 RUN2 ... --serve --port <空闲端口>`（单条用 `--run RUN --serve`） | **每批必跑**：后台常驻启动单页三栏 Range HTTP 审片看板（左侧批量视频列表 + 顶部实时改词对照 + 右侧自动跟随替换段与意见输入框 + 一键复制全部意见），连同全部成片路径一并交付 |
