# 电视剧-resilia牛至油换NutriSecret牛至油（Antigravity 插件）

将竞品牛至油/黑种草籽油竖屏戏剧短视频广告（如 Resilia Oil of Oregano）替换为 **NutriSecret® Oil of Oregano（4合1牛至油软胶囊，300 Softgels，8,500 mg Equivalent）** 成片。看片、听音、时间轴识别与审片均由 Antigravity Agent 原生执行（零外部 Gemini 调用），视频生成统一走 100x `100x-seedance-2.0`（`standard` / `720P` / `9:16`）原视频参考生（`--mode reference`），未改词段保留原片无损音轨，字幕采用像素级原样补字幕方案。

完整流程见 [SKILL.md](skills/oil-of-oregano-drama-swap/SKILL.md)。

## 一键安装

支持 macOS 和 Windows。装好 Antigravity 和 Git 后，在终端运行下面一条命令即可安装（无需重启）：

macOS / Linux：

```bash
git clone https://github.com/894905407zs-wq/oil-of-oregano-drama-swap.git ~/.gemini/config/plugins/oil-of-oregano-drama-swap
```

Windows（PowerShell）：

```powershell
git clone https://github.com/894905407zs-wq/oil-of-oregano-drama-swap.git "$env:USERPROFILE\.gemini\config\plugins\oil-of-oregano-drama-swap"
```

安装后可在 Antigravity 的 Customizations 页面看到 **电视剧-resilia牛至油换NutriSecret牛至油**，在对话中直接说“用 电视剧-resilia牛至油换NutriSecret牛至油 处理这条原片”即可调用。

## 更新与卸载

更新到最新版：

```bash
git -C ~/.gemini/config/plugins/oil-of-oregano-drama-swap pull
```

Windows 上把路径换成 `"$env:USERPROFILE\.gemini\config\plugins\oil-of-oregano-drama-swap"`。

卸载：在 Antigravity 的 Customizations 页面卸载，或直接删除该文件夹。

## 内置参考图与资产（随仓库完整附带，开箱即用）

仓库已完整内置所有产品参考图、字体与动作参考资产（位于 `skills/oil-of-oregano-drama-swap/assets/`）：

| 资产路径 | 用途 |
|---|---|
| `assets/product/pouch-views.jpg` | `@图片1` `pouch_views`：无手正面 + 背面拼接图（深橄榄绿配米白正面 NutriSecret 300 粒自立袋） |
| `assets/product/pouch-scale.jpg` | `@图片2` `pouch_scale`：纯浅灰底实拍真手持袋比例图（锁定偏小巧紧凑袋身与成人手掌比例） |
| `assets/product/softgels-handheld.jpg` | `softgels_handheld`：掌心 2 粒金琥珀软胶囊实拍参考图 |
| `assets/product/landing-page-phone.jpg` | `phone_page`：NutriSecret Shop 手机下单详情页参考图 |
| `assets/product/supplement-facts.jpg` | `supplement_facts`：高清成分表特写参考图 |
| `assets/product/profile.json` | 产品参数、SHA256 校验、参考图路由与竞品特征规则 |
| `assets/fonts/` | 内置 `Anton-Regular.ttf`、`LiberationSans-Bold.ttf` 字幕与烧码字体 |
| `assets/competitors/`、`assets/watermarks/`、`assets/physical/` | 竞品检测参考、固定位置水印笔画模板与实拍动作参考 |

## 首次使用前准备

真正跑片前需在本机准备以下运行环境（密钥、虚拟环境与缓存不随仓库分发）：

| 需要什么 | 用途 | macOS | Windows |
|---|---|---|---|
| Python 3.12 环境 | 运行脚本 | 见下方命令 | 见下方命令 |
| ffmpeg 和 ffprobe（需带 drawtext 滤镜） | 剪辑、抽帧、烧时间码 | `brew install ffmpeg-full` | `winget install Gyan.FFmpeg` |
| Node.js 22 或更新 | 100x 客户端 | 自行安装 | `winget install OpenJS.NodeJS.LTS` |
| 100x MCP 插件和账号 | 视频生成（付费） | 按 [kezd088/100x-mcp](https://github.com/kezd088/100x-mcp) 安装并登录 | 同左 |

macOS 安装 `ffmpeg-full` 后加入 PATH：

```bash
echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zshrc
```

100x 插件默认查找 `~/.codex/plugin-sources/100x-mcp`，装在别处时将环境变量 `X100_PLUGIN` 指向其中的 `plugins/100x` 目录。

在 `skills/oil-of-oregano-drama-swap` 目录下创建 Python 虚拟环境：

macOS / Linux：

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Windows（PowerShell）：

```powershell
py -3.12 -m venv .venv; .venv\Scripts\python.exe -m pip install -r requirements.txt
```

去字幕用的 LaMa 模型与 Whisper 模型会在首次运行时自动下载到本机缓存目录（`~/.cache/lymphloop-models`）。
