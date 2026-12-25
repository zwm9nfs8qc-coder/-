# 双卡V1.0外壳

双卡 V1.0 外壳（Base + Lid）的 3D 打印文件与生成工具。

## 文件

| 文件 | 说明 |
|---|---|
| `双卡V1.0外壳/双卡V1.0外壳_可直接打印.3mf` | **Bambu Studio 工程格式 3MF**：拓竹 MakerWorld 可直接上传（打印配置），本地 Bambu Studio 打开即可切片打印。Base+Lid 同一打印盘排版，兼容 180×180（A1 mini）与 256×256（A1/P1/X1 系列） |
| `双卡V1.0外壳/Base(1).stl` / `Lid(1).stl` | 源模型（封闭、流形、平底朝下，可直接切片） |
| `双卡V1.0外壳/PCB 3d图像.step` | PCB 3D 图 |
| `双卡V1.0外壳/排版预览.png` | 排版俯视预览 |

## 3MF 内置配置

- 打印机：Bambu Lab A1 0.4 喷嘴
- 工艺：0.20mm Standard @BBL A1（层高 0.2、壁 2、填充 15%、无支撑）
- 耗材：Bambu PLA Basic（Textured PEI 板，65°C —— A1 出厂板）
- 配置值来自 BambuStudio 官方仓库系统 profile 的完整展平，与 Bambu 自己保存工程时一致

## 重新生成

```bash
python3 -m venv .venv && .venv/bin/pip install pillow numpy lib3mf
.venv/bin/python tools/make_bambu_3mf.py
```

- `tools/make_bambu_3mf.py`：生成上面的 Bambu 工程 3MF（结构逐字节复刻 Bambu Studio
  保存输出，依据 `src/libslic3r/Format/bbs_3mf.cpp`），并用 lib3mf 复验
- `tools/make_print_3mf.py`：网格校验 + 排版预览图（输出纯标准 3MF，仅通用切片器用；
  MakerWorld 不收这种）
- `tools/bambu_profiles/`：A1 打印配置的 profile 继承链闭包（来自 bambulab/BambuStudio
  v02.09.02.62）+ 真实 CLI 导出的 563 键清单（键覆盖对照）；`x1c.json` 为 X1C 同类清单备用

换打印机型号时，把对应机型的 profile 闭包放进 `tools/bambu_profiles/BBL/`，
改 `make_bambu_3mf.py` 里的机型/工艺/耗材名即可重新出文件。
