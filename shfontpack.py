#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shfontpack 0.2.1 - package a TTF/OTF or selected TTC/OTC face for SHARP download-font.

Drop a font in, get a package for testing with Sharp's
Font Manager.  The format was reverse engineered from Sharp's
libdlfont.so / libdlfont_crypto.so (see docs/FORMAT.md).

  python shfontpack.py MyFont.ttf --display "My Font"
  python shfontpack.py MyFont.ttf --template sharp_font_package.apk --key rsa_private.pem

Requirements:  pip install fonttools cryptography

The RSA key and the template APK are NOT shipped with this tool: the key is a
device secret and the template is a Sharp font package.  Put your own paths in
config.json (or SHFONTPACK_KEY / SHFONTPACK_TEMPLATE env vars, or --key/--template).
"""
from __future__ import annotations

import math
import subprocess

import argparse
import base64
import datetime
import hashlib
import os
import random
import re
import string
import struct
import sys
import tempfile
import unicodedata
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
        "shfontpack: missing Python packages.\n"
        "  install them with:  python -m pip install -r requirements.txt\n"
        "  (or:  pip install fonttools cryptography)\n"
        "  The Python that runs this script must be the one you installed them for.")

# ---------------------------------------------------------------- constants
CHUNK_SIZE = 0x19000            # plaintext bytes per AES-CBC chunk (official fonts use this)
MEASURED_FONT0_LIMIT = 127 * 204800
TEMPLATE_HINT = "official SHARP font package APK (e.g. TA_POPsuzuki_2.1.1.apk from your device)"

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- helpers
def human(n: int) -> str:
    return f"{n:,} bytes ({n / 1_000_000:.3f} MB / {n / 1048576:.3f} MiB)"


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
def pick_name(family: str, length: int = 12) -> str:
    base = "".join(c for c in family if c.isascii() and c.isalnum()) or "SFP"
    if len(base) >= length:
        return base[:length]
    rng = random.SystemRandom()
    tail = "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(length - len(base)))
    return base + tail


def encrypted_font_size(n: int) -> int:
    """Exact length of existing font0 format, including block prefix and padding."""
    if n < 0:
        raise ValueError("negative font length")
    full, rem = divmod(n, CHUNK_SIZE)
    return full * (4 + CHUNK_SIZE + 16) + (4 + rem + (16 - rem % 16) if rem else 0)


def max_plain_size(limit=MEASURED_FONT0_LIMIT) -> int:
    lo, hi = 0, limit
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if encrypted_font_size(mid) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return lo


def face_name(font):
    for nid in (16, 1, 4):
        name = font["name"].getDebugName(nid) or ""
        if name.strip():
            return name.strip()
    return "Unnamed"


def face_title(font):
    family = face_name(font)
    sub = font["name"].getDebugName(17) or font["name"].getDebugName(2) or ""
    outline = "TrueType glyf" if "glyf" in font else "CFF/CFF2" if ("CFF " in font or "CFF2" in font) else "unknown"
    return f"{family} / {sub} ({outline}; {len(font.getBestCmap() or {})} Unicode codepoints)"


def font_fingerprint(font):
    # All Unicode subtables including variation selector mappings; glyph order as well.
    maps = []
    for t in font["cmap"].tables:
        if not t.isUnicode():
            continue
        cm = tuple(sorted(getattr(t, "cmap", {}).items()))
        uv = tuple(sorted((k, tuple(v)) for k, v in getattr(t, "uvsDict", {}).items()))
        maps.append((t.platformID, t.platEncID, t.language, t.format, cm, uv))
    return tuple(font.getGlyphOrder()), tuple(maps)


def choose_collection_face(count):
    """Interactive choice with a clear default; scripts can still pass --face."""
    if count < 1:
        raise ValueError("empty font collection")
    if count == 1:
        return 0
    if sys.stdin is None or not sys.stdin.isatty():
        print("[i] 非交互模式，自动选择 [0]；可用 --face 指定其他字型。")
        return 0
    while True:
        try:
            answer = unicodedata.normalize("NFKC", input(
                f"请选择字型编号 0-{count - 1}（直接回车选 0，输入 Q 取消）："
            )).strip()
        except EOFError:
            print("[i] 未收到输入，自动选择 [0]。")
            return 0
        if not answer:
            return 0
        if answer.casefold() == "q":
            print("[i] 已取消，未生成 APK。")
            raise SystemExit(0)
        if answer.isascii() and answer.isdecimal():
            # Avoid trying to parse an arbitrarily long integer typed by mistake.
            try:
                index = int(answer)
            except ValueError:
                index = -1
            if 0 <= index < count:
                return index
        print(f"[!] 编号无效，请重新输入 0-{count - 1}，或直接回车。")


def prepare_font(path, tmpdir, face=None, list_faces=False, trim_hinting=False):
    """Pick a TTC/OTC face, not a raw collection; don't alter standalone input by default."""
    from fontTools.ttLib import TTFont, TTCollection
    with open(path, "rb") as f:
        magic = f.read(4)
    is_collection = magic == b"ttcf"
    if not is_collection and magic not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        raise ValueError("not a TTF/OTF/TTC/OTC file")
    if is_collection:
        collection = TTCollection(path, lazy=True)
        try:
            count = len(collection.fonts)
            print(f"[i] collection: {count} face(s)")
            for i, f in enumerate(collection.fonts):
                print(f"    [{i}] {face_title(f)}")
        finally:
            collection.close()
        if list_faces:
            return None
        if face is None:
            face = choose_collection_face(count)
        if not 0 <= face < count:
            raise ValueError(f"--face must be in [0, {count - 1}]")
    elif face not in (None, 0):
        raise ValueError("--face is only meaningful for a collection")
    font = TTFont(path, fontNumber=face if is_collection else -1, recalcTimestamp=False)
    try:
        family = face_name(font)
        detail = face_title(font)
        if list_faces:
            print(f"    [0] {detail}")
            return None
        before = font_fingerprint(font)
        if trim_hinting:
            if "glyf" not in font or "fvar" in font or "cvar" in font:
                raise ValueError("--trim-hinting only supports static TrueType glyf faces")
            font["glyf"].removeHinting()
            for tag in ("fpgm", "prep", "cvt ", "hdmx", "VDMX", "LTSH", "DSIG"):
                if tag in font:
                    del font[tag]
        selected = path
        if is_collection or trim_hinting:
            selected = os.path.join(tmpdir, "selected.ttf" if "glyf" in font else "selected.otf")
            # A collection-level DSIG does not authenticate a reserialized standalone face.
            if "DSIG" in font:
                del font["DSIG"]
            font.save(selected)
        if is_collection or trim_hinting:
            check = TTFont(selected, recalcTimestamp=False)
            try:
                if font_fingerprint(check) != before:
                    raise ValueError("glyph order or Unicode/variation coverage changed; refusing output")
            finally:
                check.close()
            print("[ok] glyph order and all Unicode/UVS cmap mappings preserved")
        return selected, family, detail, len(font.getGlyphOrder()), len(font.getBestCmap() or {})
    finally:
        font.close()


def main(argv=None):
    try:
        import fontTools  # noqa: F401
    except ImportError:
        raise SystemExit("missing fonttools; run python -m pip install -r requirements.txt")
    ap = argparse.ArgumentParser(description="SHARP font packer; TTF/OTF and TTC/OTC face extraction. Full coverage by default.")
    ap.add_argument("font", help="TTF/OTF/TTC/OTC file")
    ap.add_argument("-o", "--out", help="output APK")
    ap.add_argument("--name", help="internal font name, same length as template name")
    ap.add_argument("--display", help="display name")
    ap.add_argument("--key", help="local RSA public key PEM (private not required)")
    ap.add_argument("--template", help="official local SHARP font template")
    ap.add_argument("--charset", default="all", help="all (default; no subsetting), gb2312, or text-file path")
    ap.add_argument("--max-mb", type=float, default=None, help="optional local plaintext limit in MiB (legacy flag; not device capacity)")
    ap.add_argument("--face", type=int, help="zero-based TTC/OTC face index")
    ap.add_argument("--list-faces", action="store_true", help="show collection face indices without key/template")
    ap.add_argument("--inspect", action="store_true", help="size and coverage preflight only; no APK or key needed")
    ap.add_argument("--trim-hinting", action="store_true", help="optional static TTF hint removal, NOT glyph subsetting; may affect small-size appearance")
    ap.add_argument("--experimental-over-limit", action="store_true", help="allow APK beyond measured device limit (NOT a device-side unlock; disables --install)")
    ap.add_argument("--install", action="store_true", help="run adb install -r after normal build")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.font):
        ap.error(f"font not found: {args.font}")
    if args.max_mb is not None and (not math.isfinite(args.max_mb) or args.max_mb <= 0):
        ap.error("--max-mb must be a positive finite MiB value")
    if args.experimental_over_limit and args.install:
        ap.error("experimental over-limit packages must not be auto-installed")
    with tempfile.TemporaryDirectory(prefix="shfontpack_") as tmpdir:
        try:
            result = prepare_font(args.font, tmpdir, args.face, args.list_faces, args.trim_hinting)
        except Exception as e:
            ap.error(f"font preparation failed: {e}")
        if args.list_faces:
            return 0
        plain_path, family, detail, old_glyphs, old_chars = result
        print(f"[i] selected: {detail}")
        print(f"[i] input container: {human(os.path.getsize(args.font))}")
        if args.charset != "all":
            if args.charset == "gb2312":
                uni = gb2312_unicodes()
            elif os.path.isfile(args.charset):
                text = open(args.charset, "r", encoding="utf-8-sig").read()
                uni = set(ord(c) for c in text) | set(range(0x20, 0x7F))
            else:
                ap.error("--charset must be all, gb2312, or a path to a text file")
            dst = os.path.join(tmpdir,"subset.ttf")
            subset_font(plain_path,dst,uni)
            plain_path=dst
            print("[!] explicitly requested subsetting; glyph coverage may be reduced")
        from fontTools.ttLib import TTFont
        f=TTFont(plain_path,lazy=True)
        try:
            glyphs=len(f.getGlyphOrder()); chars=len(f.getBestCmap() or {})
            glyf="glyf" in f; variable="fvar" in f
        finally:
            f.close()
        n=os.path.getsize(plain_path); projected=encrypted_font_size(n)
        print(f"[i] selected plaintext: {human(n)}; {glyphs}/{old_glyphs} glyphs; {chars}/{old_chars} best-cmap codepoints")
        print(f"[i] exact font0.dat size: {human(projected)}; measured ceiling: {human(MEASURED_FONT0_LIMIT)}")
        print(f"[i] maximum plaintext for this block framing: {human(max_plain_size())}")
        if not glyf:
            print("[warn] CFF/OTF decoder compatibility is not verified on LP-01; prefer TrueType glyf")
        if variable:
            print("[warn] variable-font compatibility is not verified on LP-01")
        if projected > MEASURED_FONT0_LIMIT:
            print(f"[warn] {projected - MEASURED_FONT0_LIMIT:,} bytes over the measured phone-side limit; Finalize may fail")
        if args.inspect:
            return 0
        if args.max_mb is not None and n > int(args.max_mb*1048576):
            ap.error("plaintext exceeds explicit local --max-mb cap; nothing was subset automatically")
        if projected > MEASURED_FONT0_LIMIT and not args.experimental_over_limit:
            ap.error("measured phone-side limit exceeded; use --trim-hinting for static TrueType, or --experimental-over-limit to build only")
        cfg=jload_config();env=os.environ
        key_path=args.key or env.get("SHFONTPACK_KEY") or cfg.get("key")
        tpl_path=args.template or env.get("SHFONTPACK_TEMPLATE") or cfg.get("template")
        if not key_path:
            bundled_pub=os.path.join(HERE,"keys","sharp_rsa_public.pem")
            if os.path.isfile(bundled_pub):
                key_path=bundled_pub
        key_path=resolve_path(key_path,HERE);tpl_path=resolve_path(tpl_path,HERE)
        if not key_path or not os.path.isfile(key_path):
            ap.error("no local RSA public key: pass --key or configure it")
        if not tpl_path or not os.path.isfile(tpl_path):
            ap.error("no local font template APK: pass --template or configure it")
        pub,priv=load_rsa_key(key_path)
        _,old_name=template_info(tpl_path)
        display=args.display or family
        name=args.name or pick_name(family,len(old_name))
        with open(plain_path,"rb") as file:
            plain=file.read()
        out=os.path.abspath(args.out or os.path.splitext(args.font)[0]+f"_{name}.apk")
        info=build_package(tpl_path,pub,priv,plain,name=name,display=display,out=out)
        verify_package(out,plain,info["aes_key"],priv)
        if info["font0"] != projected:
            raise RuntimeError("encrypted size prediction mismatch")
        print("[ok] exact plaintext round-trip and encrypted size verified")
        print(f"[+] wrote {out} ({human(info['apk'])})")
        print(f"    font name: SHARP_{name}; display: {display}")
        if projected > MEASURED_FONT0_LIMIT:
            print("    EXPERIMENTAL only: package generated, phone-side installation NOT verified.")
        else:
            print("    Install on your own device and verify Font Manager; then select/reboot.")
        if args.install:
            subprocess.run(["adb","install","-r",out],check=True)
        return 0


if __name__ == "__main__":
    sys.exit(main())
