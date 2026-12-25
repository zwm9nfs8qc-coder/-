#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 Base/Lid 的 STL 生成拓竹 Bambu Studio 可直接打开打印的 3MF 排版工程。

流程：
  1. 读取并校验两个 STL（封闭、流形、法线朝外、平底在 z=0）
  2. 按打印方向把 Base 与 Lid 平放在同一打印盘上（前 Base 后 Lid，间隙 6mm），
     整组以 (90, 90) 为中心 —— 同时兼容 180x180mm (A1 mini) 与 256x256mm (A1/P1/X1)
  3. 输出标准 3MF（Bambu Studio 直接打开 → 切片 → 打印）
  4. 渲染俯视排版预览 PNG，并用 lib3mf（Bambu Studio 同款解析引擎）复验
"""
import os
import struct
import zipfile
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CASE_DIR = os.path.join(ROOT, "双卡V1.0外壳")
BASE_STL = os.path.join(CASE_DIR, "Base(1).stl")
LID_STL = os.path.join(CASE_DIR, "Lid(1).stl")
# 注意：这是“纯标准 3MF”（通用格式），MakerWorld 会拒绝（要求 Bambu Studio 生成）。
# 拓竹上传请用 make_bambu_3mf.py 的输出 双卡V1.0外壳_可直接打印.3mf。
OUT_3MF = os.path.join(CASE_DIR, "双卡V1.0外壳_通用标准3mf.3mf")
OUT_PNG = os.path.join(CASE_DIR, "排版预览.png")

GAP_MM = 6.0                 # 两零件在盘上的间隙
GROUP_CX, GROUP_CY = 90.0, 90.0  # 排版组中心 (兼容最小 180x180 打印盘)
PLATE_FULL = 256             # A1 / P1 / X1 系列
PLATE_MINI = 180             # A1 mini


# ---------------------------------------------------------------- mesh utils
def read_stl(path):
    with open(path, "rb") as f:
        header = f.read(80)
        (n,) = struct.unpack("<I", f.read(4))
        data = f.read()
    if len(data) != n * 50:
        raise ValueError("%s: STL 长度与三角形数不符" % path)
    tris = []
    off = 0
    for _ in range(n):
        v = struct.unpack("<12f", data[off : off + 48])
        off += 50
        tris.append(tuple(tuple(v[3 + 3 * k : 6 + 3 * k]) for k in range(3)))
    return header, tris


def index_mesh(tris, ndigits=4):
    """三角形汤 -> 索引网格（坐标按 0.0001mm 取整去重，消除 float32 噪声）"""
    key2idx = {}
    verts = []
    faces = []
    for t in tris:
        fi = []
        for p in t:
            key = tuple((round(c, ndigits) + 0.0) for c in p)  # +0.0 消除 -0.0
            i = key2idx.get(key)
            if i is None:
                i = len(verts)
                key2idx[key] = i
                verts.append(key)
            fi.append(i)
        faces.append(tuple(fi))
    return verts, faces


def validate_mesh(name, verts, faces):
    """封闭性 / 流形 / 方向一致性 / 体积朝向 / 贴地检查"""
    for fi in faces:
        if len(set(fi)) < 3:
            raise ValueError("%s: 存在退化三角形 %s" % (name, fi))

    directed = defaultdict(int)
    undirected = defaultdict(int)
    for a, b, c in faces:
        for e in ((a, b), (b, c), (c, a)):
            directed[e] += 1
            key = (e[0], e[1]) if e[0] < e[1] else (e[1], e[0])
            undirected[key] += 1
    bad_dir = [e for e, n in directed.items() if n != 1]
    bad_und = [e for e, n in undirected.items() if n != 2]
    if bad_dir or bad_und:
        raise ValueError(
            "%s: 网格非流形/有破面 (方向边异常 %d, 无向边异常 %d)"
            % (name, len(bad_dir), len(bad_und))
        )

    vol = 0.0
    for fi in faces:
        a, b, c = (verts[i] for i in fi)
        vol += (
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
        ) / 6.0
    if vol <= 0:
        raise ValueError("%s: 法线朝内 (体积 %g <= 0)" % (name, vol))

    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    bbox = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
    if abs(bbox[2]) > 1e-6:
        raise ValueError("%s: 底面不在 z=0 (zmin=%g)，不能直接平放打印" % (name, bbox[2]))
    return {"volume": vol, "bbox": bbox, "n_verts": len(verts), "n_faces": len(faces)}


# ---------------------------------------------------------------- 3mf output
def _n(v, nd=6):
    s = ("%." + str(nd) + "f") % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""

RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model"/>
</Relationships>
"""


def model_xml(parts):
    """parts: [(name, verts, faces, tx, ty, tz), ...] -> 3dmodel.model 文本"""
    out = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append(
        '<model unit="millimeter" xml:lang="zh-CN" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
    )
    out.append("<metadata name=\"Title\">双卡V1.0外壳 可直接打印排版</metadata>")
    out.append(
        "<metadata name=\"Description\">Base 与 Lid 已按打印方向平放并居中排布，"
        "可直接在 Bambu Studio 中打开切片打印</metadata>"
    )
    out.append("<resources>")
    # 注意: lib3mf (Bambu Studio 引擎) 对 <object> 的 name 属性报
    # "Invalid Attribute in namespace"，故此处只写核心规范允许的属性；
    # 对象改名请在 Bambu Studio 内进行。
    for oid, (_name, verts, faces, _tx, _ty, _tz) in enumerate(parts, start=1):
        out.append('<object id="%d" type="model">' % oid)
        out.append("<mesh><vertices>")
        for x, y, z in verts:
            out.append('<vertex x="%s" y="%s" z="%s"/>' % (_n(x, 4), _n(y, 4), _n(z, 4)))
        out.append("</vertices><triangles>")
        for a, b, c in faces:
            out.append('<triangle v1="%d" v2="%d" v3="%d"/>' % (a, b, c))
        out.append("</triangles></mesh>")
        out.append("</object>")
    out.append("</resources>")
    out.append("<build>")
    for oid, (_name, _v, _f, tx, ty, tz) in enumerate(parts, start=1):
        # 注意: 不要加 printable="1" —— lib3mf (Bambu Studio 引擎) 会报
        # "Invalid Attribute in namespace" 警告; 不写该属性即为默认可打印。
        out.append(
            '<item objectid="%d" transform="1 0 0 0 1 0 0 0 1 %s %s %s"/>'
            % (oid, _n(tx), _n(ty), _n(tz))
        )
    out.append("</build>")
    out.append("</model>")
    return "\n".join(out)


def write_3mf(path, parts):
    xml = model_xml(parts)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        # [Content_Types].xml 按 OPC 惯例放第一个条目
        z.writestr("[Content_Types].xml", CONTENT_TYPES.encode("utf-8"))
        z.writestr("_rels/.rels", RELS.encode("utf-8"))
        z.writestr("3D/3dmodel.model", xml.encode("utf-8"))


# ---------------------------------------------------------------- preview png
def render_preview(path, placements, sizes):
    from PIL import Image, ImageDraw, ImageFont

    ss = 2                      # 超采样倍数
    s = 4                       # 最终 px/mm
    p = s * ss
    pad_l = pad_r = 24 * ss
    pad_t = 56 * ss
    pad_b = 74 * ss
    W = pad_l + PLATE_FULL * p + pad_r
    H = pad_t + PLATE_FULL * p + pad_b
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    def px(x, y):               # 板坐标 -> 图像坐标（y 翻转，前缘在下）
        return (pad_l + x * p, pad_t + (PLATE_FULL - y) * p)

    # 256 板
    d.rectangle([px(0, PLATE_FULL), px(PLATE_FULL, 0)], fill="#f2f4f7", outline="#8a919c", width=2 * ss)
    # 180 板（虚线）
    step_on, step_off, = 10 * ss, 7 * ss
    def dashed(p0, p1):
        import math
        x0, y0 = p0; x1, y1 = p1
        L = math.hypot(x1 - x0, y1 - y0)
        if L == 0: return
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        t = 0.0
        draw_on = True
        while t < L:
            seg = (step_on if draw_on else step_off)
            t2 = min(t + seg, L)
            if draw_on:
                d.line([x0 + ux * t, y0 + uy * t, x0 + ux * t2, y0 + uy * t2],
                       fill="#b7bdc6", width=ss)
            t = t2
            draw_on = not draw_on
    a, b = px(0, PLATE_MINI), px(PLATE_MINI, 0)
    dashed((a[0], a[1]), (b[0], a[1]))
    dashed((b[0], a[1]), (b[0], b[1]))
    dashed((b[0], b[1]), (a[0], b[1]))
    dashed((a[0], b[1]), (a[0], a[1]))

    # 零件俯视轮廓（投影全部三角形，同色描边盖住接缝）
    colors = {"Base": "#4a86c8", "Lid": "#e8923a"}
    for name, verts, faces, tx, ty, _tz in placements:
        col = colors[name]
        for fi in faces:
            pts = [px(verts[i][0] + tx, verts[i][1] + ty) for i in fi]
            d.polygon(pts, fill=col, outline=col)

    img = img.resize((W // ss, H // ss), Image.LANCZOS)
    d = ImageDraw.Draw(img)

    def font(size, bold=False):
        f = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else "")
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            return ImageFont.load_default()

    d.text((pad_l // ss, 8), "3MF print layout - Dual-card V1.0 case (Bambu Studio ready)",
           fill="#20242a", font=font(16, bold=True))
    d.rectangle([pad_l // ss, 34, pad_l // ss + 14, 48], fill=colors["Base"])
    d.text((pad_l // ss + 20, 33), "Base 95.6 x 60.6 x 8.7 mm (bottom on plate)",
           fill="#20242a", font=font(13))
    x2 = pad_l // ss + 330
    d.rectangle([x2, 34, x2 + 14, 48], fill=colors["Lid"])
    d.text((x2 + 20, 33), "Lid 96.2 x 60.6 x 7.1 mm (outer face on plate)",
           fill="#20242a", font=font(13))
    yb = H // ss - 26
    d.text((pad_l // ss, yb),
           "solid outline: 256 x 256 mm plate (A1/P1/X1)    dashed: 180 x 180 mm (A1 mini)",
           fill="#5a616b", font=font(13))
    img.save(path)


# ---------------------------------------------------------------- lib3mf check
def verify_with_lib3mf(path):
    try:
        import lib3mf
    except ImportError:
        print("  (未安装 lib3mf，跳过引擎复验)")
        return
    wrapper = lib3mf.get_wrapper()
    model = wrapper.CreateModel()
    reader = model.QueryReader("3mf")
    reader.ReadFromFile(path)
    nwarn = reader.GetWarningCount()
    for i in range(nwarn):
        print("  warning[%d]: %s" % (i, reader.GetWarning(i)))
    nobj = 0
    it = model.GetMeshObjects()
    while it.MoveNext():
        obj = it.GetCurrentMeshObject()
        nobj += 1
        print("  object: verts=%d tris=%d" % (obj.GetVertexCount(), obj.GetTriangleCount()))
    nitem = 0
    bit = model.GetBuildItems()
    while bit.MoveNext():
        nitem += 1
    print("  lib3mf: objects=%d build_items=%d warnings=%d" % (nobj, nitem, nwarn))
    if nwarn or nobj != 2 or nitem != 2:
        raise SystemExit("lib3mf 复验失败")


# ---------------------------------------------------------------- main
def load(name, path):
    _hdr, tris = read_stl(path)
    verts, faces = index_mesh(tris)
    info = validate_mesh(name, verts, faces)
    print(
        "  %-5s tris=%-6d verts=%-6d volume=%8.1f mm^3  bbox=%.1fx%.1fx%.1f  OK"
        % (
            name,
            info["n_faces"],
            info["n_verts"],
            info["volume"],
            info["bbox"][3] - info["bbox"][0],
            info["bbox"][4] - info["bbox"][1],
            info["bbox"][5] - info["bbox"][2],
        )
    )
    return verts, faces, info


def main():
    print("[1/4] 读取并校验网格 ...")
    base_v, base_f, base_i = load("Base", BASE_STL)
    lid_v, lid_f, lid_i = load("Lid", LID_STL)

    print("[2/4] 计算排版 ...")
    bw = base_i["bbox"][3] - base_i["bbox"][0]
    bh = base_i["bbox"][4] - base_i["bbox"][1]
    lw = lid_i["bbox"][3] - lid_i["bbox"][0]
    lh = lid_i["bbox"][4] - lid_i["bbox"][1]
    group_w = max(bw, lw)
    group_h = bh + GAP_MM + lh

    # 每个零件的平移：XY 居中到排版组，Z 贴地
    def center_tx(info):
        return GROUP_CX - (info["bbox"][0] + info["bbox"][3]) / 2.0

    base_tx = center_tx(base_i)
    lid_tx = center_tx(lid_i)
    base_ty = GROUP_CY - group_h / 2.0
    lid_ty = base_ty + bh + GAP_MM

    placements = [
        ("Base", base_v, base_f, base_tx, base_ty, -base_i["bbox"][2]),
        ("Lid", lid_v, lid_f, lid_tx, lid_ty, -lid_i["bbox"][2]),
    ]
    minx = min(base_tx + base_i["bbox"][0], lid_tx + lid_i["bbox"][0])
    maxx = max(base_tx + base_i["bbox"][3], lid_tx + lid_i["bbox"][3])
    miny = min(base_ty + base_i["bbox"][1], lid_ty + lid_i["bbox"][1])
    maxy = max(base_ty + base_i["bbox"][4], lid_ty + lid_i["bbox"][4])
    fits = maxx <= PLATE_MINI and maxy <= PLATE_MINI
    print(
        "  Base @ (%.2f, %.2f)  Lid @ (%.2f, %.2f)  group %.1f x %.1f mm  边界 [%.1f..%.1f] x [%.1f..%.1f]"
        % (base_tx, base_ty, lid_tx, lid_ty, group_w, group_h, minx, maxx, miny, maxy)
    )
    print("  兼容 180x180 (A1 mini): %s   兼容 256x256 (A1/P1/X1): %s"
          % ("是" if fits else "否", "是" if maxx <= PLATE_FULL and maxy <= PLATE_FULL else "否"))

    print("[3/4] 写 3MF ...")
    write_3mf(OUT_3MF, placements)
    size_mb = os.path.getsize(OUT_3MF) / 1e6
    print("  %s (%.2f MB)" % (os.path.relpath(OUT_3MF, ROOT), size_mb))

    print("[4/4] 渲染预览并用 lib3mf 复验 ...")
    render_preview(OUT_PNG, placements, None)
    print("  %s" % os.path.relpath(OUT_PNG, ROOT))
    verify_with_lib3mf(OUT_3MF)
    print("完成 ✔")


if __name__ == "__main__":
    main()
