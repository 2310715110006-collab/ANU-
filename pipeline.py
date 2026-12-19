
import os
import io
import re
import json
import math
import time
import asyncio
import subprocess
from pathlib import Path

import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageOps

# ==========================================
# 1. KONFIGURASI ANDARIS TV
# ==========================================

W, H, FPS = 720, 1280, 24

TITLE = os.getenv("JUDUL", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
PEXELS_KEY = os.getenv("PEXELS_API_KEY", "").strip()

MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
VOICE = os.getenv("SUARA", "id-ID-ArdiNeural")

ROOT = Path("hasil")
ASSETS = ROOT / "aset"
AUDIOS = ROOT / "audio"
CLIPS = ROOT / "klip"

for folder in (ROOT, ASSETS, AUDIOS, CLIPS):
    folder.mkdir(parents=True, exist_ok=True)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "ANDARIS-TV/1.0"})


def log(message):
    print(f"[ANDARIS TV] {message}", flush=True)


def run(command):
    subprocess.run(command, check=True)


def require_ffmpeg():
    for tool in ("ffmpeg", "ffprobe"):
        subprocess.run(
            [tool, "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True
        )


# ==========================================
# 2. KECERDASAN NASKAH GEMINI
# ==========================================

def parse_json(raw):
    raw = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        raw.strip(),
        flags=re.I
    )

    start = raw.find("{")
    end = raw.rfind("}")

    if start < 0 or end <= start:
        raise ValueError("Format JSON dari Gemini tidak valid.")

    return json.loads(raw[start:end + 1])


def buat_naskah(topik, key):

    prompt = f"""
Kamu adalah Script Intelligence ANDARIS TV.

Buat naskah video pendek berbahasa Indonesia berdasarkan topik:
{topik}

Keluarkan HANYA JSON valid dengan struktur:

{{
  "judul_video": "judul video",
  "adegan": [
    {{
      "judul": "judul adegan",
      "narasi": "narasi adegan",
      "kata_kunci": "english visual search keyword"
    }}
  ]
}}

KETENTUAN:
1. Harus tepat 5 adegan.
2. Adegan pertama harus memiliki hook menarik.
3. Total narasi sekitar 115-145 kata.
4. Bahasa Indonesia santai, informatif dan mudah dipahami.
5. Fakta harus masuk akal dan tidak boleh mengarang data.
6. Setiap adegan harus saling terhubung.
7. Kata kunci visual menggunakan bahasa Inggris.
8. Hindari pengulangan kalimat.
9. Akhiri dengan kesimpulan yang menarik.
"""

    url = (
        "https://generativelanguage.googleapis.com/"
        f"v1beta/models/{MODEL}:generateContent"
    )

    response = None

    for attempt in range(1, 4):

        try:
            log(f"Menghubungi Gemini: percobaan {attempt}/3")

            response = SESSION.post(
                url,
                headers={"x-goog-api-key": key},
                json={
                    "contents": [
                        {
                            "parts": [
                                {"text": prompt}
                            ]
                        }
                    ],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.7,
                        "maxOutputTokens": 1800
                    }
                },
                timeout=(20, 180)
            )

            response.raise_for_status()
            break

        except requests.exceptions.Timeout:

            log("Gemini timeout. Mencoba kembali.")

            if attempt == 3:
                raise RuntimeError(
                    "Gemini gagal merespons setelah 3 percobaan."
                )

            time.sleep(attempt * 10)

        except requests.exceptions.ConnectionError:

            log("Koneksi Gemini terganggu.")

            if attempt == 3:
                raise

            time.sleep(attempt * 10)

        except requests.exceptions.HTTPError:

            if (
                response is not None
                and response.status_code >= 500
                and attempt < 3
            ):
                log("Server Gemini sedang bermasalah. Mengulang.")
                time.sleep(attempt * 10)
                continue

            raise

    if response is None:
        raise RuntimeError("Tidak mendapatkan respons Gemini.")

    result = response.json()
    candidates = result.get("candidates", [])

    if not candidates:
        raise RuntimeError(
            "Gemini tidak menghasilkan naskah. Periksa respons API."
        )

    parts = candidates[0].get("content", {}).get("parts", [])

    raw = "\n".join(
        part.get("text", "")
        for part in parts
    )

    data = parse_json(raw)
    scenes = data.get("adegan")

    if not isinstance(scenes, list) or len(scenes) != 5:
        raise ValueError("Naskah harus terdiri dari tepat 5 adegan.")

    cleaned = []

    for number, scene in enumerate(scenes, 1):

        required = ("judul", "narasi", "kata_kunci")

        for field in required:
            if not str(scene.get(field, "")).strip():
                raise ValueError(
                    f"Data adegan {number} tidak lengkap."
                )

        cleaned.append({
            field: str(scene[field]).strip()
            for field in required
        })

    total_words = sum(
        len(scene["narasi"].split())
        for scene in cleaned
    )

    if total_words < 65:
        raise ValueError("Naskah terlalu pendek.")

    return {
        "judul_video": str(
            data.get("judul_video") or topik
        ),
        "adegan": cleaned
    }


# ==========================================
# 3. VISUAL DAN FONT
# ==========================================

def font(size, bold=True):

    names = [
        (
            "/usr/share/fonts/truetype/dejavu/"
            "DejaVuSans-Bold.ttf"
            if bold else
            "/usr/share/fonts/truetype/dejavu/"
            "DejaVuSans.ttf"
        ),
        (
            "/usr/share/fonts/truetype/liberation2/"
            "LiberationSans-Bold.ttf"
            if bold else
            "/usr/share/fonts/truetype/liberation2/"
            "LiberationSans-Regular.ttf"
        )
    ]

    for name in names:
        if Path(name).exists():
            return ImageFont.truetype(name, size)

    return ImageFont.load_default()


def fallback_visual(seed):

    import random

    rng = random.Random(seed)

    image = Image.new("RGB", (W, H))
    pixels = image.load()

    for y in range(H):

        t = y / H

        color = (
            int(7 + 15 * t),
            int(20 + 45 * t),
            int(40 + 65 * t)
        )

        for x in range(W):
            pixels[x, y] = color

    draw = ImageDraw.Draw(image, "RGBA")

    for _ in range(25):

        x = rng.randrange(W)
        y = rng.randrange(H)
        radius = rng.randrange(8, 35)

        draw.ellipse(
            (
                x - radius,
                y - radius,
                x + radius,
                y + radius
            ),
            outline=(120, 210, 255, 75),
            width=3
        )

    return image


# ==========================================
# 4. PEXELS VISUAL SEARCH
# ==========================================

def cari_foto(keyword, key, index):

    if not key:
        log("Pexels tidak tersedia. Menggunakan visual cadangan.")
        return fallback_visual(index)

    try:

        response = SESSION.get(
            "https://api.pexels.com/v1/search",
            headers={"Authorization": key},
            params={
                "query": keyword,
                "orientation": "portrait",
                "per_page": 8
            },
            timeout=(20, 45)
        )

        response.raise_for_status()

        photos = response.json().get("photos", [])

        for photo in photos:

            url = (
                photo.get("src", {}).get("large2x")
                or photo.get("src", {}).get("large")
            )

            if not url:
                continue

            image_response = SESSION.get(
                url,
                timeout=(20, 45)
            )

            image_response.raise_for_status()

            image = Image.open(
                io.BytesIO(image_response.content)
            ).convert("RGB")

            return ImageOps.fit(
                image,
                (W, H),
                method=Image.Resampling.LANCZOS
            )

        raise ValueError("Foto Pexels tidak ditemukan.")

    except Exception as error:

        log(f"Pexels gagal: {error}")
        log("Menggunakan visual grafis cadangan.")

        return fallback_visual(index)


# ==========================================
# 5. PENGOLAHAN TEKS
# ==========================================

def bungkus(draw, text, selected_font, max_width):

    lines = []
    current = ""

    for word in text.split():

        test = (current + " " + word).strip()

        width = draw.textbbox(
            (0, 0),
            test,
            font=selected_font
        )[2]

        if width <= max_width:
            current = test

        else:

            if current:
                lines.append(current)

            current = word

    if current:
        lines.append(current)

    return lines


def tulis_tengah(
    draw,
    text,
    y,
    selected_font,
    fill,
    max_width=620
):

    lines = bungkus(
        draw,
        text,
        selected_font,
        max_width
    )

    line_height = int(selected_font.size * 1.2)

    for index, line in enumerate(lines):

        draw.text(
            (W // 2, y + index * line_height),
            line,
            font=selected_font,
            fill=fill,
            anchor="ma",
            stroke_width=3,
            stroke_fill=(0, 0, 0, 220)
        )

    return len(lines) * line_height


# ==========================================
# 6. AUDIO NARASI
# ==========================================

def durasi(path):

    result = subprocess.check_output(
        [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path)
        ],
        text=True
    )

    return float(result.strip())


async def buat_audio(text, path):

    communicate = edge_tts.Communicate(
        text,
        VOICE,
        rate="+3%"
    )

    await communicate.save(str(path))


# ==========================================
# 7. RENDER ADEGAN VIDEO
# ==========================================

def render(scene, photo, audio, output, index, total):

    length = durasi(audio) + 0.15
    frames = max(1, math.ceil(length * FPS))

    words = scene["narasi"].split()

    chunks = [
        " ".join(words[i:i + 5])
        for i in range(0, len(words), 5)
    ]

    command = [
        "ffmpeg",
        "-y",
        "-loglevel", "error",
        "-f", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}",
        "-r", str(FPS),
        "-i", "-",
        "-i", str(audio),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "21",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "160k",
        "-af", "apad",
        "-t", f"{frames / FPS:.3f}",
        "-movflags", "+faststart",
        str(output)
    ]

    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE
    )

    try:

        for i in range(frames):

            t = i / max(1, frames - 1)

            zoom = 1 + 0.10 * t

            crop_width = int(W / zoom)
            crop_height = int(H / zoom)

            max_x = max(0, photo.width - crop_width)
            max_y = max(0, photo.height - crop_height)

            x = int(max_x * (0.3 + 0.4 * t))
            y = int(max_y * (0.25 + 0.5 * t))

            frame = photo.crop(
                (
                    x,
                    y,
                    x + crop_width,
                    y + crop_height
                )
            ).resize(
                (W, H),
                Image.Resampling.LANCZOS
            )

            frame = Image.alpha_composite(
                frame.convert("RGBA"),
                Image.new(
                    "RGBA",
                    (W, H),
                    (0, 0, 0, 55)
                )
            )

            draw = ImageDraw.Draw(frame, "RGBA")

            draw.rounded_rectangle(
                (35, 38, 245, 92),
                radius=18,
                fill=(3, 20, 38, 210),
                outline=(120, 205, 255, 170),
                width=2
            )

            draw.text(
                (54, 51),
                "ANDARIS TV",
                font=font(23),
                fill="white"
            )

            draw.text(
                (W - 38, 56),
                f"{index + 1:02d}/{total:02d}",
                font=font(22),
                fill="white",
                anchor="ra"
            )

            reveal = min(
                1,
                i / max(1, int(FPS * 0.7))
            )

            reveal = 1 - (1 - reveal) ** 3

            title_y = int(220 + (1 - reveal) * 100)

            title_height = tulis_tengah(
                draw,
                scene["judul"].upper(),
                title_y,
                font(58),
                (255, 218, 75, 255)
            )

            draw.rounded_rectangle(
                (
                    W // 2 - int(130 * reveal),
                    title_y + title_height + 18,
                    W // 2 + int(130 * reveal),
                    title_y + title_height + 26
                ),
                radius=5,
                fill=(255, 90, 115, 255)
            )

            chunk_index = min(
                len(chunks) - 1,
                int((i / frames) * len(chunks))
            )

            caption = chunks[chunk_index]

            draw.rounded_rectangle(
                (32, 930, W - 32, 1095),
                radius=24,
                fill=(0, 0, 0, 165),
                outline=(255, 255, 255, 65),
                width=2
            )

            tulis_tengah(
                draw,
                caption,
                970,
                font(39),
                (255, 255, 255, 255),
                610
            )

            process.stdin.write(
                frame.convert("RGB").tobytes()
            )

    except Exception:

        process.kill()
        process.wait()
        raise

    finally:

        if process.stdin:
            process.stdin.close()

    if process.wait() != 0:
        raise RuntimeError(
            f"FFmpeg gagal merender adegan {index + 1}."
        )


# ==========================================
# 8. SUBTITLE SRT
# ==========================================

def srt_time(seconds):

    milliseconds = max(0, int(seconds * 1000))

    hours, milliseconds = divmod(
        milliseconds, 3600000
    )

    minutes, milliseconds = divmod(
        milliseconds, 60000
    )

    secs, milliseconds = divmod(
        milliseconds, 1000
    )

    return (
        f"{hours:02}:{minutes:02}:"
        f"{secs:02},{milliseconds:03}"
    )


def buat_srt(scenes, lengths, path):

    entries = []
    elapsed = 0
    number = 1

    for scene, length in zip(scenes, lengths):

        words = scene["narasi"].split()

        chunks = [
            " ".join(words[i:i + 5])
            for i in range(0, len(words), 5)
        ]

        step = length / max(1, len(chunks))

        for index, chunk in enumerate(chunks):

            start = elapsed + index * step
            end = elapsed + (index + 1) * step

            entries.append(
                f"{number}\n"
                f"{srt_time(start)} --> {srt_time(end)}\n"
                f"{chunk}\n"
            )

            number += 1

        elapsed += length

    path.write_text(
        "\n".join(entries),
        encoding="utf-8"
    )


# ==========================================
# 9. PRODUKSI UTAMA
# ==========================================

def main():

    require_ffmpeg()

    topic = TITLE
    gemini = GEMINI_KEY
    pexels = PEXELS_KEY

    if not topic:
        raise RuntimeError("Judul video belum diisi.")

    if not gemini:
        raise RuntimeError(
            "GEMINI_API_KEY belum tersedia di GitHub Secrets."
        )

    log(f"Memulai produksi: {topic}")

    # Membuat naskah
    log("Tahap 1: Script Intelligence")

    data = buat_naskah(topic, gemini)

    scenes = data["adegan"]

    (ROOT / "naskah.json").write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    (ROOT / "naskah.txt").write_text(
        "\n\n".join(
            f"ADEGAN {i + 1}: {scene['judul']}\n"
            f"{scene['narasi']}"
            for i, scene in enumerate(scenes)
        ),
        encoding="utf-8"
    )

    clips = []
    lengths = []

    # Produksi lima adegan
    for index, scene in enumerate(scenes):

        log(
            f"Tahap 2: Adegan {index + 1}/5 - "
            f"{scene['judul']}"
        )

        photo = cari_foto(
            scene["kata_kunci"],
            pexels,
            index
        )

        photo.save(
            ASSETS / f"foto_{index + 1:02d}.jpg",
            quality=92
        )

        audio = AUDIOS / f"suara_{index + 1:02d}.mp3"

        clip = CLIPS / f"adegan_{index + 1:02d}.mp4"

        asyncio.run(
            buat_audio(
                scene["narasi"],
                audio
            )
        )

        render(
            scene,
            photo,
            audio,
            clip,
            index,
            len(scenes)
        )

        clips.append(clip)
        lengths.append(durasi(audio) + 0.15)

    # Menggabungkan video
    log("Tahap 3: Menggabungkan seluruh adegan")

    listing = ROOT / "daftar.txt"

    listing.write_text(
        "".join(
            f"file '{clip.resolve()}'\n"
            for clip in clips
        ),
        encoding="utf-8"
    )

    final = ROOT / "ANDARIS_TV.mp4"

    run([
        "ffmpeg",
        "-y",
        "-loglevel", "error",
        "-f", "concat",
        "-safe", "0",
        "-i", str(listing),
        "-c", "copy",
        "-movflags", "+faststart",
        str(final)
    ])

    # Subtitle
    buat_srt(
        scenes,
        lengths,
        ROOT / "subtitle.srt"
    )

    # ======================================
    # 10. QUALITY CONTROL
    # ======================================

    log("Tahap 4: Quality Control")

    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v", "error",
                "-show_streams",
                "-show_format",
                "-of", "json",
                str(final)
            ],
            text=True
        )
    )

    streams = info.get("streams", [])

    video = next(
        (
            s for s in streams
            if s.get("codec_type") == "video"
        ),
        None
    )

    audio_stream = next(
        (
            s for s in streams
            if s.get("codec_type") == "audio"
        ),
        None
    )

    checks = {
        "file_valid": (
            final.exists()
            and final.stat().st_size > 100000
        ),
        "h264": bool(
            video
            and video.get("codec_name") == "h264"
        ),
        "aac_audio": bool(
            audio_stream
            and audio_stream.get("codec_name") == "aac"
        ),
        "720x1280": bool(
            video
            and video.get("width") == W
            and video.get("height") == H
        ),
        "24_fps": bool(
            video
            and video.get("r_frame_rate") == f"{FPS}/1"
        ),
        "five_scenes": len(scenes) == 5
    }

    report = {
        "judul": data["judul_video"],
        "resolusi": f"{W}x{H}",
        "fps": FPS,
        "durasi_detik": round(
            float(info["format"]["duration"]),
            2
        ),
        "ukuran_mb": round(
            final.stat().st_size / 1048576,
            2
        ),
        "jumlah_adegan": len(scenes),
        "pemeriksaan": checks,
        "lulus_verifikasi": all(checks.values()),
        "status": "MENUNGGU PERSETUJUAN CEO"
    }

    (ROOT / "laporan.json").write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    log(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        )
    )

    if not report["lulus_verifikasi"]:
        raise RuntimeError(
            "Quality Control gagal. Video belum siap."
        )

    log("PRODUKSI SELESAI.")
    log("Video menunggu pemeriksaan dan persetujuan CEO.")


# ==========================================
# 11. EKSEKUSI
# ==========================================

if __name__ == "__main__":

    try:
        main()

    except Exception as error:

        log(f"PRODUKSI GAGAL: {error}")
        raise
