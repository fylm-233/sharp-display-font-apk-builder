#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shfontpack - build a custom SHARP "download font" package APK from any TTF.

Drop a TTF in, get a signed font package you can install and pick in Sharp's
Font Manager.  The format was reverse engineered from Sharp's
libdlfont.so / libdlfont_crypto.so (see docs/FORMAT.md).

  python shfontpack.py MyFont.ttf --display "My Font"
  python shfontpack.py MyFont.ttf --template template.apk --install

Requirements:  pip install fonttools cryptography

First run: get-template.bat (pulls an official font package from your phone)
and optionally get-adb.bat (for --install).

Only the RSA *public* key ships with this repo (keys/sharp_rsa_public.pem) -
packing needs nothing secret.  The template APK is Sharp's file and is NOT
shipped: get it from your own device.  Paths go in config.json (or the
SHFONTPACK_KEY / SHFONTPACK_TEMPLATE env vars, or --key/--template).
"""
from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import os
import random
import re
import shutil
import string
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

try:
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.serialization import pkcs7, Encoding
except ImportError:  # friendly message instead of a traceback
    raise SystemExit(
        "shfontpack: 缺少 Python 依赖 (cryptography / fonttools).\n"
        f"  当前 Python: {sys.executable}\n"
        "  安装:  python -m pip install -r requirements.txt\n"
        "  或:    python -m pip install fonttools cryptography\n"
        "  (pip 慢可加:  -i https://pypi.tuna.tsinghua.edu.cn/simple )\n"
        "  注意: 必须给「运行本脚本的这个 Python」装依赖。")

# ---------------------------------------------------------------- constants
CHUNK_SIZE = 0x19000            # plaintext bytes per AES-CBC chunk (official fonts use this)
TEMPLATE_HINT = "official SHARP font package APK (e.g. TA_POPsuzuki_2.1.1.apk from your device)"

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- helpers
def human(n: int) -> str:
    return f"{n:,} bytes ({n / 1024 / 1024:.2f} MB)"


def jload_config() -> dict:
    """config.json next to the script (or cwd), optional; env vars win."""
    for p in (os.path.join(HERE, "config.json"), os.path.join(os.getcwd(), "config.json")):
        if os.path.isfile(p):
            import json
            try:
                return json.load(open(p, "r", encoding="utf-8-sig"))
            except Exception as e:  # noqa: BLE001
                print(f"[warn] cannot read {p}: {e}")
    return {}


def resolve_path(value: str, base: str) -> str:
    if not value:
        return value
    if os.path.isabs(value):
        return value
    return os.path.normpath(os.path.join(base, value))


def load_rsa_key(path: str):
    """Private PEM (plain .. returns object) or public PEM -> RSA public key object."""
    data = open(path, "rb").read()
    try:
        priv = serialization.load_pem_private_key(data, password=None)
        return priv.public_key(), priv
    except (TypeError, ValueError):
        pass
    try:
        pub = serialization.load_pem_public_key(data)
        if not isinstance(pub, rsa.RSAPublicKey):
            raise ValueError("not an RSA key")
        return pub, None
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"[!] cannot load RSA key from {path}: {e}\n"
                         "    (needs an unencrypted PEM private key or a PEM public key)")


# ---------------------------------------------------------------- charset
def gb2312_unicodes() -> set[int]:
    uni = set(range(0x20, 0x7F))                       # ASCII
    for hi in range(0xA1, 0xF8):                       # GB2312 hanzi+symbols+fullwidth
        for lo in range(0xA1, 0xFF):
            try:
                uni.add(ord(bytes([hi, lo]).decode("gb2312")))
            except UnicodeDecodeError:
                pass
    for a, b in ((0x2000, 0x206F), (0x3000, 0x303F), (0xFF00, 0xFFEF), (0x3040, 0x30FF)):
        uni.update(range(a, b + 1))                    # punctuation, kana
    return uni


def subset_font(src: str, dst: str, unicodes: set[int]) -> tuple[int, int]:
    from fontTools import subset
    from fontTools.ttLib import TTFont

    f = TTFont(src)
    opts = subset.Options()
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.name_languages = ["*"]
    opts.notdef_outline = True
    opts.recalc_bounds = True
    ss = subset.Subsetter(options=opts)
    ss.populate(unicodes=unicodes)
    ss.subset(f)
    f.save(dst)
    f2 = TTFont(dst)
    return os.path.getsize(dst), f2["maxp"].numGlyphs


def font_family(src: str) -> str:
    from fontTools.ttLib import TTFont
    f = TTFont(src)
    n = f["name"]
    for nid in (16, 1, 4):
        try:
            v = n.getDebugName(nid)
            if v:
                return v.strip()
        except Exception:  # noqa: BLE001
            pass
    return os.path.splitext(os.path.basename(src))[0]


# ---------------------------------------------------------------- crypto
def make_font0(plain: bytes, aes_key: bytes) -> bytes:
    """[u32le ct_len][AES-256-CBC(plain chunk, IV=0, PKCS#7)] * n"""
    out = bytearray()
    for i in range(0, len(plain), CHUNK_SIZE):
        chunk = plain[i:i + CHUNK_SIZE]
        pad = 16 - (len(chunk) % 16)
        data = chunk + bytes([pad]) * pad
        enc = Cipher(algorithms.AES(aes_key), modes.CBC(b"\x00" * 16)).encryptor()
        ct = enc.update(data) + enc.finalize()
        out += struct.pack("<I", len(ct)) + ct
    return bytes(out)


def decrypt_font0(font0: bytes, aes_key: bytes) -> bytes:
    """inverse of make_font0 (used by --verify)"""
    out = bytearray()
    off = 0
    while off < len(font0):
        n = struct.unpack("<I", font0[off:off + 4])[0]
        off += 4
        ct = font0[off:off + n]
        off += n
        dec = Cipher(algorithms.AES(aes_key), modes.CBC(b"\x00" * 16)).decryptor()
        pt = dec.update(ct) + dec.finalize()
        pad = pt[-1]
        if pad < 1 or pad > 16 or pt[-pad:] != bytes([pad]) * pad:
            raise ValueError("bad padding")
        out += pt[:-pad]
    return bytes(out)


# ---------------------------------------------------------------- apk
def make_embeddedinfo() -> bytes:
    """embeddedinfo.dat: XOR 0x10-obfuscated metadata blob (same shape as the
    blobs shipped in official packages; contents are informational only)."""
    now = datetime.datetime.now().strftime("%Y/%m/%d %H:%M:%S")
    meta = ("1.0.4," + now + r",C:\DLFontInstallerCreater,SHFONTPACK,"
            "Microsoft Windows NT 6.1.7601 Service Pack 1,SHFONTPACK,USER,127.0.0.1,,"
            "2015/10/13 0:00:00,2030/12/31 0:00:00,")
    return bytes((c + 0x10) & 0xFF for c in meta.encode())


def _sha256b64(d: bytes) -> str:
    return base64.b64encode(hashlib.sha256(d).digest()).decode("ascii")


def sign_v1_jar(entries: list[tuple[str, bytes, int]], out_path: str) -> None:
    """Self-signed v1 JAR signature (same scheme the official packages use).
    The signing certificate is throw-away; Sharp's Font Manager does not check it."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "shfontpack")])
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1))
            .not_valid_after(datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256()))

    manifest = "Manifest-Version: 1.0\r\nCreated-By: 1.0 (shfontpack)\r\n\r\n"
    for name, data, _ct in entries:
        manifest += f"Name: {name}\r\nSHA-256-Digest: {_sha256b64(data)}\r\n\r\n"
    manifest_b = manifest.encode()
    sf = ("Signature-Version: 1.0\r\nCreated-By: 1.0 (shfontpack)\r\n"
          "SHA-256-Digest-Manifest: " + _sha256b64(manifest_b) + "\r\n\r\n")
    for name, data, _ct in entries:
        sec = f"Name: {name}\r\nSHA-256-Digest: {_sha256b64(data)}\r\n\r\n"
        sf += f"Name: {name}\r\nSHA-256-Digest: {_sha256b64(sec.encode())}\r\n\r\n"
    sf_b = sf.encode()
    p7 = (pkcs7.PKCS7SignatureBuilder().set_data(sf_b)
          .add_signer(cert, key, hashes.SHA256())
          .sign(Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature,
                               pkcs7.PKCS7Options.NoCapabilities]))

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data, ct in entries:
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = ct
            zi.external_attr = 0o644 << 16
            zout.writestr(zi, data)
        for n, d in (("META-INF/MANIFEST.MF", manifest_b),
                     ("META-INF/CERT.SF", sf_b), ("META-INF/CERT.RSA", p7)):
            zi = zipfile.ZipInfo(n, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zout.writestr(zi, d)


def template_info(template: str) -> tuple[str, str]:
    """Return (config entry path, old font name) from a Sharp font package."""
    with zipfile.ZipFile(template) as z:
        cfg_name = next((n for n in z.namelist() if n.endswith("assets/config.xml")), None)
        if not cfg_name:
            raise SystemExit(f"[!] {template} does not contain assets/config.xml - not a SHARP font package")
        cfg = z.read(cfg_name)
        m = re.search(rb'name\s*=\s*"SHARP_([^"]+)"', cfg)
        if not m:
            raise SystemExit(f"[!] cannot find name=\"SHARP_...\" in {cfg_name} of the template")
        old = m.group(1).decode("utf-8", "replace")
        return cfg_name, old


def build_package(template: str, key_public, private_key, plain: bytes, *,
                  name: str, display: str, out: str, log=print) -> dict:
    """Assemble font0.dat/key0.dat, patch manifest+dex of the template, sign."""
    cfg_name, old = template_info(template)
    if len(name) != len(old):
        raise SystemExit(f"[!] --name must be exactly {len(old)} chars (same length as the template's "
                         f"font name {old!r}), got {len(name)}")
    if not re.fullmatch(r"[A-Za-z0-9]+", name):
        raise SystemExit("[!] --name may only contain letters and digits")

    rng = random.SystemRandom()
    alphabet = string.ascii_letters + string.digits
    aes_key = "".join(rng.choice(alphabet) for _ in range(32)).encode()

    key0 = key_public.encrypt(aes_key, padding.PKCS1v15())
    font0 = make_font0(plain, aes_key)

    if private_key is not None:
        assert private_key.decrypt(key0, padding.PKCS1v15()) == aes_key

    disp_esc = (display.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))
    config = ('<?xml version="1.0" encoding="utf-8"?>\n'
              '<downloadfontinstaller>\n'
              f'<font filename="font0.dat" key="key0.dat" name="SHARP_{name}" displayname="{disp_esc}"/>\n'
              '</downloadfontinstaller>').encode("utf-8")
    embedded = make_embeddedinfo()

    zin = zipfile.ZipFile(template)
    manifest = zin.read("AndroidManifest.xml")
    dex = bytearray(zin.read("classes.dex"))
    arsc = bytearray(zin.read("resources.arsc")) if "resources.arsc" in zin.namelist() else b""

    old_u16 = old.encode("utf-16-le")
    new_u16 = name.encode("utf-16-le")
    if old_u16 not in manifest:
        raise SystemExit("[!] template manifest does not contain the font name -- unsupported template")
    if old.encode() not in dex:
        raise SystemExit("[!] template dex does not contain the font name -- unsupported template")
    manifest = manifest.replace(old_u16, new_u16)
    dex = bytearray(bytes(dex).replace(old.encode(), name.encode()))
    # fix dex header checksum / signature after patching
    dex[12:32] = hashlib.sha1(bytes(dex[32:])).digest()
    dex[8:12] = struct.pack("<I", zlib.adler32(bytes(dex[12:])) & 0xFFFFFFFF)
    if arsc:
        # the app label lives here as UTF-16; same-length replace
        arsc = bytearray(bytes(arsc).replace(old_u16, new_u16))

    replace = {
        cfg_name: config,
        "assets/font0.dat": font0,
        "assets/key0.dat": key0,
        "assets/embeddedinfo.dat": embedded,
        "AndroidManifest.xml": manifest,
        "classes.dex": bytes(dex),
    }
    if arsc:
        replace["resources.arsc"] = bytes(arsc)

    entries = []
    for item in zin.infolist():
        nm = item.filename
        if nm.startswith("META-INF/"):
            continue
        if nm in replace:
            data = replace[nm]
        else:
            data = zin.read(nm)
        entries.append((nm, data, item.compress_type))
    zin.close()

    sign_v1_jar(entries, out)
    return {"aes_key": aes_key, "font0": len(font0), "key0": len(key0),
            "old_name": old, "apk": os.path.getsize(out)}


def verify_package(out: str, plain: bytes, aes_key: bytes, private_key) -> None:
    """Read the built APK back and check the crypto round trip."""
    with zipfile.ZipFile(out) as z:
        cfg = z.read(next(n for n in z.namelist() if n.endswith("assets/config.xml"))).decode()
        f0 = z.read(next(n for n in z.namelist() if n.endswith("assets/font0.dat")))
        k0 = z.read(next(n for n in z.namelist() if n.endswith("assets/key0.dat")))
        assert f"name=\"SHARP_" in cfg, "config.xml name missing"
        pt = decrypt_font0(f0, aes_key)
        assert pt == plain, "font0 round-trip mismatch"
        if private_key is not None:
            assert private_key.decrypt(k0, padding.PKCS1v15()) == aes_key, "key0 round-trip mismatch"
    return


# ---------------------------------------------------------------- CLI
def find_adb(explicit: str | None = None) -> str | None:
    """--adb / $ADB / <script>/adb/adb(.exe) / <script>/platform-tools/adb(.exe) / PATH"""
    exe = "adb.exe" if os.name == "nt" else "adb"
    cands = [explicit, os.environ.get("ADB"),
             os.path.join(HERE, "adb", exe),
             os.path.join(HERE, "platform-tools", exe)]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return shutil.which("adb")


def adb_install(apk: str, adb: str | None, name: str) -> int:
    if not adb:
        print("[!] 找不到 adb（只影响 --install，打包本身不受影响）。")
        print("    可以: 把 adb.exe 放进脚本目录的 adb\\ 里, 或 --adb 指定路径, 或装进 PATH；")
        print("    也可以手动把 APK 拷进手机点安装。")
        return 1
    print(f"[i] {adb} install -r {apk}")
    rc = subprocess.call([adb, "install", "-r", apk])
    if rc == 0:
        print(f"[ok] 已安装。去 Font Manager 里点 SHARP_{name} → 重启生效。")
    else:
        print(f"[!] adb install 失败 (rc={rc})。手机需解锁、开 USB 调试并允许本机授权；")
        print("    也可以手动把 APK 拷进手机安装。")
    return rc


def env_report() -> int:
    """--check: print what is present / missing and how to fix it."""
    print("shfontpack 环境检查")
    print(f"  python        : {sys.version.split()[0]}  ({sys.executable})")
    ok = True
    try:
        import fontTools as _ft
        print(f"  fonttools     : {_ft.version}")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"  fonttools     : 缺失 ({e})")
    try:
        import cryptography as _cr
        print(f"  cryptography  : {_cr.__version__}")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"  cryptography  : 缺失 ({e})")
    cfg = jload_config()
    key = os.environ.get("SHFONTPACK_KEY") or cfg.get("key") or os.path.join("keys", "sharp_rsa_public.pem")
    tpl = os.environ.get("SHFONTPACK_TEMPLATE") or cfg.get("template")
    if not tpl and os.path.isfile(os.path.join(HERE, "template.apk")):
        tpl = "template.apk"
    kp = resolve_path(key, HERE)
    tp = resolve_path(tpl, HERE) if tpl else None
    print(f"  rsa key       : {'OK  ' + kp if os.path.isfile(kp) else '缺失 ' + str(kp)}")
    print(f"  template apk  : {'OK  ' + tp if tp and os.path.isfile(tp) else '缺失 ' + str(tp or '未配置（跑 get-template.bat）')}")
    adb = find_adb()
    print(f"  adb           : {adb or '未找到（只影响 --install 一键安装）'}")
    if not ok:
        print("  -> 先运行:  python -m pip install -r requirements.txt")
        print("     (pip 慢:  python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt)")
    elif not os.path.isfile(kp) or not (tp and os.path.isfile(tp)):
        print("  -> key/template 缺失：检查 config.json，或用 --key / --template 指定。")
        return 1
    return 0 if ok else 1


def pick_name(family: str, length: int = 12) -> str:
    base = "".join(c for c in family if c.isascii() and c.isalnum())
    if len(base) >= length:
        return base[:length]
    rng = random.SystemRandom()
    tail = "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(length - len(base)))
    return (base or "SFP") + tail


def main(argv=None):
    try:
        import fontTools  # noqa: F401
    except ImportError:
        raise SystemExit(
            "shfontpack: missing fonttools.\n"
            "  install it with:  python -m pip install -r requirements.txt")
    ap = argparse.ArgumentParser(
        description="Build a custom SHARP download-font package APK from a TTF.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="example: python shfontpack.py MyFont.ttf --display \"My Font\"")
    ap.add_argument("font", nargs="?", help="TTF file (TrueType outlines)")
    ap.add_argument("-o", "--out", help="output APK (default: <font>_<name>.apk)")
    ap.add_argument("--name", help="internal font name, same length as the template name "
                                  "(TA_POPsuzuki = 12 chars); default: from family name / random")
    ap.add_argument("--display", help="display name written to config.xml (default: font family name)")
    ap.add_argument("--key", help="RSA private or public key PEM (default: config/env)")
    ap.add_argument("--template", help="official SHARP font package APK used as template (default: config/env)")
    ap.add_argument("--charset", default=None,
                    help="gb2312 (default when the font is too large) | all | path to a text file whose chars to keep")
    ap.add_argument("--max-mb", type=float, default=25.5,
                    help="max plaintext TTF size in MB (default 25.5; the measured FontManager "
                         "ceiling is about 26 MB, see README)")
    ap.add_argument("--install", action="store_true", help="run adb install -r after building")
    ap.add_argument("--adb", help="path to adb executable (default: $ADB, ./adb/adb.exe, PATH)")
    ap.add_argument("--no-install-prompt", action="store_true",
                    help="do not ask whether to adb-install after building")
    ap.add_argument("--check", action="store_true", help="check the environment and exit")
    args = ap.parse_args(argv)
    if args.check:
        return env_report()
    if not args.font:
        ap.error("the following arguments are required: font")

    cfg = jload_config()
    env = os.environ
    key_path = args.key or env.get("SHFONTPACK_KEY") or cfg.get("key")
    tpl_path = args.template or env.get("SHFONTPACK_TEMPLATE") or cfg.get("template")
    if not tpl_path and os.path.isfile(os.path.join(HERE, "template.apk")):
        tpl_path = "template.apk"          # sitting right next to the script
    if not key_path:
        # the repo ships the LP-01 RSA *public* key; it is all that is needed to pack
        bundled_pub = os.path.join(HERE, "keys", "sharp_rsa_public.pem")
        if os.path.isfile(bundled_pub):
            key_path = bundled_pub
            print(f"[i] no key configured -> using bundled public key: {bundled_pub}")
    key_path = resolve_path(key_path, HERE)
    tpl_path = resolve_path(tpl_path, HERE)
    if not key_path or not os.path.isfile(key_path):
        ap.error("no RSA key: pass --key, set SHFONTPACK_KEY, or put \"key\" in config.json")
    if not tpl_path or not os.path.isfile(tpl_path):
        ap.error("no template APK: pass --template, set SHFONTPACK_TEMPLATE, or put \"template\" in config.json")

    if not os.path.isfile(args.font):
        ap.error(f"font not found: {args.font}")

    pub, priv = load_rsa_key(key_path)
    _, old_name = template_info(tpl_path)

    family = font_family(args.font)
    display = args.display or family
    name = args.name or pick_name(family, len(old_name))
    if args.name is None and not re.fullmatch(r"[A-Za-z0-9]+", name):
        name = pick_name("SFP", len(old_name))

    src_size = os.path.getsize(args.font)
    max_bytes = int(args.max_mb * 1024 * 1024)
    tmpdir = tempfile.mkdtemp(prefix="shfontpack_")
    plain_path = args.font

    charset = args.charset
    do_subset = False
    uni = None
    if charset is None:
        if src_size > max_bytes:
            do_subset = True
            uni = gb2312_unicodes()
            print(f"[i] font is {human(src_size)} > {args.max_mb} MB -> subsetting to GB2312+ASCII+punct+kana")
    elif charset == "all":
        do_subset = False
    elif charset == "gb2312":
        do_subset = True
        uni = gb2312_unicodes()
    elif os.path.isfile(charset):
        do_subset = True
        text = open(charset, "r", encoding="utf-8").read()
        uni = set(ord(c) for c in text) | set(range(0x20, 0x7F))
        print(f"[i] subsetting to the characters in {charset} ({len(uni)} codepoints)")
    else:
        ap.error("--charset must be gb2312, all, or a path to a text file")

    if do_subset:
        plain_path = os.path.join(tmpdir, "subset.ttf")
        size, glyphs = subset_font(args.font, plain_path, uni)
        print(f"[i] subset: {human(size)}, {glyphs} glyphs")
    else:
        size = src_size

    plain = open(plain_path, "rb").read()
    if plain[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        raise SystemExit("[!] not a TTF/OTF file")
    if plain[:4] == b"OTTO":
        print("[warn] CFF/OTF font: Sharp's decoder is only known to accept TrueType (glyf) fonts")
    if len(plain) > max_bytes:
        raise SystemExit(f"[!] plaintext TTF is {human(len(plain))} > --max-mb {args.max_mb}; "
                         "use --charset gb2312 or a smaller text file")
    # measured on LP-01: Finalize succeeds up to ~25.9 MB plaintext, fails at ~26.05 MB.
    # nativeGetDataTransferBufferSize() == 0x32000 (204,800); 127 transfer units = 26,009,600
    # bytes of font0.dat looks like the real ceiling.
    _full, _rem = divmod(len(plain), 102400)
    _f0 = _full * (4 + 102416) + ((4 + _rem + (16 - _rem % 16)) if _rem else 0)
    _ceil = 127 * 204800
    if _f0 > _ceil:
        print(f"[warn] font0.dat would be {_f0:,} bytes > the measured FontManager ceiling "
              f"({_ceil:,} = 127 x 204800). Finalize will likely return false; trim some glyphs.")

    out = args.out or os.path.splitext(args.font)[0] + f"_{name}.apk"
    out = os.path.abspath(out)
    info = build_package(tpl_path, pub, priv, plain, name=name, display=display, out=out)

    try:
        verify_package(out, plain, info["aes_key"], priv)
        print("[ok] round-trip verified (font0.dat decrypts back to the exact input TTF)")
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"[!] verification failed: {e}")

    print()
    print(f"[+] wrote {out}  ({human(info['apk'])})")
    print(f"    font name : SHARP_{name}   (this is what Font Manager lists)")
    print(f"    display   : {display}")
    print(f"    font0.dat : {human(info['font0'])}   key0.dat: {info['key0']} bytes")
    print("    install   : adb install -r \"" + out + "\"")
    print("    then open Font Manager -> select it -> reboot.")
    adb = find_adb(args.adb)
    if args.install:
        return adb_install(out, adb, name)
    if not args.no_install_prompt and sys.stdin.isatty():
        try:
            ans = input("\n现在用 adb 安装到手机吗？[y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans in ("y", "yes"):
            return adb_install(out, adb, name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
