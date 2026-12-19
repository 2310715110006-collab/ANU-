import asyncio, io, json, math, os, re, subprocess, sys
from pathlib import Path
import requests, edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H, FPS = 720, 1280, 24
VOICE = os.getenv("SUARA", "id-ID-ArdiNeural")
MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
TITLE = os.getenv("JUDUL", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
PEXELS_KEY = os.getenv("PEXELS_API_KEY", "").strip()
ROOT = Path(os.getenv("OUTPUT_DIR", "hasil"))
ASSETS, AUDIOS, CLIPS = ROOT/"aset", ROOT/"audio", ROOT/"klip"
for folder in (ROOT, ASSETS, AUDIOS, CLIPS):
    folder.mkdir(parents=True, exist_ok=True)

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "ANDARIS-TV/1.0"

def log(message):
    print(f"[ANDARIS TV] {message}", flush=True)

def run(command):
    subprocess.run(command, check=True)

def require_ffmpeg():
    for tool in ("ffmpeg", "ffprobe"):
        subprocess.run([tool, "-version"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)

def parse_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Gemini tidak mengembalikan JSON yang valid.")
    return json.loads(text[start:end+1])

def buat_naskah(topik, key):
    prompt = f"""
Buat naskah video ANDARIS TV berbahasa Indonesia berdasarkan topik: {topik}
Keluarkan HANYA JSON valid:
{{"judul_video":"judul singkat","adegan":[{{"judul":"maks 5 kata",
"narasi":"1-2 kalimat","kata_kunci":"english photo search keyword"}}]}}
Aturan: tepat 5 adegan yang runtut; adegan pertama hook kuat; total narasi
sekitar 115-145 kata; gaya santai, informatif, mudah dipahami; fakta akurat,
jangan mengarang angka; kata kunci foto konkret dalam bahasa Inggris.
"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    r = SESSION.post(url, headers={"x-goog-api-key": key},
        json={"contents":[{"parts":[{"text":prompt}]}],
              "generationConfig":{"responseMimeType":"application/json",
                                  "temperature":0.7,"maxOutputTokens":1800}},
        timeout=90)
    if not r.ok:
        raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:900]}")
    candidates = r.json().get("candidates", [])
    if not candidates:
        raise RuntimeError("Gemini tidak menghasilkan naskah.")
    parts = candidates[0].get("content", {}).get("parts", [])
    raw = "\n".join(p.get("text","") for p in parts)
    data = parse_json(raw)
    scenes = data.get("adegan")
    if not isinstance(scenes, list) or len(scenes) != 5:
        raise ValueError("Gemini harus menghasilkan tepat 5 adegan.")
    cleaned = []
    for i, s in enumerate(scenes, 1):
        if not all(str(s.get(k, "")).strip() for k in ("judul","narasi","kata_kunci")):
            raise ValueError(f"Adegan {i} tidak lengkap.")
        cleaned.append({k: str(s[k]).strip() for k in ("judul","narasi","kata_kunci")})
    if sum(len(s["narasi"].split()) for s in cleaned) < 65:
        raise ValueError("Naskah terlalu pendek; jalankan ulang.")
    return {"judul_video": str(data.get("judul_video") or topik), "adegan": cleaned}

def font(size, bold=True):
    names = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
    ]
    for name in names:
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default()

def fallback_visual(seed):
    import random
    rng = random.Random(seed)
    img = Image.new("RGB", (W,H))
    pix = img.load()
    for y in range(H):
        t = y/H
        c = (int(7+15*t), int(20+45*t), int(40+65*t))
        for x in range(W): pix[x,y] = c
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(25):
        x,y = rng.randrange(W),rng.randrange(H)
        r = rng.randrange(8,35)
        d.ellipse((x-r,y-r,x+r,y+r), outline=(120,210,255,75), width=3)
    return img

def cari_foto(keyword, key, index):
    if not key:
        log("PEXELS_API_KEY kosong; memakai visual grafis cadangan.")
        return fallback_visual(index)
    try:
        r = SESSION.get("https://api.pexels.com/v1/search",
            headers={"Authorization":key},
            params={"query":keyword,"orientation":"portrait","per_page":8}, timeout=30)
        r.raise_for_status()
        photos = r.json().get("photos", [])
        for photo in photos:
            url = photo.get("src",{}).get("large2x") or photo.get("src",{}).get("large")
            if url:
                image = SESSION.get(url, timeout=45)
                image.raise_for_status()
                return ImageOps.fit(Image.open(io.BytesIO(image.content)).convert("RGB"),
                                    (W,H), method=Image.Resampling.LANCZOS)
        raise ValueError("Foto tidak ditemukan.")
    except Exception as e:
        log(f"Pexels gagal ({e}); memakai visual cadangan.")
        return fallback_visual(index)

def bungkus(draw, text, f, max_width):
    lines, current = [], ""
    for word in text.split():
        test = (current+" "+word).strip()
        if draw.textbbox((0,0),test,font=f)[2] <= max_width:
            current = test
        else:
            if current: lines.append(current)
            current = word
    if current: lines.append(current)
    return lines

def tulis_tengah(draw, text, y, f, fill, max_width=620):
    lines = bungkus(draw,text,f,max_width)
    for i,line in enumerate(lines):
        draw.text((W//2,y+i*int(f.size*1.2)),line,font=f,fill=fill,
                  anchor="ma",stroke_width=3,stroke_fill=(0,0,0,220))
    return len(lines)*int(f.size*1.2)

def durasi(path):
    return float(subprocess.check_output(["ffprobe","-v","error",
        "-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",
        str(path)],text=True).strip())

async def buat_audio(text, path):
    await edge_tts.Communicate(text,VOICE,rate="+3%").save(str(path))

def render(adegan, foto, audio, output, index, total):
    length = durasi(audio)+0.15
    frames = max(1,math.ceil(length*FPS))
    chunks = [" ".join(adegan["narasi"].split()[i:i+5])
              for i in range(0,len(adegan["narasi"].split()),5)]
    p = subprocess.Popen(["ffmpeg","-y","-loglevel","error",
        "-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}","-r",str(FPS),"-i","-",
        "-i",str(audio),"-map","0:v:0","-map","1:a:0","-c:v","libx264",
        "-preset","veryfast","-crf","21","-pix_fmt","yuv420p",
        "-c:a","aac","-b:a","160k","-af","apad","-t",f"{frames/FPS:.3f}",
        "-movflags","+faststart",str(output)],stdin=subprocess.PIPE)
    try:
        for i in range(frames):
            t=i/max(1,frames-1)
            zoom=1+0.10*t
            cw,ch=int(W/zoom),int(H/zoom)
            maxx,maxy=max(0,foto.width-cw),max(0,foto.height-ch)
            x,y=int(maxx*(0.3+0.4*t)),int(maxy*(0.25+0.5*t))
            frame=foto.crop((x,y,x+cw,y+ch)).resize((W,H),Image.Resampling.LANCZOS)
            frame=Image.alpha_composite(frame.convert("RGBA"),
                Image.new("RGBA",(W,H),(0,0,0,55)))
            d=ImageDraw.Draw(frame,"RGBA")
            d.rounded_rectangle((35,38,245,92),radius=18,
                fill=(3,20,38,210),outline=(120,205,255,170),width=2)
            d.text((54,51),"ANDARIS TV",font=font(23),fill="white")
            d.text((W-38,56),f"{index+1:02d}/{total:02d}",
                   font=font(22),fill="white",anchor="ra")
            reveal=min(1,i/max(1,int(FPS*.7)))
            reveal=1-(1-reveal)**3
            title_y=int(220+(1-reveal)*100)
            title_h=tulis_tengah(d,adegan["judul"].upper(),title_y,font(58),
                                 (255,218,75,255))
            d.rounded_rectangle((W//2-int(130*reveal),title_y+title_h+18,
                W//2+int(130*reveal),title_y+title_h+26),radius=5,
                fill=(255,90,115,255))
            caption=chunks[min(len(chunks)-1,int((i/frames)*len(chunks)))]
            d.rounded_rectangle((32,930,W-32,1095),radius=24,
                fill=(0,0,0,165),outline=(255,255,255,65),width=2)
            tulis_tengah(d,caption,970,font(39),(255,255,255,255),610)
            p.stdin.write(frame.convert("RGB").tobytes())
    except BrokenPipeError:
        raise RuntimeError("FFmpeg berhenti saat menerima frame.")
    finally:
        if p.stdin: p.stdin.close()
    if p.wait()!=0:
        raise RuntimeError(f"FFmpeg gagal merender adegan {index+1}.")

def srt_time(sec):
    ms=max(0,int(sec*1000))
    h,ms=divmod(ms,3600000); m,ms=divmod(ms,60000); s,ms=divmod(ms,1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def buat_srt(scenes, lengths, path):
    entries=[]; elapsed=0; number=1
    for scene,length in zip(scenes,lengths):
        words=scene["narasi"].split()
        chunks=[" ".join(words[i:i+5]) for i in range(0,len(words),5)]
        step=length/max(1,len(chunks))
        for j,chunk in enumerate(chunks):
            entries.append(f"{number}\n{srt_time(elapsed+j*step)} --> "
                           f"{srt_time(elapsed+(j+1)*step)}\n{chunk}\n")
            number+=1
        elapsed+=length
    path.write_text("\n".join(entries),encoding="utf-8")

def main():
    require_ffmpeg()
    topic=TITLE or input("Video tentang apa? ").strip()
    gemini=GEMINI_KEY or input("API key Gemini: ").strip()
    pexels=PEXELS_KEY or input("API key Pexels (boleh kosong): ").strip()
    if not topic or not gemini:
        raise RuntimeError("Judul dan GEMINI_API_KEY wajib tersedia.")

    log(f"Membuat naskah: {topic}")
    data=buat_naskah(topic,gemini)
    scenes=data["adegan"]
    (ROOT/"naskah.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    (ROOT/"naskah.txt").write_text("\n\n".join(
        f"ADEGAN {i+1}: {s['judul']}\n{s['narasi']}" for i,s in enumerate(scenes)),
        encoding="utf-8")

    clips=[]; lengths=[]
    for i,scene in enumerate(scenes):
        log(f"Mengerjakan adegan {i+1}/5: {scene['judul']}")
        photo=cari_foto(scene["kata_kunci"],pexels,i)
        photo.save(ASSETS/f"foto_{i+1:02d}.jpg",quality=92)
        audio=AUDIOS/f"suara_{i+1:02d}.mp3"
        clip=CLIPS/f"adegan_{i+1:02d}.mp4"
        asyncio.run(buat_audio(scene["narasi"],audio))
        render(scene,photo,audio,clip,i,len(scenes))
        clips.append(clip); lengths.append(durasi(audio)+0.15)

    listing=ROOT/"daftar.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in clips),encoding="utf-8")
    final=ROOT/"ANDARIS_TV.mp4"
    run(["ffmpeg","-y","-loglevel","error","-f","concat","-safe","0",
         "-i",str(listing),"-c","copy","-movflags","+faststart",str(final)])
    buat_srt(scenes,lengths,ROOT/"subtitle.srt")

    info=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams",
        "-show_format","-of","json",str(final)],text=True))
    streams=info.get("streams",[])
    v=next((s for s in streams if s.get("codec_type")=="video"),None)
    a=next((s for s in streams if s.get("codec_type")=="audio"),None)
    checks={
        "file_valid":final.exists() and final.stat().st_size>100000,
        "h264":bool(v and v.get("codec_name")=="h264"),
        "aac_audio":bool(a and a.get("codec_name")=="aac"),
        "720x1280":bool(v and v.get("width")==W and v.get("height")==H),
        "24_fps":bool(v and v.get("r_frame_rate")==f"{FPS}/1"),
        "five_scenes":len(scenes)==5
    }
    report={"judul":data["judul_video"],"resolusi":f"{W}x{H}","fps":FPS,
        "durasi_detik":round(float(info["format"]["duration"]),2),
        "ukuran_mb":round(final.stat().st_size/1048576,2),
        "jumlah_adegan":len(scenes),"pemeriksaan":checks,
        "lulus_verifikasi":all(checks.values()),
        "status":"MENUNGGU PERSETUJUAN CEO"}
    (ROOT/"laporan.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    log(json.dumps(report,ensure_ascii=False,indent=2))
    if not report["lulus_verifikasi"]:
        raise RuntimeError("QC gagal. Video belum siap disetujui.")
    log("Selesai. Periksa Artifact sebelum video dipublikasikan.")

if __name__=="__main__":
    try: main()
    except Exception as exc:
        log(f"PRODUKSI GAGAL: {exc}")
        raise
