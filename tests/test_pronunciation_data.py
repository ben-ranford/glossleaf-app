"""Verify generation of the bundled pronunciation tables."""

import gzip
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

SCRIPT = Path(__file__).parents[1] / "scripts" / "build_pronunciation_data.py"


def test_build_drops_unaligned_entries_and_converts_numbered_tones(
    tmp_path: Path,
) -> None:
    unihan = tmp_path / "Unihan.zip"
    with ZipFile(unihan, "w") as archive:
        archive.writestr(
            "Unihan_Readings.txt",
            "U+6A02\tkCantonese\tlok6\nU+6A02\tkMandarin\tlè yuè\n"
            "U+6A02\tkDefinition\tmusic\n",
        )
    cedict = tmp_path / "cedict.gz"
    with gzip.open(cedict, "wt", encoding="utf-8") as archive:
        archive.write(
            "# Example CC-CEDICT data\n"
            "音樂 音乐 [yin1 yue4] /music/\n"
            "音樂 音乐 [yin1 le4] /duplicate headword/\n"
            "女兒 女儿 [nu:3 er2] /daughter/\n"
            "隊伍 队伍 [dui4 wu3] /queue/\n"
            "水墨 水墨 [shui3 mo4] /ink/\n"
            "豆腐 豆腐 [dou4 fu5] /tofu/\n"
            "哈哈 哈哈 [ha1 ha1] /laughing/\n"
            "嗯嗯 嗯嗯 [ng4 ng4] /agreement/\n"
            "花兒 花儿 [hua1r] /extra character/\n"
            "樂 乐 [le4] /single character/\n"
            "A部 A部 [a1 bu4] /non-Han entry/\n"
        )
    command = [
        sys.executable,
        str(SCRIPT),
        str(unihan),
        str(cedict),
        "--output",
        str(tmp_path),
    ]
    subprocess.run(command, check=True, capture_output=True)
    character_table = tmp_path / "pinyin-unihan.tsv.gz"
    phrase_table = tmp_path / "pinyin-cedict.tsv.gz"
    assert gzip.decompress(character_table.read_bytes()).decode() == "樂\tlè\n"
    phrases = {}
    for line in gzip.decompress(phrase_table.read_bytes()).decode().splitlines():
        word, reading = line.split("\t")
        phrases[word] = reading
    assert phrases == {
        "音樂": "yīn yuè",
        "音乐": "yīn yuè",
        "女兒": "nǚ ér",
        "女儿": "nǚ ér",
        "隊伍": "duì wǔ",
        "队伍": "duì wǔ",
        "豆腐": "dòu fu",
        "哈哈": "hā hā",
        "嗯嗯": "ǹg ǹg",
        "水墨": "shuǐ mò",
    }
    first_build = phrase_table.read_bytes()
    subprocess.run(command, check=True, capture_output=True)
    assert phrase_table.read_bytes() == first_build
