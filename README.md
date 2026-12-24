# shfontpack-mini

> 丢一个 `.ttf` 进去，得到一个能在 **夏普（SHARP）/ Leitz Phone** 手机上安装、由官方 Font Manager 识别的自定义字体包 APK。
>
> Drop a `.ttf` in, get a font-package APK that installs on your **SHARP / Leitz Phone** and shows up in the official Font Manager.

**中文** | [English](#english)

---

## 中文

### 特性

- ✅ **不需要私钥** —— 打包只需要 RSA **公钥**（仓库自带），造出来的包和官方包走同一条通道
- ✅ **拖拽即用** —— 把 `.ttf` 拖到 `拖字体到这里.bat` 上就出 APK
- ✅ **环境自检** —— `环境检查.bat`（或 `shfontpack.py --check`）逐项列出 Python / 依赖 / 公钥 / 模板 / adb 状态和修复方法
- ✅ **缺依赖会自己提示并可一键安装** —— 拖拽时发现缺 `fonttools`/`cryptography` 会问你要不要自动 `pip install`
- ✅ **一键 adb 安装（可选）** —— `--install`，或打包完交互询问 `[y/N]`；adb 可用 `get-adb.bat` 自动下载
- ✅ **自动子集化** —— 字体 > 25.5 MB 自动裁成 GB2312+ASCII+标点+假名（26 MB → 3.7 MB）
- ✅ **打包后回读校验** —— 把生成的 `font0.dat` 再解一遍，确保和输入 TTF 字节一致才报成功

### 环境要求

| 需要 | 说明 |
|---|---|
| Windows 10/11 | 拖拽 bat 是 Windows 专用；Linux/macOS 直接用命令行（见下） |
| **Python 3.9+** | https://www.python.org/downloads/ ，安装时勾选 **Add python.exe to PATH** |
| 两个 pip 包 | `fonttools`、`cryptography` —— 拖拽时会自动提示安装 |
| `template.apk` | 官方字体包模板，**仓库分发的是Leitz Phone 1的，暂不确定其他机型是否可用**，建议用 `get-template.bat` 从你自己的手机拉取 |
| `adb`（可选） | 只为一键安装服务；`get-adb.bat` 自动下载，或自己放 PATH 里 |
| 互联网 | 只在装依赖 / 下载 adb 时需要；**打包本身完全离线** |

不需要：Android SDK、Java、编译器、Root、私钥。

### 快速开始（Windows）

```bat
:: 1. 解压仓库
:: 2. （首次）拿模板 + 拿 adb
get-template.bat     :: 从你的手机拉官方字体包 → template.apk + 生成 config.json
get-adb.bat          :: 下载 platform-tools 里的 adb 到 .\adb\（只为 --install）

:: 3. 拖拽
把 我的字体.ttf 拖到 拖字体到这里.bat 上
::    → 缺依赖会问你装不装（选 Y 自动 pip install）
::    → 打包完成会问「现在用 adb 安装到手机吗？[y/N]」
::    → y: 自动 adb install -r ；N: 只出 APK

:: 4. 手机上：Font Manager → 点新字体（SHARP_<名字>）→ 重启
```

命令行用法：

```bat
python shfontpack.py MyFont.ttf                       :: 基本用法
python shfontpack.py MyFont.ttf --install             :: 打包 + 一键 adb 安装
python shfontpack.py MyFont.ttf --display "我的字体" --name MyFontName12
python shfontpack.py MyFont.ttf --charset all --max-mb 30   :: 保留全量字符（见下方大小上限）
python shfontpack.py --check                          :: 环境自检
```

Linux / macOS：

```bash
python3 -m pip install -r requirements.txt
python3 shfontpack.py MyFont.ttf --template /path/to/template.apk
```

### 参数

| 参数 | 说明 |
|---|---|
| `-o 文件名.apk` | 输出路径（默认 `字体名_<name>.apk`） |
| `--name` | 内部字体名，须与模板名等长（TA_POPsuzuki = 12 字符）；默认从字体名生成 |
| `--display` | config.xml 里的显示名（Font Manager 列表显示的是内部名） |
| `--charset` | `gb2312` / `all` / 一个字符文本文件（按其内容裁剪） |
| `--max-mb` | 明文 TTF 上限，默认 25.5，超过才自动子集化 |
| `--install` | 打包后自动 `adb install -r` |
| `--adb` | 指定 adb 路径（默认：`$ADB` → `.\adb\adb.exe` → PATH） |
| `--check` | 环境自检后退出 |
| `--no-install-prompt` | 不询问、不安装 |

### 大小上限（实测，LP-01 / FontManager 30.x）

- `Finalize` 可接受 **font0.dat ≤ 约 26,009,600 字节**（≈ 明文 25.95 MB / 47181 字形）。
- 完整 26.05 MB 的霞鹜文楷（47371 字形）会 `Finalize result:false`。
- 上限来源：`nativeGetDataTransferBufferSize()` = 204,800 字节/块 × 127 块；第 128 块失败。
- 超过时工具会打 `[warn]` 提示；用 `--charset` 裁掉几百个生僻字即可通过。

### 工作原理（30 秒）

夏普字体包 = 数据摆渡 APK：`font0.dat`（AES-256-CBC / IV=0 / 102400 字节分块加密的字体）
+ `key0.dat`（用 RSA **公钥**加密的 32 字节 AES 密钥）。本工具生成这两个文件、套官方模板改名、
自签 v1 后输出 APK。完整格式见 [docs/FORMAT.md](docs/FORMAT.md)。

### 常见问题

| 现象 | 解决 |
|---|---|
| 没找到 Python / 一点 python 就进应用商店 | 从 python.org 装 3.9+，勾 Add to PATH；或把 python.exe 完整路径写进 `python.txt` |
| 提示缺 `fonttools` / `cryptography` | 拖拽时选 Y 自动装；或手动 `python -m pip install -r requirements.txt` |
| pip 太慢 | `python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt` |
| `no template APK` | 先跑 `get-template.bat`（手机连上、解锁、允许调试），或 `--template 路径` |
| 找不到 adb / 一键安装失败 | 跑 `get-adb.bat`；或手机解锁 + 开 USB 调试 + 允许本机；或手动装 APK |
| Font Manager 里没出现新字体 | 等几秒自动登记；确认包名 `jp.co.sharp.android.dlfont.<name>`；重开 Font Manager |
| 大字体 `Finalize:false` | 裁字：`--charset gb2312` 或 `--charset chars.txt` |
| 想换回原字体 | Font Manager → Preset font（如 SH Crystal Touch）→ 重启 |

### 许可与声明

- 本仓库代码（`shfontpack.py`、bat、文档）：**MIT**，见 [LICENSE](LICENSE)。
- `keys/sharp_rsa_public.pem` 是从设备固件导出的 **RSA 公钥**（不是私钥，不含任何可解密的秘密）。
- `template.apk` **不在仓库里**：它是 Sharp 的官方字体包，只能从**你自己的手机**拉取（`get-template.bat`）。
- `adb` 由 `get-adb.bat` 从 Google platform-tools 下载（**Apache-2.0**，附 NOTICE），本仓库不存二进制。
- 字体文件不随仓库分发；请使用你有权使用的字体（示例：霞鹜文楷 SIL OFL）。
- 本项目与 SHARP、Leica（Leitz）无任何关联，仅用于自己设备的个性化；请遵守当地法律与字体授权。

---

<a id="english"></a>

## English

### Features

- ✅ **No private key needed** — packing only requires the RSA **public key** (shipped here); the
  resulting APK goes through the same official channel as Sharp's own font packages
- ✅ **Drag & drop** — drop a `.ttf` on `拖字体到这里.bat`, get an APK
- ✅ **Environment self-check** — `环境检查.bat` (or `shfontpack.py --check`) reports Python,
  dependencies, key, template and adb status with fix hints
- ✅ **Missing deps are detected and installable in one step** — the drag flow asks before running
  `pip install -r requirements.txt`
- ✅ **Optional one-click adb install** — `--install`, or an interactive `[y/N]` prompt after
  packing; grab adb with `get-adb.bat`
- ✅ **Auto subsetting** — fonts over 25.5 MB are trimmed to GB2312 + ASCII + punctuation + kana
  (26 MB → 3.7 MB)
- ✅ **Post-build verification** — the generated `font0.dat` is decrypted back and compared with
  the input TTF before success is reported

### Requirements

| Need | Notes |
|---|---|
| Windows 10/11 | Drag&drop bats are Windows-only; Linux/macOS use the CLI below |
| **Python 3.9+** | https://www.python.org/downloads/ — tick **Add python.exe to PATH** |
| Two pip packages | `fonttools`, `cryptography` — the drag flow offers to install them |
| `template.apk` | An official SHARP font package, **Distributed from the warehouse is for the Leitz Phone 1; compatibility with other devices is TBD.** — pull it from your own phone with `get-template.bat` |
| `adb` (optional) | Only for one-click install; `get-adb.bat` downloads it, or put your own on PATH |
| Internet | Only for pip / adb download — **packing itself is fully offline** |

Not needed: Android SDK, Java, compilers, root, private keys.

### Quick start (Windows)

```bat
:: 1. unzip the repo
:: 2. first time: fetch template + adb
get-template.bat     :: pulls an official font package from your phone -> template.apk + config.json
get-adb.bat          :: downloads adb into .\adb\ (only used by --install)

:: 3. drag & drop
drop MyFont.ttf onto 拖字体到这里.bat
::    -> missing deps? it asks, press Y to pip install
::    -> after packing it asks: install to phone now? [y/N]
::    -> y: runs adb install -r ; N: APK only

:: 4. on the phone: Font Manager -> pick the new font (SHARP_<name>) -> reboot
```

Command line:

```bat
python shfontpack.py MyFont.ttf
python shfontpack.py MyFont.ttf --install
python shfontpack.py MyFont.ttf --display "My Font" --name MyFontName12
python shfontpack.py MyFont.ttf --charset all --max-mb 30
python shfontpack.py --check
```

Linux / macOS:

```bash
python3 -m pip install -r requirements.txt
python3 shfontpack.py MyFont.ttf --template /path/to/template.apk
```

### Options

| Option | Meaning |
|---|---|
| `-o out.apk` | output path (default `Font_<name>.apk`) |
| `--name` | internal font name, must match the template name length (TA_POPsuzuki = 12 chars) |
| `--display` | display name in config.xml (Font Manager lists the internal name) |
| `--charset` | `gb2312` / `all` / a text file of characters to keep |
| `--max-mb` | plaintext TTF cap, default 25.5; only larger fonts get subsetted |
| `--install` | run `adb install -r` after building |
| `--adb` | adb path (default: `$ADB` → `.\adb\adb.exe` → PATH) |
| `--check` | print environment status and exit |
| `--no-install-prompt` | no prompt, no install |

### Size limit (measured, LP-01 / FontManager 30.x)

- `Finalize` accepts **font0.dat ≤ ~26,009,600 bytes** (≈ 25.95 MB plaintext / 47,181 glyphs).
- The full 26.05 MB LXGW WenKai (47,371 glyphs) fails with `Finalize result:false`.
- Why: `nativeGetDataTransferBufferSize()` = 204,800 bytes × 127 units; unit 128 fails.
- The tool warns when you exceed this — trim a few rare glyphs with `--charset`.

### How it works (30 seconds)

A SHARP font package is a data-shuttle APK: `font0.dat` (AES-256-CBC, IV=0, 102,400-byte chunks)
plus `key0.dat` (32-byte AES key encrypted with the RSA **public key**). This tool builds both,
patches an official package template (name/manifest/dex), self-signs v1 and verifies by decrypting
the result. Full format: [docs/FORMAT.md](docs/FORMAT.md).

### FAQ

| Symptom | Fix |
|---|---|
| No Python / python opens the Store | Install 3.9+ from python.org with Add to PATH; or put the python.exe path in `python.txt` |
| Missing `fonttools` / `cryptography` | Press Y when asked, or `python -m pip install -r requirements.txt` |
| Slow pip | `python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt` |
| `no template APK` | Run `get-template.bat` (phone connected, unlocked, USB debugging allowed) or pass `--template` |
| adb not found / install fails | Run `get-adb.bat`; unlock phone + enable USB debugging + authorize; or install the APK manually |
| Font not listed in Font Manager | Wait a few seconds; check package `jp.co.sharp.android.dlfont.<name>`; reopen Font Manager |
| Big font `Finalize:false` | Subset with `--charset gb2312` or `--charset chars.txt` |
| Revert to stock font | Font Manager → Preset font (e.g. SH Crystal Touch) → reboot |

### License & notices

- This repository's code (`shfontpack.py`, bats, docs): **MIT**, see [LICENSE](LICENSE).
- `keys/sharp_rsa_public.pem` is an **RSA public key** extracted from device firmware
  (not a private key, contains nothing secret).
- `template.apk` is **not in the repo**: it is Sharp's official font package and must be pulled
  from **your own phone** (`get-template.bat`).
- `adb` is downloaded by `get-adb.bat` from Google platform-tools (**Apache-2.0**, NOTICE included
  in the download); no binaries are stored in this repo.
- Fonts are not distributed here; use fonts you have the right to use
  (example: LXGW WenKai, SIL OFL).
- Not affiliated with SHARP or Leica (Leitz). For personalization of your own device only;
  obey local law and font licenses.
