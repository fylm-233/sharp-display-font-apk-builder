# SHARP download-font 字体包格式（逆向结论）

逆向自 Leitz Phone 1（Sharp LP-01，Android 13，build 03.00.10）上的
`jp.co.sharp.android.downloadfont`（Font Manager，`libdlfont.so` / `libdlfont_crypto.so`）
以及官方字体包（TA_POPsuzuki、AR_*、MRSW_* 等 17 个）。

---

## 1. APK 结构

字体包本身是一个普通 APK，但**没有任何加密/解密代码**，只是「数据摆渡」：

```
assets/config.xml        <downloadfontinstaller><font filename=... key=... name=... displayname=.../></downloadfontinstaller>
assets/font0.dat         加密字体（见 §2）
assets/key0.dat          被 RSA 公钥加密的 AES 密钥（见 §3）
assets/embeddedinfo.dat  元数据（XOR 0x10 混淆，见 §5）
AndroidManifest.xml      <uses-feature android:name="jp.co.sharp.android.downloadfont_v2"/>
                         第一个 activity 必须 exported（FontManager 会 startActivity 它）
classes.dex              安装 Activity：bindService → AIDL 推送 → 结束
```

安装流程：APK 安装后系统广播 → FontManager 的 receiver → 校验 feature →
`startActivity(字体包的 installer activity)` → 该 Activity 读取 assets，通过
`jp.co.sharp.android.downloadfont.DLFontService.IDLFontService` 做：

```
open → addFontStart(info) → addFontCurrent(info, chunk) × N → addFontEnd(info, key0.dat) → close
```

`addFontEnd` 把 `key0.dat`（64 字节）交给 native，由 `libdlfont_crypto.so` 拿设备的
RSA 私钥解出 AES 密钥并解密字体。**所以只要会做 font0.dat + key0.dat，就能造包。**

`config.xml` 例子：

```xml
<?xml version="1.0" encoding="utf-8"?>
<downloadfontinstaller>
<font filename="font0.dat" key="key0.dat" name="SHARP_TA_POPsuzuki" displayname="TA_POPsuzuki"/>
</downloadfontinstaller>
```

- `name` 是内部字体名（存进字体列表 / `persist.sys.jp.co.sharp.dfont`）；官方包名字长度不一
  （`TA_POPsuzuki` 12、`AR_Marugotai_m` 14、`TA_yubifudegyosyo` 17 …），
  包名是 `jp.co.sharp.android.dlfont.<name>`。改名字时要与模板旧名等长。
- `displayname` 写进记录，但 Font Manager 列表里显示的其实是 `name`（`SHARP_<name>`）。

## 2. `font0.dat` —— 加密字体

文件被切成若干块，每块：

```
offset 0 : u32 little-endian  ct_len          （密文长度，16 的倍数）
offset 4 : ct_len 字节的 AES-256-CBC 密文
```

- **每个块独立**：`EVP_DecryptInit_ex(ctx, EVP_aes_256_cbc(), NULL, key, iv=NULL)`
  → **IV = 0**，每块重新初始化（不是整条流式 CBC 链接）。
- PKCS#7 padding。
- 官方包明文块大小 = **0x19000 = 102,400 字节**（102400+16 字节 padding = 102,416 密文）。
- 最后一块可以更小（密文 = 明文长度向上取整到 16，必带 1~16 字节 padding）。
- 解密结果就是普通 TTF（`00 01 00 00 ...`，glyf 表）。

### 实测大小上限（LP-01，FontManager 30.x）

- `Finalize`（`addFontEnd`）能接受 `font0.dat` 约 **25.9 MB**（明文 25.88 MB / 47181 字形）
  的字体，`result:true`；完整 26.05 MB 的霞鹜文楷（47371 字形）→ `result:false`。
- `nativeGetDataTransferBufferSize()` 返回 **0x32000 = 204,800**（Java 侧按这个大小
  分块调 `addFontCurrent`）。实测 `font0.dat` ≤ 127 块（127×204800 = **26,009,600 字节**）成功，
  第 128 块失败 —— 所以上限看的是 **font0.dat 的总字节数**，约 26.0 MB 而非 6 MB。
- 工具（`shfontpack.py`）默认 `--max-mb 25.5`；`--charset all --max-mb 30` 可保留全量，
  估算 font0 超过 26,009,600 时会 warn。

`libdlfont_crypto.so` 的 `dlfont_crypto_decrypto(src,dst,key_pem,key_blob,password)`：

```
RSA 私钥 = PEM_read_PrivateKey(open(key_pem), cb, password)
AES 密钥 = RSA_private_decrypt( fread(key_blob,<=0x800), RSA_PKCS1_PADDING )   → 32 字节 C 字符串
loop: read u32 ct_len; fread ct_len; AES-256-CBC(IV=0) 解密; fwrite 明文
```

> 密钥是当 C 字符串用的（`strlen(...) == 32`），所以 AES 密钥是 32 个非 NUL 字节的 ASCII 串。
> （这里不贴官方包解出来的具体密钥值。）

## 3. `key0.dat` —— RSA 加密的 AES 密钥

```
key0.dat = RSA_public_encrypt(32 字节 AES 密钥, RSA_PKCS1_PADDING)
```

- 系统用的是 **512-bit RSA**（`e = 65537`）→ 密文 64 字节。
- 私钥是 **加密的 PEM**（`Proc-Type: 4,ENCRYPTED`，AES-256-CBC），位于
  `/system_ext/other/info/HlgvXBt...`（文件名也是随机的 128 字符，用 `libdlfont.so`
  的资源字符串表才找得到，见 §4）。
- 本次从设备导出的公钥在 `keys/sharp_rsa_public.pem`
  （modulus 512 bit，`e=65537`）。

## 4. libdlfont 的资源字符串（混淆 / dehash）

`libdlfont.so` 里大量的路径/口令不是明文，而是被一个**逐字节 bit 置换**混淆：

```python
def dehash(b):
    return ((b & 0x03) << 6) | ((b & 0x0C) << 2) | ((b & 0x30) >> 2) | ((b & 0xC0) >> 6)
```

（`dlfont_crypto_dehash` 的逐字节版本：`out = ((b&3)<<6) | ((b&0x0c)<<2) | ((b&0x30)>>2) | ((b&0xc0)>>6)`，
每 2 bit 一组倒序。`enhash` 是它的逆。）

`dlfont_resource_get_string(idx)` 用一张 offset 表（`.rodata` 0x3da0 起）返回解混淆后的字符串，
索引 1..7（位图 0x77 = 1,2,3,5,6,7 有效）分别得到：

| idx | 内容 |
|---|---|
| 1 | `/data/system/etc/tmp` |
| 2 | `/data/system/etc/tmp/PWI0Z...`（139,480 = 280 + 150×928，字体列表相关备份） |
| 3 | `/data/system/etc/tmp/P8sY...` |
| 4 | 128 字符口令（解加密 PEM 用） |
| 5 | `/system_ext/other/info/HlgvXB...` ← **加密的 RSA 私钥 PEM（576 字节）** |
| 6 | 同 4（口令） |
| 7 | `/data/system/etc/tmp/Bsh2u...`（RSA 加密后的 AES key blob） |

所以「私钥在哪」这个问题的答案是：**`/system_ext/other/info/` 下那个 128 字符名的 PEM**，
口令在 libdlfont 的资源表。私钥 PEM 的权限是 `0644 root root`，adb shell 直接能读。

（`/data/system/etc/tmp/` 里那两个 160 字符名的文件其实是字体列表备份 + 当前字体的明文 TTF，
不是私钥——别被名字骗了。）

## 5. `embeddedinfo.dat`

- 官方包约 1.8 KB；内容像是 `DLFontInstallerCreater` 生成的一行元数据（日期、PC 名、用户……）
  经过 **XOR 0x10** 混淆。
- `libdlfont.so` / dex 里没找到对它的引用；实测随便写一个 XOR 0x10 的等长字符串不影响安装。
  工具里按同样格式生成。

## 6. 装上之后怎么生效

- Font Manager 写入 `/data/system/shdlfont/shdlfont`（字体列表，记录里有 package / name /
  displayname / state / file_path 等，928 字节一条、dehash 后读）。
- 在 Font Manager 里点选字体 → 设 `persist.sys.jp.co.sharp.dfont = SHARP_<name>`（uid 1000 才能设）。
- 重启时 init 起 `/system_ext/bin/fontd`（oneshot，`user root group system`）：
  - 它按当前选择把字体明文写到 `/data/system/etc/fonts/proprietary/customfont.ttf`
    （顺便生成 `/data/system/etc/fonts/fonts.xml`，`/system/etc/fonts.xml` 软链指向它）；
  - 文件所有者会被 chown 成 `shell:system`、mode 0744（owner 是 shell 但 owner 位没有读权限，group=r 才可读）。
- `fontd` 的 SELinux 域 `u:r:fontd:s0` 允许读写 `shfont_data_file`
  （`/data/system/etc(/.*)?`）并设置 `system_prop` 属性——这也是提权 payload 能写文件的根本原因。

## 7. 其它细节

- 字体包签名：官方是 Sharp 员工自签证书（`CN=TAKEO NOSE ...`），**FontManager 不校验签名者**；
  实测自签 v1 即可（这些老字体包 targetSdk 23，Android 13 上 v1 签名足够）。
- 包名会从 manifest/dex 里取，必须与 `assets/config.xml` 的 `name` 对应关系正确
  （`jp.co.sharp.android.dlfont.<name>`）。改名字时保持**长度一致**最省事
  （manifest 里 UTF-16LE 2 处、resources.arsc UTF-16LE 1 处、dex 里 ASCII 多处）。
- 字体条数上限 150 条（每条约 928 字节，139,200 字节的列表）。
- 所有形状都说明：这就是 Sharp 的「下载字体」机制，与 Google 的 Android 字体系统无关
  （它只把最终 TTF 叫 `customfont.ttf` 给系统用）。
