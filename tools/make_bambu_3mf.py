#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Bambu Studio 工程格式的 3MF —— 拓竹 MakerWorld 要求“由 Bambu Studio 生成”的那种文件。

与 make_print_3mf.py（纯标准 3MF，MakerWorld 会拒绝）不同，本脚本逐字节复刻
Bambu Studio「保存项目」的输出结构（依据官方源码 src/libslic3r/Format/bbs_3mf.cpp）：

  [Content_Types].xml                       与 Bambu 完全一致的4个 Default
  _rels/.rels                               rel-1 模型 + rel-2/4/5 缩略图
  3D/3dmodel.model                          xmlns:p 生产扩展、BambuStudio:3mfVersion=1、
                                            每物体一个 components + p:path
  3D/_rels/3dmodel.model.rels               指向 Objects/object_N.model
  3D/Objects/object_1.model | object_2      网格（顶点为原始坐标，%.9g 输出）
  Metadata/project_settings.config          真实 Bambu CLI 导出的565键配置
                                            （tools/bambu_profiles/x1c.json）+ 工程后处理
  Metadata/model_settings.config            object/part/plate/mesh_stat 结构
  Metadata/slice_info.config                未切片时仅 header
  Metadata/filament_sequence.json           {"plate_1":{"sequence":[],...}}
  Metadata/plate_1.png + plate_1_small.png  512/128 缩略图（.rels 会引用）

project_settings.config 以 lego-to-bambu 用真实 Bambu Studio CLI 导出的 a1.json
（563键）为骨架，再用 BambuStudio 官方仓库系统 profile 的展平值覆盖修正
（修掉 CLI 未展平导致的默认值污染），最后写入工程计算键与单色单盘后处理。
tools/bambu_profiles/BBL 是 A1 所需 profile 继承链的闭包（来自
bambulab/BambuStudio v02.09.02.62）。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from make_print_3mf import BASE_STL, LID_STL, index_mesh, read_stl, validate_mesh, _n  # noqa: E402

CASE_DIR = os.path.join(ROOT, "双卡V1.0外壳")
OUT_3MF = os.path.join(CASE_DIR, "双卡V1.0外壳_可直接打印.3mf")
PROFILE_TEMPLATE = os.path.join(HERE, "bambu_profiles", "a1.json")
PRINTER = "Bambu Lab A1 0.4 nozzle"
PROCESS = "0.20mm Standard @BBL A1"
FILAMENT = "Bambu PLA Basic @BBL A1"

# ---- 与 tools/bambu_profiles 中 profile 一致的 Bambu Studio 正式版 ----
VERSION = "02.09.02.62"
APPLICATION = "BambuStudio-" + VERSION
PROFILES_ROOT = os.path.join(HERE, "bambu_profiles", "BBL")
# profile 文件里的元数据键，不是打印配置（Bambu 写 project_settings 时也不含）
PROFILE_META = ("name", "type", "from", "instantiation", "inherits", "include", "setting_id")

# ---- 排版（与 make_print_3mf 相同：整组以 (90,90) 为中心，兼容180/256板） ----
GAP_MM = 6.0
GROUP_CX, GROUP_CY = 90.0, 90.0

# ---- bbs_3mf.cpp 中的常量 ----
OBJECT_UUID_SUFFIX = "-61cb-4c03-9d28-80fed5dfa1dc"
SUB_OBJECT_UUID_SUFFIX = "-81cb-4c03-9d28-80fed5dfa1dc"
COMPONENT_UUID_SUFFIX = "-b206-40ff-9872-83e8017abed1"
BUILD_UUID = "2c7c17d8-22b5-4d84-8835-1976022ea369"
BUILD_UUID_SUFFIX = "-b1ec-4553-aec9-835e5b724bb4"

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    ' <Default Extension="png" ContentType="image/png"/>\n'
    ' <Default Extension="gcode" ContentType="text/x.gcode"/>\n'
    "</Types>"
)

# _rels/.rels（export_plate_idx=-1、无封面数据时 Bambu 的输出；rel-5 行原文无前导空格）
ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    ' <Relationship Target="/Metadata/plate_1.png" Id="rel-2" '
    'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>\n'
    ' <Relationship Target="/Metadata/plate_1.png" Id="rel-4" '
    'Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-middle"/>\n'
    '<Relationship Target="/Metadata/plate_1_small.png" Id="rel-5" '
    'Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-small"/>\n'
    "</Relationships>"
)


def hx(v: int) -> str:
    """hex_wrap<uint32>：8位小写补零"""
    return "%08x" % (v & 0xFFFFFFFF)


def g9(v: float) -> str:
    """Bambu 顶点输出：%.9g"""
    return "%.9g" % v


def load_mesh(stl_path: str):
    _hdr, tris = read_stl(stl_path)
    verts, faces = index_mesh(tris)
    info = validate_mesh(os.path.basename(stl_path), verts, faces)
    return verts, faces, info


def layout():
    base_v, base_f, base_i = load_mesh(BASE_STL)
    lid_v, lid_f, lid_i = load_mesh(LID_STL)
    bw = round(base_i["bbox"][3] - base_i["bbox"][0], 1)
    bh = round(base_i["bbox"][4] - base_i["bbox"][1], 1)
    lw = round(lid_i["bbox"][3] - lid_i["bbox"][0], 1)
    lh = round(lid_i["bbox"][4] - lid_i["bbox"][1], 1)
    group_h = bh + GAP_MM + lh
    parts = [
        # name, verts, faces, tx, ty, tz, stl 名, 三角形数
        dict(name="Base", verts=base_v, faces=base_f, info=base_i,
             tx=GROUP_CX - bw / 2, ty=GROUP_CY - group_h / 2, tz=-base_i["bbox"][2],
             stl=os.path.basename(BASE_STL)),
        dict(name="Lid", verts=lid_v, faces=lid_f, info=lid_i,
             tx=GROUP_CX - lw / 2, ty=GROUP_CY - group_h / 2 + bh + GAP_MM, tz=-lid_i["bbox"][2],
             stl=os.path.basename(LID_STL)),
    ]
    return parts


# ------------------------------------------------------------------ model XML
def model_root_open() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
        'requiredextensions="p">\n'
    )


def main_model_xml(parts) -> str:
    """3D/3dmodel.model：仅 components + build，网格在子文件里（SplitModel|ShareMesh）"""
    today = datetime.datetime.utcnow().strftime("%Y-%m-%d")
    meta = [
        ("Application", APPLICATION),
        ("BambuStudio:3mfVersion", "1"),
        ("Copyright", ""),
        ("CreationDate", today),
        ("Description", ""),
        ("Designer", ""),
        ("DesignerCover", ""),
        ("DesignerUserId", ""),
        ("License", ""),
        ("ModificationDate", today),
        ("Origin", ""),
        ("ProfileCover", ""),
        ("ProfileDescription", ""),
        ("ProfileTitle", ""),
        ("Title", ""),
    ]  # std::map 按 key 排序
    out = [model_root_open()]
    for k, v in meta:
        out.append(' <metadata name="%s">%s</metadata>\n' % (k, v))
    out.append(" <resources>\n")
    # 对象 ID 规则（bbs_3mf.cpp）：物体 i（1基）volume 从 1 开始逐个占号，
    # object_id = 起始 + volume 数 → 首个单体积物体：volume=1, object=2；第二个：3/4
    for i, p in enumerate(parts):
        backup = i + 1                    # get_object_backup_id：新模型顺序分配
        obj_id = 2 * (i + 1)              # object_data.object_id
        vol_id = 2 * i + 1                # 组件/子文件里的 volume id
        out.append(
            '  <object id="%d" p:UUID="%s-%s" type="model">\n'
            % (obj_id, hx(backup), OBJECT_UUID_SUFFIX)
        )
        out.append("   <components>\n")
        out.append(
            '    <component p:path="/3D/Objects/object_%d.model" objectid="%d" '
            'p:UUID="%s%s" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n'
            % (backup, vol_id, hx(backup << 16), COMPONENT_UUID_SUFFIX)
        )
        out.append("   </components>\n")
        out.append("  </object>\n")
    out.append(" </resources>\n")
    out.append(' <build p:UUID="%s">\n' % BUILD_UUID)
    for i, p in enumerate(parts):
        obj_id = 2 * (i + 1)
        out.append(
            '  <item objectid="%d" p:UUID="%s-%s" transform="1 0 0 0 1 0 0 0 1 %s %s %s" printable="1"/>\n'
            % (obj_id, hx(obj_id), BUILD_UUID_SUFFIX, _n(p["tx"]), _n(p["ty"]), _n(p["tz"]))
        )
    out.append(" </build>\n")
    out.append("</model>\n")
    return "".join(out)


def sub_model_xml(part, vol_id: int, backup: int) -> str:
    """3D/Objects/object_N.model：单个 volume 的网格"""
    out = [model_root_open()]
    out.append(' <metadata name="BambuStudio:3mfVersion">1</metadata>\n')
    out.append(" <resources>\n")
    out.append(
        '  <object id="%d" p:UUID="%s%s" type="model">\n'
        % (vol_id, hx(backup << 16), SUB_OBJECT_UUID_SUFFIX)
    )
    out.append("   <mesh>\n    <vertices>\n")
    for x, y, z in part["verts"]:
        out.append('     <vertex x="%s" y="%s" z="%s"/>\n' % (g9(x), g9(y), g9(z)))
    out.append("    </vertices>\n    <triangles>\n")
    for a, b, c in part["faces"]:
        out.append('     <triangle v1="%d" v2="%d" v3="%d"/>\n' % (a, b, c))
    out.append("    </triangles>\n   </mesh>\n  </object>\n")
    out.append(" </resources>\n")
    out.append(" <build/>\n")
    out.append("</model>\n")
    return "".join(out)


def model_rels_xml(parts) -> str:
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>\n',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n',
    ]
    for i in range(len(parts)):
        out.append(
            ' <Relationship Target="/3D/Objects/object_%d.model" Id="rel-%d" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
            % (i + 1, i + 1)
        )
    out.append("</Relationships>")
    return "".join(out)


# ------------------------------------------------------- model_settings.config
def model_settings_xml(parts, bed_type: str) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n', "<config>\n"]
    for i, p in enumerate(parts):
        backup = i + 1
        obj_id = 2 * (i + 1)
        vol_id = 2 * i + 1
        nfaces = p["info"]["n_faces"]
        out.append('  <object id="%d">\n' % obj_id)
        out.append('    <metadata key="name" value="%s"/>\n' % p["name"])
        out.append('    <metadata key="extruder" value="1"/>\n')
        out.append('    <metadata face_count="%d"/>\n' % nfaces)  # Bambu 原样输出
        out.append('    <part id="%d" subtype="normal_part">\n' % vol_id)
        out.append('      <metadata key="name" value="%s"/>\n' % p["name"])
        out.append(
            '      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
        )
        out.append('      <metadata key="source_file" value="%s"/>\n' % p["stl"])
        out.append('      <metadata key="source_object_id" value="0"/>\n')
        out.append('      <metadata key="source_volume_id" value="0"/>\n')
        out.append('      <metadata key="source_offset_x" value="0"/>\n')
        out.append('      <metadata key="source_offset_y" value="0"/>\n')
        out.append('      <metadata key="source_offset_z" value="0"/>\n')
        out.append(
            '      <mesh_stat face_count="%d" edges_fixed="0" degenerate_facets="0" '
            'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n' % nfaces
        )
        out.append("    </part>\n")
        out.append("  </object>\n")
    out.append("  <plate>\n")
    out.append('    <metadata key="plater_id" value="1"/>\n')
    out.append('    <metadata key="plater_name" value="Plate 1"/>\n')
    out.append('    <metadata key="lock" value="false"/>\n')
    out.append('    <metadata key="bed_type" value="%s"/>\n' % bed_type)
    out.append('    <metadata key="thumbnail_file" value="Metadata/plate_1.png"/>\n')
    for i, p in enumerate(parts):
        out.append("    <model_instance>\n")
        out.append('      <metadata key="object_id" value="%d"/>\n' % (2 * (i + 1)))
        out.append('      <metadata key="instance_id" value="0"/>\n')
        out.append('      <metadata key="identify_id" value="%d"/>\n' % (i + 1))
        out.append("    </model_instance>\n")
    out.append("  </plate>\n")
    out.append("</config>\n")
    return "".join(out)


# ------------------------------------------------------ project_settings.config
def flattened(kind: str, name: str) -> dict:
    """系统 profile 按 Bambu PresetBundle 顺序展平：inherits 父链 → include 模板 → 自身键
    （与 woolimi/bambu-3mf 的 flattened() 同算法，已在其 P2S/X1C/A1 等机型上验证）"""
    path = os.path.join(PROFILES_ROOT, kind, name + ".json")
    if not os.path.isfile(path):
        raise SystemExit("缺少 profile: %s" % path)
    with open(path, encoding="utf-8") as f:
        own = json.load(f)
    out = flattened(kind, own["inherits"]) if own.get("inherits") else {}
    for template in own.get("include") or []:
        out.update({k: v for k, v in flattened(kind, template).items() if k not in PROFILE_META})
    out.update(own)
    out.pop("inherits", None)
    out.pop("include", None)
    return out


def project_settings() -> dict:
    """以真实 Bambu CLI 导出的键集为骨架（565键，纯默认键取 Bambu 自己的值），
    再用展平的系统 profile 覆盖其中的键（修掉 CLI 未展平导致的默认值污染），
    最后写入工程保存的计算键与单色单盘后处理。"""
    with open(PROFILE_TEMPLATE, encoding="utf-8") as f:
        cfg = json.load(f)  # 真实导出：键集权威 + 纯默认键的值
    machine = flattened("machine", PRINTER)
    process = flattened("process", PROCESS)
    filament = flattened("filament", FILAMENT)
    merged: dict = {}
    for src in (machine, process, filament):
        merged.update({k: v for k, v in src.items() if k not in PROFILE_META})
    overlaid = 0
    for k, v in merged.items():
        if k in cfg and cfg[k] != v:
            cfg[k] = v
            overlaid += 1
    n = 1  # 本工程单耗材
    # Bambu 保存工程时写入的计算键
    cfg["version"] = VERSION
    cfg["print_settings_id"] = PROCESS
    cfg["filament_settings_id"] = [FILAMENT]
    cfg["printer_settings_id"] = PRINTER
    # GUI 用这两个列表还原“系统 preset + 工程改动”
    cfg["inherits_group"] = [cfg["print_settings_id"], *[""] * n, cfg["printer_settings_id"]]
    cfg["different_settings_to_system"] = [""] + [""] * n + [""]
    # A1 出厂即 Textured PEI 板：不用配置默认的 Cool Plate（35°C），用 65°C 粘得更牢
    cfg["curr_bed_type"] = "Textured PEI Plate"
    cfg.setdefault("filament_colour", ["#00AE42"])
    # 单色单盘：purge 表 / prime tower 按数量裁剪（与 woolimi/bambu-3mf 同规则）
    cfg["wipe_tower_x"] = (cfg.get("wipe_tower_x") or ["15"])[:1]
    cfg["wipe_tower_y"] = (cfg.get("wipe_tower_y") or ["220"])[:1]
    nozzles = len(cfg.get("nozzle_diameter") or ["0.4"])
    cfg["flush_volumes_matrix"] = [
        "0" if i == j else (cfg.get("flush_volumes_matrix") or ["0", "280"])[1]
        for _ in range(nozzles) for i in range(n) for j in range(n)
    ]
    cfg["flush_volumes_vector"] = (cfg.get("flush_volumes_vector") or ["140", "140"])[: 2 * n]
    cfg["flush_multiplier"] = (cfg.get("flush_multiplier") or ["1"])[:1] * nozzles
    if not any(cfg.get("extruder_nozzle_stats") or []):
        cfg["extruder_nozzle_stats"] = [
            "%s#%s" % (k, c)
            for k, c in zip(cfg.get("nozzle_volume_type") or ["Standard"],
                            cfg.get("extruder_max_nozzle_count") or ["1"])
        ]
    for k in ("filament_map", "filament_nozzle_map", "filament_volume_map"):
        cfg[k] = (cfg.get(k) or ["1"])[:1] * n
    # 关键值与系统 profile 的一致性抽查（防再出现“未展平”污染）
    for k, want in (("machine_start_gcode", machine.get("machine_start_gcode")),
                    ("layer_height", process.get("layer_height")),
                    ("sparse_infill_density", process.get("sparse_infill_density")),
                    ("nozzle_temperature", filament.get("nozzle_temperature"))):
        if want is not None and cfg.get(k) != want:
            raise SystemExit("project_settings %s 与系统 profile 不一致" % k)
    print("    键覆盖: %d 键（=真实导出骨架）, 用系统 profile 覆盖修正 %d 键"
          % (len(cfg), overlaid))
    return cfg


# ------------------------------------------------------------------ thumbnails
def render_thumbnails(parts) -> tuple[bytes, bytes]:
    """Metadata/plate_1.png (512²) + plate_1_small.png (128²)，俯视渲染整块256板"""
    from PIL import Image, ImageDraw

    def render(size: int) -> Image.Image:
        s = size / 256.0
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        # 打印板
        d.rectangle([0, 0, size - 1, size - 1], fill=(236, 238, 241, 255),
                    outline=(176, 182, 190, 255), width=max(1, size // 256))
        colors = {"Base": (74, 134, 200, 255), "Lid": (232, 146, 58, 255)}
        for p in parts:
            col = colors.get(p["name"], (120, 120, 120, 255))
            for fi in p["faces"]:
                pts = [
                    ((p["verts"][k][0] + p["tx"]) * s,
                     (256 - (p["verts"][k][1] + p["ty"])) * s)
                    for k in fi
                ]
                d.polygon(pts, fill=col, outline=col)
        return img

    big = render(512)
    import io
    buf = io.BytesIO()
    big.save(buf, format="PNG")
    small = big.resize((128, 128), Image.LANCZOS)
    buf2 = io.BytesIO()
    small.save(buf2, format="PNG")
    return buf.getvalue(), buf2.getvalue()


# ------------------------------------------------------------------------ main
def main():
    print("[1/4] 校验网格 ...")
    parts = layout()
    for p in parts:
        i = p["info"]
        print("  %-5s tris=%-6d verts=%-6d bbox=%.1fx%.1fx%.1f  @(%.1f, %.1f)"
              % (p["name"], i["n_faces"], i["n_verts"],
                 i["bbox"][3] - i["bbox"][0], i["bbox"][4] - i["bbox"][1],
                 i["bbox"][5] - i["bbox"][2], p["tx"], p["ty"]))

    print("[2/4] 组装 Bambu 工程 3MF ...")
    cfg = project_settings()
    thumb, thumb_small = render_thumbnails(parts)
    entries = [
        ("[Content_Types].xml", CONTENT_TYPES.encode("utf-8")),
        ("Metadata/plate_1.png", thumb),
        ("Metadata/plate_1_small.png", thumb_small),
        ("3D/3dmodel.model", main_model_xml(parts).encode("utf-8")),
        ("3D/_rels/3dmodel.model.rels", model_rels_xml(parts).encode("utf-8")),
        ("3D/Objects/object_1.model", sub_model_xml(parts[0], 1, 1).encode("utf-8")),
        ("3D/Objects/object_2.model", sub_model_xml(parts[1], 3, 2).encode("utf-8")),
        ("Metadata/project_settings.config",
         json.dumps(cfg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
        ("Metadata/model_settings.config",
         model_settings_xml(parts, cfg.get("curr_bed_type", "Cool Plate")).encode("utf-8")),
        ("Metadata/slice_info.config", (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<config>\n"
            "  <header>\n"
            '    <header_item key="X-BBL-Client-Type" value="slicer"/>\n'
            '    <header_item key="X-BBL-Client-Version" value="%s"/>\n'
            "  </header>\n"
            "</config>\n" % VERSION).encode("utf-8")),
        ("Metadata/filament_sequence.json",
         b'{"plate_1":{"sequence":[],"nozzle_sequence":[],"optimal_assignment":[]}}'),
        ("_rels/.rels", ROOT_RELS.encode("utf-8")),
    ]
    with zipfile.ZipFile(OUT_3MF, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    print("  %s (%.2f MB, %d entries)"
          % (os.path.relpath(OUT_3MF, ROOT), os.path.getsize(OUT_3MF) / 1e6, len(entries)))

    print("[3/4] 结构自检 ...")
    import xml.dom.minidom as minidom
    with zipfile.ZipFile(OUT_3MF) as z:
        names = z.namelist()
        assert names == [n for n, _ in entries], names
        bad = z.testzip()
        assert bad is None, bad
        xml_parts = [n for n in names if n.endswith((".model", ".rels", ".xml"))
                     or n in ("Metadata/model_settings.config", "Metadata/slice_info.config")]
        for n in xml_parts:
            minidom.parseString(z.read(n))  # XML 良构
        ms = z.read("Metadata/model_settings.config").decode()
        pset = json.loads(z.read("Metadata/project_settings.config"))
        assert pset["printer_settings_id"].startswith("Bambu Lab"), pset["printer_settings_id"]
        assert pset["printer_model"].startswith("Bambu Lab"), pset.get("printer_model")
        model_xml = z.read("3D/3dmodel.model").decode()
        assert 'name="BambuStudio:3mfVersion">1<' in model_xml
        assert "requiredextensions=\"p\"" in model_xml
        # 网格与源 STL 一致
        for idx, p in enumerate(parts):
            sub = z.read("3D/Objects/object_%d.model" % (idx + 1)).decode()
            assert sub.count("<triangle ") == p["info"]["n_faces"]
            assert sub.count("<vertex ") == p["info"]["n_verts"]
        # 每个 build item 的落点在 180 板内（A1 mini 兼容）
        import re
        for m in re.finditer(r'transform="1 0 0 0 1 0 0 0 1 ([-\d.]+) ([-\d.]+) ([-\d.]+)"', model_xml):
            x, y = float(m.group(1)), float(m.group(2))
            assert 0 <= x <= 180 and 0 <= y <= 180, (x, y)
        assert ms.count("<object ") == 2 and ms.count("<model_instance>") == 2
    print("  XML 良构 / printer=%s / 2 objects / 180板内 / 网格一致  OK"
          % pset["printer_settings_id"])

    print("[4/4] lib3mf（Bambu 同款解析引擎）复验 ...")
    try:
        import lib3mf
        wrapper = lib3mf.get_wrapper()
        model = wrapper.CreateModel()
        reader = model.QueryReader("3mf")
        reader.ReadFromFile(OUT_3MF)
        warns = [reader.GetWarning(i) for i in range(reader.GetWarningCount())]
        nobj = 0
        it = model.GetMeshObjects()
        while it.MoveNext():
            o = it.GetCurrentMeshObject()
            nobj += 1
            print("  mesh object: verts=%d tris=%d" % (o.GetVertexCount(), o.GetTriangleCount()))
        nitem = 0
        bit = model.GetBuildItems()
        while bit.MoveNext():
            nitem += 1
        print("  objects=%d build_items=%d warnings=%d" % (nobj, nitem, len(warns)))
        for w in warns:
            print("    warning: %s" % (w,))
        # 两类警告在真实 Bambu Studio 文件上同样会出现（Bambu 自己写的内容）：
        #   32946 Unknown Model Metadata —— BambuStudio:3mfVersion / Origin / Profile* 等
        #                                   Bambu 自有元数据，lib3mf 不在白名单但放行
        #   32935 Invalid Attribute       —— build item 的 printable 属性（Bambu 原样输出）
        faithful = {32935, 32946}
        real = [w for w in warns if w[0] not in faithful]
        assert nobj == 2 and nitem == 2 and not real, (nobj, nitem, real)
    except ImportError:
        print("  (未安装 lib3mf，跳过)")
    print("完成 ✔  →  %s" % os.path.relpath(OUT_3MF, ROOT))


if __name__ == "__main__":
    main()
