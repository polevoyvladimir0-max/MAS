#!/usr/bin/env python3
"""
build_hybrid_dataset.py — Сборка гибридного датасета аугментаций из Opus + GLM.

Запуск:
    cd /mnt/data/MAS
    .venv/bin/python scripts/build_hybrid_dataset.py

Источники:
    /tmp/opus_dictations.zip   → 25 кейсов (приоритет при пересечении)
    /tmp/glm_dictations.zip    → 76 кейсов

Результат:
    data/augmented_hybrid/Пациент_NNN_тип_v1..v8.{txt,json}
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

# ── Конфигурация ──────────────────────────────────────────────────────────
OPUS_ZIP = Path("/tmp/opus_dictations.zip")
GLM_ZIP = Path("/tmp/glm_dictations.zip")
OPUS_EXTRACT = Path("/tmp/opus_raw")
GLM_EXTRACT = Path("/tmp/glm_raw")

PARSED_DIR = Path("/mnt/data/MAS/data/mis_protocols/parsed")
OUTPUT_DIR = Path("/mnt/data/MAS/data/augmented_hybrid")

EXPECTED_VARIANTS = ["v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8"]


# ── Утилиты парсинга ──────────────────────────────────────────────────────
def _slice_by_markers(text: str, markers: list[re.Match], prefix: str = "") -> dict[str, str]:
    """Извлекает тексты между маркерами вариаций."""
    variations: dict[str, str] = {}
    for i, m in enumerate(markers):
        vkey = f"{prefix}{m.group(1)}" if prefix else m.group(1)
        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        vtext = text[start:end].strip()
        # убираем хвостовые разделители
        vtext = re.sub(r"\n(?:={3,}|-{3,}|\u2500{3,})\s*$", "", vtext)
        variations[vkey] = vtext
    return variations


def extract_glm_variations(text: str) -> dict[str, str]:
    """Robust-парсер GLM-файлов (несколько форматов)."""
    strategies = [
        (r"^--- (v\d)", ""),
        (r"^=== (v\d) ===$", ""),
        (r"^Вариант (\d)", "v"),
        (r"^ВАРИАНТ v(\d)", "v"),
        (r"^--- ВАРИАНТ v(\d)", "v"),
        (r"^(?:=== )?v(\d) (?:\||\u2014|\u2013)", "v"),
        (r"^=== ВАРИАНТ v(\d)", "v"),
        (r"^### ВАРИАНТ v(\d)", "v"),
        (r"^=== ВАРИАНТ (\d)", "v"),
    ]
    for pat, prefix in strategies:
        markers = list(re.finditer(pat, text, re.MULTILINE))
        if len(markers) == 8:
            return _slice_by_markers(text, markers, prefix=prefix)

    # Strategy 10: Пациент_NNN | ... | Вариант N (for 039-like files)
    markers = list(re.finditer(r"^Пациент_\S+.*?\|.*?\| Вариант (\d)", text, re.MULTILINE))
    if len(markers) == 8:
        variations: dict[str, str] = {}
        for i, m in enumerate(markers):
            vkey = f"v{m.group(1)}"
            start = m.end()
            end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
            vtext = text[start:end]
            # Strip header description and leading separator
            vtext = re.sub(r"^.*?={3,}\n+", "", vtext, count=1, flags=re.DOTALL)
            vtext = re.sub(r"\n(?:={3,}|-{3,}|\u2500{3,})\s*$", "", vtext)
            variations[vkey] = vtext.strip()
        return variations

    # Strategy 11: split by separators and look for "Вариант N" inside blocks
    parts = re.split(r"(?:={3,}|-{3,}|\u2500{3,})\n", text)
    variations = {}
    for part in parts:
        m = re.search(r"Вариант (\d)", part)
        if m:
            vkey = f"v{m.group(1)}"
            lines = part.split("\n")
            body = "\n".join(lines[1:]).strip() if len(lines) > 1 else part.strip()
            variations[vkey] = body
    if len(variations) == 8:
        return variations

    return {}


def extract_opus_variations(text: str) -> dict[str, dict[str, str]]:
    """Парсит Opus-файл с несколькими пациентами."""
    patient_pattern = r"^=== (Пациент_\S+) ===$"
    pmatches = list(re.finditer(patient_pattern, text, re.MULTILINE))
    result: dict[str, dict[str, str]] = {}
    for i, m in enumerate(pmatches):
        name = m.group(1)
        start = m.end()
        end = pmatches[i + 1].start() if i + 1 < len(pmatches) else len(text)
        content = text[start:end]

        var_pattern = r"^--- (v\d).*?---$"
        vmatches = list(re.finditer(var_pattern, content, re.MULTILINE))
        variations: dict[str, str] = {}
        for j, vm in enumerate(vmatches):
            vkey = vm.group(1)
            vstart = vm.end()
            vend = vmatches[j + 1].start() if j + 1 < len(vmatches) else len(content)
            vtext = content[vstart:vend].strip()
            variations[vkey] = vtext
        result[name] = variations
    return result


# ── Распаковка ────────────────────────────────────────────────────────────
def ensure_extracted(zip_path: Path, dest: Path) -> None:
    if not dest.exists() or not any(dest.iterdir()):
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(dest)
        print(f"Распаковано: {zip_path} → {dest}")
    else:
        print(f"Уже распаковано: {dest}")


# ── Main ──────────────────────────────────────────────────────────────────
def main() -> int:
    print("=" * 60)
    print(" build_hybrid_dataset.py")
    print("=" * 60)

    ensure_extracted(OPUS_ZIP, OPUS_EXTRACT)
    ensure_extracted(GLM_ZIP, GLM_EXTRACT)

    # ── Парсим Opus ──────────────────────────────────────────────────────
    print("\nПарсинг Opus...")
    opus_data: dict[str, dict[str, str]] = {}
    for txt_path in sorted(OPUS_EXTRACT.glob("*.txt")):
        text = txt_path.read_text(encoding="utf-8")
        parsed = extract_opus_variations(text)
        for name, variations in parsed.items():
            if name not in opus_data or len(variations) > len(opus_data[name]):
                opus_data[name] = variations
    print(f"  Уникальных пациентов: {len(opus_data)}")
    incomplete = [k for k, v in opus_data.items() if len(v) != 8]
    if incomplete:
        print(f"  [WARN] Неполные вариации: {incomplete}")

    # ── Парсим GLM ───────────────────────────────────────────────────────
    print("\nПарсинг GLM...")
    glm_data: dict[str, dict[str, str]] = {}
    glm_dir = GLM_EXTRACT / "glm" / "output"
    if not glm_dir.exists():
        # fallback: некоторые архивы могут иметь другую структуру
        glm_dir = GLM_EXTRACT / "glm"
    for txt_path in sorted(glm_dir.glob("*.txt")):
        name = txt_path.stem
        text = txt_path.read_text(encoding="utf-8")
        variations = extract_glm_variations(text)
        glm_data[name] = variations
    print(f"  Уникальных пациентов: {len(glm_data)}")
    incomplete = [k for k, v in glm_data.items() if len(v) != 8]
    if incomplete:
        print(f"  [WARN] Неполные вариации ({len(incomplete)}): {incomplete}")

    # ── Объединяем ───────────────────────────────────────────────────────
    print("\nОбъединение датасета...")
    union_names = set(opus_data.keys()) | set(glm_data.keys())
    intersection = set(opus_data.keys()) & set(glm_data.keys())
    glm_only = set(glm_data.keys()) - set(opus_data.keys())

    final_data: dict[str, dict[str, str]] = {}
    source_map: dict[str, str] = {}

    for name in sorted(union_names):
        if name in opus_data:
            final_data[name] = opus_data[name]
            source_map[name] = "opus"
        else:
            final_data[name] = glm_data[name]
            source_map[name] = "glm"

    print(f"  Всего пациентов: {len(final_data)}")
    print(f"  Opus (приоритет): {len([s for s in source_map.values() if s == 'opus'])}")
    print(f"  GLM (дополнение): {len([s for s in source_map.values() if s == 'glm'])}")

    # ── Сохраняем ────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    total_pairs = 0
    opus_pairs = 0
    glm_pairs = 0
    length_stats: dict[str, list[int]] = defaultdict(list)
    errors: list[str] = []

    for name in sorted(final_data.keys()):
        variations = final_data[name]
        json_src = PARSED_DIR / f"{name}.json"
        if not json_src.exists():
            errors.append(f"JSON not found: {json_src.name}")
            continue
        json_text = json_src.read_text(encoding="utf-8")

        for vkey in EXPECTED_VARIANTS:
            vtext = variations.get(vkey, "")
            if not vtext:
                errors.append(f"Empty {name} {vkey}")
                continue

            txt_path = OUTPUT_DIR / f"{name}_{vkey}.txt"
            json_path = OUTPUT_DIR / f"{name}_{vkey}.json"

            txt_path.write_text(vtext, encoding="utf-8")
            json_path.write_text(json_text, encoding="utf-8")

            total_pairs += 1
            if source_map[name] == "opus":
                opus_pairs += 1
            else:
                glm_pairs += 1
            length_stats[vkey].append(len(vtext))

    # ── Summary ──────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print(" SUMMARY")
    print("=" * 60)
    print(f"Всего пар сохранено:     {total_pairs}")
    print(f"  Из Opus (приоритет):   {opus_pairs}")
    print(f"  Из GLM:                {glm_pairs}")
    print(f"\nОшибок: {len(errors)}")
    for e in errors[:20]:
        print(f"  - {e}")
    if len(errors) > 20:
        print(f"  ... и ещё {len(errors) - 20}")

    print("\nСредняя длина текста по вариациям:")
    for vkey in EXPECTED_VARIANTS:
        lens = length_stats.get(vkey, [])
        if lens:
            avg = sum(lens) / len(lens)
            print(f"  {vkey}: {avg:.0f} символов  (min={min(lens)}, max={max(lens)}, n={len(lens)})")
        else:
            print(f"  {vkey}: нет данных")

    print("\nСписок пациентов по источникам:")
    print("  Opus:")
    for name in sorted(source_map.keys()):
        if source_map[name] == "opus":
            print(f"    {name}")
    print("  GLM:")
    for name in sorted(source_map.keys()):
        if source_map[name] == "glm":
            print(f"    {name}")

    # Проверка физических файлов
    txt_count = len(list(OUTPUT_DIR.glob("*_v*.txt")))
    json_count = len(list(OUTPUT_DIR.glob("*_v*.json")))
    print(f"\nФайлов в {OUTPUT_DIR}:")
    print(f"  .txt:  {txt_count}")
    print(f"  .json: {json_count}")
    print("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
