"""북마클릿으로 모은 인스타 게시물의 슬라이드 이미지를 내려받고, 이미지 속 글자를 이 맥에서 OCR 한다.

- 입력: channels/raw/ig-manual-*.json (IG 내보내기 파일)
- 출력: channels/raw/ig-images/{게시물코드}/{순번}.jpg, channels/raw/ig-ocr.json ({코드: [장별 글자]})
- OCR 은 macOS Vision(ocr_vision.swift)을 쓴다. 외부 서비스로 이미지를 보내지 않는다.
- 이미지 주소는 인스타 CDN 서명 주소라 며칠 뒤 만료된다. 내보낸 뒤 바로 돌리고, 403 이 나면 그 게시물을 다시 저장한다.
- raw/ 는 커밋하지 않는다(경쟁사 이미지 원본).

사용: python3 channels/tools/ig_images/fetch_ocr.py
"""

from __future__ import annotations

import json
import random
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE.parents[1] / "raw"
IMG_DIR = RAW / "ig-images"
OCR_OUT = RAW / "ig-ocr.json"
BIN = RAW / ".bin" / "ocr_vision"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def load_slides() -> dict[str, list[dict]]:
    """게시물 코드 → 슬라이드 목록(같은 게시물은 나중에 저장한 기록)."""
    posts: dict[str, dict] = {}
    for f in sorted(RAW.glob("ig-manual-*.json")):
        for p in json.loads(f.read_text(encoding="utf-8")).get("posts", []):
            if p["code"] not in p.get("url", ""):  # 저장 도중 넘긴 섞인 기록(build_records 와 같은 기준)
                continue
            prev = posts.get(p["code"])
            if not prev or (p.get("observed_at") or "") >= (prev.get("observed_at") or ""):
                posts[p["code"]] = p
    return {code: p.get("slides") or [] for code, p in posts.items()}


def ensure_ocr_binary() -> None:
    if BIN.exists() and BIN.stat().st_mtime >= (HERE / "ocr_vision.swift").stat().st_mtime:
        return
    BIN.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["swiftc", "-O", str(HERE / "ocr_vision.swift"), "-o", str(BIN)], check=True)


def download(url: str, dest: Path) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.instagram.com/"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            dest.write_bytes(r.read())
        return "ok"
    except urllib.error.HTTPError as e:
        return f"http {e.code}"
    except Exception as e:  # noqa: BLE001 - 조사용: 실패는 보고하고 다음 장으로
        return repr(e)[:80]


def main() -> None:
    slides = load_slides()
    ocr: dict[str, list[str]] = json.loads(OCR_OUT.read_text(encoding="utf-8")) if OCR_OUT.exists() else {}
    failed: list[str] = []
    new_files: list[Path] = []
    for code, items in slides.items():
        # 사진은 그 장 전체, 영상은 표지(poster) 이미지만 받는다(표지에 제목 글자가 있는 경우가 많다)
        imgs = [(i, s) for i, s in enumerate(items) if s.get("kind") in ("image", "video") and s.get("src")]
        if not imgs:
            continue
        d = IMG_DIR / code
        d.mkdir(parents=True, exist_ok=True)
        for i, s in imgs:
            dest = d / f"{i:02d}.jpg"
            if dest.exists():
                continue
            status = download(s["src"], dest)
            if status != "ok":
                failed.append(f"{code} #{i}: {status}")
            else:
                new_files.append(dest)
            time.sleep(0.5 + random.random() * 0.5)
    print(f"이미지 새로 받음 {len(new_files)}장, 실패 {len(failed)}장")
    for f in failed[:20]:
        print("  실패:", f)

    # OCR: 아직 글자를 안 읽은 게시물만
    ensure_ocr_binary()
    todo = [code for code in slides if (IMG_DIR / code).exists() and code not in ocr]
    for n, code in enumerate(todo, 1):
        files = sorted((IMG_DIR / code).glob("*.jpg"))
        if not files:
            continue
        out = subprocess.run([str(BIN), *map(str, files)], capture_output=True, text=True, check=True).stdout
        by_file = {json.loads(line)["file"]: json.loads(line)["text"] for line in out.splitlines() if line.strip()}
        ocr[code] = [by_file.get(str(f), "") for f in files]
        if n % 10 == 0:
            print(f"  OCR {n}/{len(todo)}")
            OCR_OUT.write_text(json.dumps(ocr, ensure_ascii=False, indent=1), encoding="utf-8")
    OCR_OUT.write_text(json.dumps(ocr, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"OCR 끝: 게시물 {len(ocr)}개 → {OCR_OUT}")
    if failed:
        print("만료(403)된 게시물은 인스타에서 다시 열어 [IG 저장] → 내보내기 후 이 스크립트를 다시 돌려 주세요.")


if __name__ == "__main__":
    main()
