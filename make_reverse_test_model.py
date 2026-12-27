# -*- coding: utf-8 -*-
"""
生成「反面试用」3D 测试模型（与 双卡V1.0外壳 Base 底板尺寸匹配：95.6 x 60.6 mm）
输出：反面试用测试件.stl（二进制） + 反面试用测试件.3mf
包含：底板+安装孔/卡槽、反面限位柱、公差检测墙、孔径规、悬垂斜面、刻字
"""
import math, struct, zipfile, os
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(OUT_DIR, "反面试用")
os.makedirs(OUT_DIR, exist_ok=True)

# ---------------- 基础几何 ----------------
class Mesh:
    def __init__(self):
        self.verts = []   # list of (x,y,z)
        self.tris = []    # list of (i,j,k)

    def add(self, other):
        base = len(self.verts)
        self.verts.extend(other.verts)
        self.tris.extend((i + base, j + base, k + base) for i, j, k in other.tris)

    def signed_volume(self):
        v = 0.0
        for i, j, k in self.tris:
            a, b, c = self.verts[i], self.verts[j], self.verts[k]
            v += (a[0] * (b[1] * c[2] - b[2] * c[1])
                - a[1] * (b[0] * c[2] - b[2] * c[0])
                + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        return v


def _add_quad(m, p0, p1, p2, p3):
    for a, b, c in ((p0, p1, p2), (p0, p2, p3)):
        m.verts.append(a); m.verts.append(b); m.verts.append(c)
        m.tris.append((len(m.verts) - 3, len(m.verts) - 2, len(m.verts) - 1))


def box(x0, y0, x1, y1, z0, z1):
    """轴对齐长方体，法线向外"""
    m = Mesh()
    V = [(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),
         (x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
    _add_quad(m, V[4], V[5], V[6], V[7])  # top
    _add_quad(m, V[0], V[3], V[2], V[1])  # bottom
    _add_quad(m, V[0], V[1], V[5], V[4])  # -y
    _add_quad(m, V[2], V[3], V[7], V[6])  # +y
    _add_quad(m, V[0], V[4], V[7], V[3])  # -x
    _add_quad(m, V[1], V[2], V[6], V[5])  # +x
    return m


def cylinder(cx, cy, r, z0, z1, seg=48):
    m = Mesh()
    for i in range(seg):
        a0 = 2 * math.pi * i / seg
        a1 = 2 * math.pi * (i + 1) / seg
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), z0)
        p1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), z0)
        q0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), z1)
        q1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), z1)
        _add_quad(m, p0, p1, q1, q0)  # side
    c0 = (cx, cy, z0)
    c1 = (cx, cy, z1)
    for i in range(seg):
        a0 = 2 * math.pi * i / seg
        a1 = 2 * math.pi * (i + 1) / seg
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), z1)
        p1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), z1)
        m.verts += [c1, p0, p1]; m.tris.append((len(m.verts)-3, len(m.verts)-2, len(m.verts)-1))  # top
        q0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), z0)
        q1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), z0)
        m.verts += [c0, q1, q0]; m.tris.append((len(m.verts)-3, len(m.verts)-2, len(m.verts)-1))  # bottom
    return m


# ---------------- 2D 三角剖分（带孔多边形，耳切法） ----------------
def _cross(o, a, b):
    return (a[0]-o[0]) * (b[1]-o[1]) - (a[1]-o[1]) * (b[0]-o[0])


def _signed_area(poly):
    s = 0.0
    for i in range(len(poly)):
        x0, y0 = poly[i]; x1, y1 = poly[(i+1) % len(poly)]
        s += x0 * y1 - x1 * y0
    return s / 2.0


def _ensure_ccw(poly):
    return poly if _signed_area(poly) > 0 else poly[::-1]


def _ensure_cw(poly):
    return poly if _signed_area(poly) < 0 else poly[::-1]


def triangulate(outer, holes):
    """带孔多边形剖分：孔桥接 + 耳切法，返回 2D 三角形列表（CCW）"""
    outer = _ensure_ccw(outer)
    holes = [_ensure_cw(h) for h in holes]
    eps = 1e-9
    merged = list(outer)
    for hole in holes:
        # 找最近的一对顶点（孔顶点 <-> 已合并轮廓顶点）做桥接
        best = None
        for hv in hole:
            for ov in merged:
                d = (hv[0] - ov[0])**2 + (hv[1] - ov[1])**2
                if best is None or d < best[0]:
                    best = (d, hv, ov)
        _, hv, ov = best
        idx = merged.index(ov) + 1
        hi = hole.index(hv)
        hole_part = hole[hi + 1:] + hole[:hi]
        # 进入桥 + 孔轮廓 + 返回桥 + 重复外轮廓点（构成零宽切口）
        merged[idx:idx] = [hv, *hole_part, hv, ov]
    idx = list(range(len(merged)))
    tris = []

    def pt_in_tri(p, a, b, c):
        c1 = (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])
        c2 = (c[0]-b[0])*(p[1]-b[1]) - (c[1]-b[1])*(p[0]-b[0])
        c3 = (a[0]-c[0])*(p[1]-c[1]) - (a[1]-c[1])*(p[0]-c[0])
        return c1 > eps and c2 > eps and c3 > eps

    while len(idx) > 3:
        m = len(idx)
        ear = None
        for a in range(m):
            b = (a + 1) % m
            c = (a + 2) % m
            pa, pb, pc = merged[idx[a]], merged[idx[b]], merged[idx[c]]
            if (pb[0]-pa[0])*(pc[1]-pa[1]) - (pb[1]-pa[1])*(pc[0]-pa[0]) <= eps:
                continue  # 退化/凹角
            bad = False
            for j in range(m):
                if j in (a, b, c):
                    continue
                if pt_in_tri(merged[idx[j]], pa, pb, pc):
                    bad = True
                    break
            if not bad:
                ear = (a, b, c)
                break
        if ear is None:
            raise RuntimeError("三角剖分失败：无法找到耳朵（检查孔位是否重叠）")
        a, b, c = ear
        tris.append((merged[idx[a]], merged[idx[b]], merged[idx[c]]))
        idx.pop(b)
    tris.append((merged[idx[0]], merged[idx[1]], merged[idx[2]]))
    return tris


def rounded_rect(x0, y0, x1, y1, r):
    """圆角矩形外轮廓（顺时针），角弧之间由直边自然连接"""
    seg = 16
    arcs = ((x1-r, y1-r, math.pi/2, 0),          # 右上弧（顶 -> 右，顺时针）
            (x1-r, y0+r, 0, -math.pi/2),          # 右下弧（右 -> 底）
            (x0+r, y0+r, -math.pi/2, -math.pi),   # 左下弧（底 -> 左）
            (x0+r, y1-r, -math.pi, -3*math.pi/2))  # 左上弧（左 -> 顶）
    pts = []
    for cx, cy, a0, a1 in arcs:
        for i in range(seg + 1):
            a = a0 + (a1-a0) * i / seg
            pts.append((cx + r*math.cos(a), cy + r*math.sin(a)))
    return pts


def circle(cx, cy, r, seg=40):
    return [(cx + r*math.cos(2*math.pi*i/seg), cy + r*math.sin(2*math.pi*i/seg)) for i in range(seg)]


def extrude(tris2d, z0, z1):
    m = Mesh()
    for a, b, c in tris2d:
        a0 = (a[0], a[1], z0); b0 = (b[0], b[1], z0); c0 = (c[0], c[1], z0)
        a1 = (a[0], a[1], z1); b1 = (b[0], b[1], z1); c1 = (c[0], c[1], z1)
        for p0, p1, q1, q0 in ((a0, b0, b1, a1), (b0, c0, c1, b1), (c0, a0, a1, c1)):
            _add_quad(m, p0, p1, q1, q0)
        # 底面（法线向下，反向绕序）
        m.verts += [a0, c0, b0]; m.tris.append((len(m.verts)-3, len(m.verts)-2, len(m.verts)-1))
        # 顶面（法线向上）
        m.verts += [a1, b1, c1]; m.tris.append((len(m.verts)-3, len(m.verts)-2, len(m.verts)-1))
    return m


# ---------------- 刻字（PIL 栅格化 -> 矩形块） ----------------
def text_boxes(text, font_path, target_h_mm, pixel_mm, z0, z1, ox=0.0, oy=0.0):
    """返回 Mesh：栅格文字 -> 连通域外接矩形 -> 凸台，ox/oy 为摆放偏移"""
    font = ImageFont.truetype(font_path, 160)
    img = Image.new("1", (1400, 300), 0)
    d = ImageDraw.Draw(img)
    d.text((10, 20), text, fill=1, font=font)
    bbox = d.textbbox((10, 20), text, font=font)
    crop = img.crop((bbox[0], bbox[1], bbox[2], bbox[3]))
    w, h = crop.size
    # 像素 -> mm
    px_to_mm = target_h_mm / h
    # 连通域
    px = crop.load()
    seen = set()
    comps = []
    from collections import deque
    for yy in range(h):
        for xx in range(w):
            if px[xx, yy] and (xx, yy) not in seen:
                q = deque([(xx, yy)]); seen.add((xx, yy))
                xs = []; ys = []
                while q:
                    cx_, cy_ = q.popleft(); xs.append(cx_); ys.append(cy_)
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            nx_, ny_ = cx_+dx, cy_+dy
                            if 0 <= nx_ < w and 0 <= ny_ < h and px[nx_, ny_] and (nx_, ny_) not in seen:
                                seen.add((nx_, ny_)); q.append((nx_, ny_))
                comps.append((min(xs), min(ys), max(xs)+1, max(ys)+1))
    mesh = Mesh()
    # 原点放在文字中心，再叠加摆放偏移
    ox_ = -w * px_to_mm / 2 + ox
    oy_ = -h * px_to_mm / 2 + oy
    for (x0, y0, x1, y1) in comps:
        bx0 = ox_ + x0 * px_to_mm - pixel_mm/2
        bx1 = ox_ + x1 * px_to_mm + pixel_mm/2
        by0 = oy_ + y0 * px_to_mm - pixel_mm/2
        by1 = oy_ + y1 * px_to_mm + pixel_mm/2
        mesh.add(box(bx0, by0, bx1, by1, z0, z1))
    return mesh


# ---------------- 主体组装 ----------------
W, H, T = 95.6, 60.6, 3.0        # 底板尺寸/厚度（与 Base 一致）
m = Mesh()

# 1) 底板：圆角矩形 + 过孔（4 个安装孔、卡槽、Ø6 检查孔）
outer = rounded_rect(0, 0, W, H, 6)
holes = []
for sx, sy in ((8.0, 8.0), (W-8.0, 8.0), (8.0, H-8.0), (W-8.0, H-8.0)):
    holes.append(circle(sx, sy, 1.75))                    # M2.5 安装孔
holes.append([(28, 30.3-4.5), (28+55, 30.3-4.5), (28+55, 30.3+4.5), (28, 30.3+4.5)])  # 卡槽（孔为 CW 时函数会纠正）
holes.append(circle(88, 44, 3.0))                        # Ø6 检查孔
plate_tris = triangulate(outer, holes)
m.add(extrude(plate_tris, 0, T))

# 2) 反面限位柱：沿四边分布（模拟与盖板配合的反面定位特征）
boss_pos = [(20, 5.5, 3), (47.8, 5.5, 3), (75.6, 5.5, 3),
            (4.5, 20, 3), (4.5, 30.3, 3), (91.1, 24, 3), (91.1, 30.3, 3)]
for bx, by, bz in boss_pos:
    m.add(cylinder(bx, by, 2.5, bz, bz + 2.0))

# 3) 公差检测墙：0.4 / 0.6 / 0.8 / 1.0 / 1.2 / 2.0 / 3.0 mm
wall_thicknesses = [0.4, 0.6, 0.8, 1.0, 1.2, 2.0, 3.0]
wx0, wy0 = 8.0, 10.0
for i, t in enumerate(wall_thicknesses):
    m.add(box(wx0 + i * 4.2, wy0, wx0 + i * 4.2 + t, wy0 + 15.0, T, T + 3.0))

# 4) 孔径规：Ø1~Ø10 检测圆柱（高 2mm），按半径自动留 1mm 间隙排布
peg_d = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0]
py0 = 16.0
px = 38.0
for d in peg_d:
    r = d / 2.0
    m.add(cylinder(px + r, py0, r, T, T + 2.0))
    px += 2 * r + 1.0   # 下一个圆柱：留 1mm 间隙

def prism_y(poly, y0, y1):
    """将 (x,z) 平面上的多边形沿 Y 拉伸成棱柱（poly 为 CCW）"""
    pm = Mesh()
    n = len(poly)
    for i in range(n):
        a = poly[i]; b = poly[(i + 1) % n]
        a0 = (a[0], y0, a[1]); b0 = (b[0], y0, b[1])
        a1 = (a[0], y1, a[1]); b1 = (b[0], y1, b[1])
        # 侧面：两个三角形，法线向外
        pm.verts += [a0, b1, b0]; pm.tris.append((len(pm.verts)-3, len(pm.verts)-2, len(pm.verts)-1))
        pm.verts += [a0, a1, b1]; pm.tris.append((len(pm.verts)-3, len(pm.verts)-2, len(pm.verts)-1))
    # 端盖
    for i in range(1, n - 1):
        a = poly[0]; b = poly[i]; c = poly[i + 1]
        a0 = (a[0], y0, a[1]); b0 = (b[0], y0, b[1]); c0 = (c[0], y0, c[1])
        pm.verts += [a0, b0, c0]; pm.tris.append((len(pm.verts)-3, len(pm.verts)-2, len(pm.verts)-1))  # y0 端（-y 法线）
        a1 = (a[0], y1, a[1]); b1 = (b[0], y1, b[1]); c1 = (c[0], y1, c[1])
        pm.verts += [a1, c1, b1]; pm.tris.append((len(pm.verts)-3, len(pm.verts)-2, len(pm.verts)-1))  # y1 端（+y 法线）
    return pm

# 5) 悬垂斜面：0° -> 55° 渐变楔体（从底板表面起坡，测试悬垂打印）
rx0, ry0, rx1, ry1 = 56, 24, 71, 30
rwall = 2.0                       # x0 端起始立壁高度
rrise = rwall + (rx1 - rx0) * math.tan(math.radians(55))  # 55° 斜面
wedge_poly = [(rx0, T), (rx1, T), (rx1, T + rrise), (rx0, T + rwall)]  # (x,z) CCW
m.add(prism_y(wedge_poly, ry0, ry1))

# 6) 刻字（反面试用 / REVERSE TEST）
font_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "字体", "SimHei.ttf")
if os.path.exists(font_path):
    t1 = text_boxes("反面试用", font_path, 7.0, 0.35, T, T + 0.6, ox=47.8, oy=40.0)
    m.add(t1)
    t2 = text_boxes("REVERSE TEST 2026.12", font_path, 2.8, 0.25, T, T + 0.4, ox=47.8, oy=47.0)
    m.add(t2)

# ---------------- 校验 ----------------
assert all(len(v) == 3 and all(math.isfinite(x) for x in v) for v in m.verts)
vol = m.signed_volume()
assert vol > 0, f"法线方向异常，有向体积 = {vol}"
print(f"顶点数: {len(m.verts)}  三角面数: {len(m.tris)}  有向体积: {vol:.1f} mm^3")

# ---------------- 导出二进制 STL ----------------
def write_stl(path):
    with open(path, "wb") as f:
        f.write(b"reverse-test-model".ljust(80, b"\0"))
        f.write(struct.pack("<I", len(m.tris)))
        for i, j, k in m.tris:
            a, b, c = m.verts[i], m.verts[j], m.verts[k]
            ux, uy, uz = b[0]-a[0], b[1]-a[1], b[2]-a[2]
            vx, vy, vz = c[0]-a[0], c[1]-a[1], c[2]-a[2]
            nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx
            nlen = math.sqrt(nx*nx + ny*ny + nz*nz) or 1.0
            f.write(struct.pack("<3f", nx/nlen, ny/nlen, nz/nlen))
            for p in (a, b, c):
                f.write(struct.pack("<3f", *p))
            f.write(struct.pack("<H", 0))

# ---------------- 导出 3MF ----------------
def write_3mf(path):
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
           ' <metadata name="Application">arena-agent</metadata>',
           ' <metadata name="Title">反面试用测试件</metadata>',
           ' <resources>',
           '  <object id="1" type="model">',
           '   <mesh>',
           '    <vertices>']
    for v in m.verts:
        xml.append(f'     <vertex x="{v[0]:.5f}" y="{v[1]:.5f}" z="{v[2]:.5f}"/>')
    xml.append('    </vertices>')
    xml.append('    <triangles>')
    for i, j, k in m.tris:
        xml.append(f'     <triangle v1="{i}" v2="{j}" v3="{k}"/>')
    xml += ['    </triangles>', '   </mesh>', '  </object>', ' </resources>', ' <build>',
            '  <item objectid="1"/>', ' </build>', '</model>']
    model_xml = "\n".join(xml)
    ct = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            '</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model_xml)

stl_path = os.path.join(OUT_DIR, "反面试用测试件.stl")
mf_path = os.path.join(OUT_DIR, "反面试用测试件.3mf")
write_stl(stl_path)
write_3mf(mf_path)
print("已生成:", stl_path)
print("已生成:", mf_path)
