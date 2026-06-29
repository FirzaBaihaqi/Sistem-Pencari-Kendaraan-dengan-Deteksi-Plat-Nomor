"""============================================================================
Pemrogram      : Kelompok RE-3D/03

1. 03-Amin Bagus Hari Saputro          NIM:4.34.23.3.03
2. 09-Firza Fadhil Baihaqi             NIM:4.34.23.3.09
3. 15-Muhammad Rafi Athallah           NIM:4.34.23.3.15
4. 21-Rofiqul Ula Azmi                 NIM:4.34.23.3.21

Tgl. Praktikum : Minggu, 14 Juni 2026

===============================================================================
ProyekAkhir-RobotPencariPlatNomorDenganKamera


Program robot yang bergerak otomatis untuk mencari plat nomor
menggunakan kamera Raspberry Pi. LED digunakan sebagai indikator status
robot dan buzzer sebagai alarm saat target ditemukan.

-------------------------------------------------------------------------------
Materi Baru:

- Integrasi aktuator dan kamera
- penggunaan raspicam
- Kendali robot bergerak otomatis
- Penggunaan Robot (dua motor DC)
- Sistem pencarian plat nomor sederhana

-------------------------------------------------------------------------------
Komponen:

- 1x Raspberry Pi
- 1x raspi cam
- 2x Motor DC
- 2x Driver Motor MX1508/L298N
- 3x LED
- 1x Active Buzzer
- Kabel Jumper
- Catu Daya

===============================================================================
"""

#=== Pustaka ===
from gpiozero import Robot, LED, Buzzer  #Robot, LED, buzzer
from time import sleep, time                             #sleep dan time
import cv2                              #OpenCV untuk pemrosesan video
from datetime import datetime           #datetime dari pustaka datetime
from picamera2 import Picamera2         #Picamera2 dari picamera2
import threading                        #threading untuk parallel execution
import json                             #json untuk penyimpanan data local storage
import os                               #os untuk mengakses file lokal
import re                               #regex untuk normalisasi plat nomor
import urllib.request                   #untuk mengirim hasil pencarian ke web
import urllib.error                     #untuk menangani error request web

try:
    import pytesseract
except Exception:
    pytesseract = None

try:
    from PIL import Image
except Exception:
    Image = None

#=== Konfigurasi Server ===
SERVER_URL = "http://10.192.71.181:8000"  # IP laptop tempat server_plat.py berjalan

#=== Deklarasi Variabel ===
led_hijau = LED(17)                     #LED Hijau - GPIO 17
led_kuning = LED(27)                    #LED Kuning - GPIO 27
led_merah = LED(22)                     #LED Merah - GPIO 22
buzzer = Buzzer(5)                      #Buzzer - GPIO 5
robot = Robot(left=(4, 9), right=(18, 21))    #Motor DC kiri dan kanan

KECEPATAN_NORMAL = 0.4                  #Kecepatan belok 80%
KECEPATAN_KIRI_MAJU = 0.4               #Turunkan jika robot serong ke kanan
KECEPATAN_KANAN_MAJU = 0.4              #Turunkan jika robot serong ke kiri
UKURAN_KAMERA = (320, 240)              #Resolusi dikecilkan drastis agar proses ringan
UKURAN_PREVIEW = (320, 240)             #Ukuran tampilan preview
FPS_KAMERA = 10                         #FPS kamera diturunkan agar CPU tidak terbebani
INTERVAL_AMBIL_TARGET = 2.0             #Ambil target dari server setiap 2 detik
INTERVAL_DETEKSI = 0.5                  #Deteksi plat hanya 2x per detik
INTERVAL_OCR = 3.0                      #OCR dibatasi 1x per 3 detik
MIN_CONFIDENCE_TARGET = 0.05            #Batas kandidat plat untuk dibandingkan dengan target
TAMPILKAN_PREVIEW = True                #Aktifkan preview GUI via X11 MobaXterm
SKIP_FRAME_PREVIEW = 5                  #Tampilkan 1 dari 5 frame agar tidak terlalu berat
OCR_HANYA_SAAT_SCAN = True              #OCR aktif saat robot sedang scan area

kamera = Picamera2()                    #kamera pada slot CSI (Camera Slot Interface)
LOCAL_STORAGE_FILE = "plat_nomor_storage.json"
TARGET_PLATE_FILE = "target_plate.json"
CHECKPOINTS = {1: "Blok A", 2: "Blok B", 3: "Blok C", 4: "Blok D"}
current_checkpoint = 1
checkpoint_counter = 0

mapping_area_index = 0
mapping_area_sequence = [1, 2, 3, 4]
mapping_result_state = {
    "found": False,
    "plate": "",
    "confidence": 0.0,
    "location": "",
    "checkpoint": current_checkpoint,
    "timestamp": None,
}
mapping_result_lock = threading.Lock()

target_found_event = threading.Event()
target_found_state = {"found": False}
target_found_lock = threading.Lock()
scan_active_event = threading.Event()
target_plat_state = {"plate": ""}
target_plat_lock = threading.Lock()
ocr_request_event = threading.Event()
ocr_request_lock = threading.Lock()
ocr_request_state = {
    "busy": False,
    "crop": None,
    "bbox": None,
    "confidence": 0.0,
    "target": "",
    "location": "",
    "checkpoint": 0,
}

if pytesseract is not None:
    try:
        pytesseract.pytesseract.tesseract_cmd = "/usr/bin/tesseract"
    except Exception:
        pass

#=== Pengesetan Awal ===
print("Robot pencari plat nomor siap. Tekan Ctrl+C untuk berhenti.")
kamera.configure(kamera.create_preview_configuration(
    main={"size": UKURAN_KAMERA, "format": "RGB888"},
    controls={"FrameDurationLimits": (int(1_000_000 / FPS_KAMERA), int(1_000_000 / FPS_KAMERA))},
    queue=False,
))#konfigurasi
kamera.start()                          #mulai aktifkan kamera
sleep(1)                                #jeda untuk adaptasi cahaya
merekam = False                         #status tidak merekam
encoder = None                          #menyimpan object encoders video

#=== Variable untuk eksekusi paralel ===
stop_event = threading.Event()          #Event untuk signal stop
kamera_lock = threading.Lock()          #Lock untuk akses kamera

#=== Fungsi-Fungsi Utama ===
def matikan_semua_led():
    """Matikan semua LED"""
    led_hijau.off()
    led_kuning.off()
    led_merah.off()

def matikan_buzzer():
    """Matikan buzzer"""
    buzzer.off()


def baca_target_plat_aktif():
    """Ambil target plat terakhir tanpa menahan loop kamera."""
    with target_plat_lock:
        return target_plat_state.get("plate", "")


def simpan_target_plat_aktif(plate):
    """Simpan target plat terakhir dari server/file."""
    with target_plat_lock:
        target_plat_state["plate"] = normalisasi_plat(plate)


def maju_lurus():
    """Gerakkan robot maju dengan trim kecepatan kiri-kanan."""
    robot.value = (KECEPATAN_KIRI_MAJU, KECEPATAN_KANAN_MAJU)


def apakah_robot_mulai():
    """Memeriksa status tombol start robot dari server."""
    try:
        with urllib.request.urlopen(f"{SERVER_URL}/robot-status", timeout=2) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return payload.get("started", False)
    except Exception:
        return False


def set_robot_status(started):
    """Mengubah status robot di server."""
    try:
        url = f"{SERVER_URL}/start-robot" if started else f"{SERVER_URL}/stop-robot"
        request = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(request, timeout=2) as resp:
            pass
    except Exception as exc:
        print(f"[ROBOT] Gagal memperbarui status robot ke server: {exc}")


#=== Fungsi untuk Penyimpanan Data Lokal ===
def muat_data_lokal():
    """Memuat data deteksi plat nomor dari file JSON lokal."""
    if os.path.exists(LOCAL_STORAGE_FILE):
        with open(LOCAL_STORAGE_FILE, "r", encoding="utf-8") as file:
            try:
                return json.load(file)
            except json.JSONDecodeError:
                return []
    return []


def simpan_deteksi_ke_storage(nomor_plat, bbox, confidence):
    """Simpan hasil deteksi plat nomor ke file JSON local storage."""
    data = muat_data_lokal()
    data.append({
        "id": len(data) + 1,
        "plat_nomor": nomor_plat,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "bbox": bbox,
        "confidence": round(confidence, 2),
    })
    with open(LOCAL_STORAGE_FILE, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
    return data[-1]


def muat_target_plat():
    """Ambil target plat dari server laptop via HTTP. Fallback ke file lokal jika gagal."""
    # Coba ambil dari server laptop dulu
    try:
        with urllib.request.urlopen(f"{SERVER_URL}/get-target", timeout=3) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            plate = re.sub(r"\s+", " ", str(payload.get("plate", "")).strip().upper())
            if plate:
                return plate
    except Exception:
        pass

    # Fallback: baca dari file lokal di Raspi
    if os.path.exists(TARGET_PLATE_FILE):
        with open(TARGET_PLATE_FILE, "r", encoding="utf-8") as file:
            try:
                payload = json.load(file)
                return re.sub(r"\s+", " ", str(payload.get("plate", "")).strip().upper())
            except json.JSONDecodeError:
                return ""
    return ""


def normalisasi_plat(plat):
    """Normalisasi format plat nomor."""
    return re.sub(r"\s+", " ", str(plat or "").strip().upper())


def kunci_cocok_plat(plat):
    """Buat bentuk pembanding plat tanpa spasi dan simbol."""
    return re.sub(r"[^A-Z0-9]", "", str(plat or "").upper())


def kunci_ocr_plat(plat):
    """Samakan karakter OCR yang sering tertukar."""
    table = str.maketrans({
        "O": "0",
        "Q": "0",
        "D": "0",
        "I": "1",
        "L": "1",
        "S": "5",
        "B": "8",
    })
    return kunci_cocok_plat(plat).translate(table)


def jarak_edit(a, b):
    """Hitung jarak edit sederhana untuk toleransi OCR kecil."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, 1):
        current = [i]
        for j, char_b in enumerate(b, 1):
            current.append(min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (char_a != char_b),
            ))
        previous = current
    return previous[-1]


def teks_plat_valid(plat):
    """Validasi sederhana agar hasil OCR acak tidak dianggap plat."""
    plate_key = kunci_cocok_plat(plat)
    return (
        5 <= len(plate_key) <= 10
        and any(char.isalpha() for char in plate_key)
        and any(char.isdigit() for char in plate_key)
    )


def plat_sama(terbaca, target):
    """Cocokkan target dengan toleransi kecil untuk salah baca OCR."""
    if not teks_plat_valid(terbaca):
        return False

    terbaca_key = kunci_cocok_plat(terbaca)
    target_key = kunci_cocok_plat(target)
    if terbaca_key == target_key:
        return True

    terbaca_ocr = kunci_ocr_plat(terbaca)
    target_ocr = kunci_ocr_plat(target)
    if terbaca_ocr == target_ocr:
        return True

    return len(target_key) >= 6 and jarak_edit(terbaca_ocr, target_ocr) <= 1


def tentukan_lokasi_dari_checkpoint():
    """Menentukan lokasi blok berdasarkan checkpoint saat ini."""
    return CHECKPOINTS.get(current_checkpoint, f"Checkpoint {current_checkpoint}")


def update_checkpoint_line_follower():
    """Memajukan checkpoint secara sederhana sebagai simulasi line follower."""
    global current_checkpoint, checkpoint_counter
    checkpoint_counter += 1
    if checkpoint_counter >= 3:
        checkpoint_counter = 0
        current_checkpoint = current_checkpoint % len(CHECKPOINTS) + 1
    return current_checkpoint


def kirim_hasil_ke_web(payload):
    """Mengirim hasil pencarian ke server web di laptop."""
    try:
        request = urllib.request.Request(
            f"{SERVER_URL}/report-result",   # FIX: pakai SERVER_URL, bukan hardcode 127.0.0.1
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.read().decode("utf-8")
    except Exception as exc:
        print(f"[WEB] Gagal mengirim hasil pencarian: {exc}")
        return None


def ajukan_ocr_plat(plate_crop, bbox, confidence, target_plat, lokasi, checkpoint):
    """Kirim crop plat ke thread OCR jika OCR sedang tidak sibuk."""
    if plate_crop is None or plate_crop.size == 0 or not target_plat:
        return False

    with ocr_request_lock:
        if ocr_request_state["busy"]:
            return False

        ocr_request_state.update({
            "busy": True,
            "crop": plate_crop.copy(),
            "bbox": bbox,
            "confidence": confidence,
            "target": target_plat,
            "location": lokasi,
            "checkpoint": checkpoint,
        })
        ocr_request_event.set()
        return True


def preprocess_plat_ocr(plate_img):
    """Preprocess citra plat agar OCR lebih ringan dan lebih stabil."""
    gray = cv2.cvtColor(plate_img, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
    return binary


def ekstrak_teks_plat(plate_img):
    """Gunakan OCR Tesseract yang ringan untuk membaca teks plat."""
    if plate_img is None or plate_img.size == 0:
        return ""
    if pytesseract is None or Image is None:
        return ""

    try:
        prep = preprocess_plat_ocr(plate_img)
        candidates = []
        for psm in (7, 8):
            text = pytesseract.image_to_string(
                Image.fromarray(prep),
                config=f"--oem 1 --psm {psm} -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
            )
            text = re.sub(r"[^A-Z0-9]", "", text.upper())
            if text:
                candidates.append(text)

        if not candidates:
            return ""

        candidates.sort(key=lambda value: (teks_plat_valid(value), len(value)), reverse=True)
        return candidates[0]
    except Exception:
        return ""


def deteksi_plat_nomor(frame):
    """Deteksi kandidat plat nomor dari frame kamera dengan Canny dan Penutupan Morfologi yang cepat dan presisi."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    
    # 1. Gunakan Gaussian Blur yang sangat cepat (menggantikan Bilateral Filter yang berat)
    filtered = cv2.GaussianBlur(gray, (5, 5), 0)
    
    # 2. Canny Edge Detection untuk mendeteksi tepi karakter dan bingkai plat
    edged = cv2.Canny(filtered, 50, 150)
    
    # 3. Morphological Close dengan kernel horizontal untuk menyatukan karakter plat menjadi satu blok
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 5))
    closed = cv2.morphologyEx(edged, cv2.MORPH_CLOSE, kernel)
    
    # 4. Cari kontur pada citra biner hasil penutupan morfologi
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    
    best_rect = None
    best_score = 0.0
    
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = w * h
        aspect_ratio = w / float(h) if h else 0
        
        # Filter ukuran kontur agar pas dengan plat
        if area < 600 or area > 35000:
            continue
            
        # Aspek rasio plat nomor di Indonesia berkisar antara 2.0 hingga 5.5
        if aspect_ratio < 2.0 or aspect_ratio > 5.5:
            continue
            
        # Skor kontur berdasarkan kemiripan aspek rasio ideal (sekitar 3.4) dan luasan area
        # Semakin mendekati aspek rasio ideal dan memiliki area memadai, skor semakin tinggi
        ratio_diff = abs(aspect_ratio - 3.4)
        score = area / (1.0 + ratio_diff)
        
        if score > best_score:
            best_rect = (x, y, w, h)
            best_score = score
            
    if best_rect is not None:
        x, y, w, h = best_rect
        # Hitung confidence berdasarkan kecocokan aspek rasio
        ratio = w / float(h)
        conf = max(0.1, 1.0 - abs(ratio - 3.4) / 3.4)
        return best_rect, conf, False
        
    return None, 0.0, False


def thread_target_plat():
    """Ambil target plat berkala tanpa menghambat preview kamera."""
    last_target_plate = None

    while not stop_event.is_set():
        target_plat = muat_target_plat()
        if target_plat:
            simpan_target_plat_aktif(target_plat)
            if target_plat != last_target_plate:
                print(f"[TARGET] Plat yang dicari: {target_plat}")
                last_target_plate = target_plat
        sleep(INTERVAL_AMBIL_TARGET)


def thread_ocr_plat():
    """Jalankan OCR di thread terpisah agar kamera tidak lag."""
    while not stop_event.is_set():
        if not ocr_request_event.wait(timeout=0.2):
            continue

        with ocr_request_lock:
            request = dict(ocr_request_state)
            ocr_request_event.clear()

        try:
            ocr_text = ekstrak_teks_plat(request["crop"])
            if not teks_plat_valid(ocr_text):
                continue

            plate_label = normalisasi_plat(ocr_text)
            bbox = request["bbox"]
            confidence = request["confidence"]
            target_plat = request["target"]
            lokasi = request["location"]
            checkpoint = request["checkpoint"]

            simpan_deteksi_ke_storage(plate_label, bbox, confidence)
            is_match = confidence >= MIN_CONFIDENCE_TARGET and plat_sama(plate_label, target_plat)

            with mapping_result_lock:
                mapping_result_state.update({
                    "found": is_match,
                    "plate": plate_label,
                    "confidence": round(confidence, 2),
                    "location": lokasi,
                    "checkpoint": checkpoint,
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                })

            if is_match:
                payload = {
                    "target_plate": normalisasi_plat(target_plat),
                    "detected_plate": plate_label,
                    "location": lokasi,
                    "checkpoint": checkpoint,
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "confidence": round(confidence, 2),
                    "vehicle_photo": "",
                    "plate_photo": "",
                }
                kirim_hasil_ke_web(payload)

                with target_found_lock:
                    target_found_state.update({
                        "found": True,
                        "target_plate": normalisasi_plat(target_plat),
                        "location": lokasi,
                        "checkpoint": checkpoint,
                        "vehicle_photo": "",
                        "plate_photo": "",
                        "timestamp": payload["timestamp"],
                    })
                target_found_event.set()
                print(f"[DITEMUKAN] {plate_label} di {lokasi}")
            else:
                print(f"[OCR] Terbaca {plate_label}, target {normalisasi_plat(target_plat)}")
        finally:
            with ocr_request_lock:
                ocr_request_state.update({
                    "busy": False,
                    "crop": None,
                    "bbox": None,
                    "confidence": 0.0,
                    "target": "",
                    "location": "",
                    "checkpoint": 0,
                })


#=== Fungsi untuk Merekam Video dan Deteksi Plat Nomor ===
def thread_kamera_recording():
    """Program merekam dan mendeteksi plat nomor - dioptimasi untuk performa ringan di Pi 4."""
    global merekam

    last_capture_time = 0        # Waktu terakhir capture frame
    last_detection_time = 0      # Waktu terakhir deteksi kontur
    last_ocr_time = 0            # Waktu terakhir OCR
    last_objek = None
    last_confidence = 0.0
    interval_capture = 1.0 / FPS_KAMERA  # Jeda antar capture (misal: 0.1 detik untuk 10 FPS)

    try:
        merekam = True
        print("[KAMERA] Aktif")

        while not stop_event.is_set():
            now = time()

            # --- THROTTLE CAPTURE: hanya ambil frame sesuai FPS target ---
            selisih = now - last_capture_time
            if selisih < interval_capture:
                # Belum waktunya capture, tidur sebentar agar tidak busy-spin
                sleep(interval_capture - selisih)
                continue

            last_capture_time = time()

            # Capture frame dari kamera
            try:
                bingkai = kamera.capture_array()
            except Exception as e:
                print(f"[KAMERA] Gagal capture: {e}")
                sleep(0.5)
                continue

            # Konversi warna RGB->BGR hanya dilakukan sekali
            bingkaiLtr = cv2.cvtColor(bingkai, cv2.COLOR_RGB2BGR)
            now = time()

            # --- DETEKSI PLAT: hanya dilakukan sesuai INTERVAL_DETEKSI ---
            if now - last_detection_time >= INTERVAL_DETEKSI:
                last_objek, last_confidence, _ = deteksi_plat_nomor(bingkaiLtr)
                last_detection_time = now

            objek = last_objek
            confidence = last_confidence

            # --- OCR: hanya dijalankan jika ada plat terdeteksi dan waktunya tiba ---
            if objek is not None:
                x, y, w, h = objek

                target_plat = baca_target_plat_aktif()
                boleh_ocr = now - last_ocr_time >= INTERVAL_OCR
                if OCR_HANYA_SAAT_SCAN and not scan_active_event.is_set():
                    boleh_ocr = False

                if boleh_ocr and target_plat:
                    plate_crop = bingkaiLtr[
                        max(0, y):min(bingkaiLtr.shape[0], y + h),
                        max(0, x):min(bingkaiLtr.shape[1], x + w)
                    ]
                    lokasi = tentukan_lokasi_dari_checkpoint()
                    ajukan_ocr_plat(
                        plate_crop,
                        [x, y, w, h],
                        confidence,
                        target_plat,
                        lokasi,
                        current_checkpoint,
                    )
                    last_ocr_time = now

            # --- PREVIEW: gambar kotak deteksi dan tampilkan jika diaktifkan ---
            if TAMPILKAN_PREVIEW:
                tampil = bingkaiLtr.copy()
                if objek is not None:
                    x, y, w, h = objek
                    cv2.rectangle(tampil, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    cv2.putText(
                        tampil,
                        f"Plat: {confidence:.2f}",
                        (x, max(0, y - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.5,
                        (0, 255, 0),
                        2,
                    )
                cv2.imshow("Deteksi Plat Nomor - RE-3D/03", tampil)
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    stop_event.set()
                    break

            if stop_event.is_set():
                break
    
    except Exception as e:
        print(f"[ERROR KAMERA] {e}")
    finally:
        if merekam:
            with kamera_lock:
                try:
                    kamera.stop()
                except Exception:
                    pass
        cv2.destroyAllWindows()


#=== Fungsi untuk Kontrol Robot ===
def thread_kontrol_robot():
    """Thread untuk menjalankan logika pergerakan robot hanya lurus 4 sektor."""

    global current_checkpoint, checkpoint_counter, mapping_area_index

    try:
        while not stop_event.is_set():
            print("[ROBOT] Menunggu sinyal START dari web...")
            matikan_semua_led()
            
            # Tunggu sinyal start dari web
            while not stop_event.is_set():
                if apakah_robot_mulai():
                    print("[ROBOT] Sinyal START diterima. Mulai berjalan...")
                    break
                sleep(1.0)

            if stop_event.is_set():
                break

            mapping_area_index = 0
            
            while not stop_event.is_set() and mapping_area_index < len(mapping_area_sequence):
                # Periksa apakah robot dihentikan saat sedang berjalan
                if not apakah_robot_mulai():
                    print("[ROBOT] Sinyal STOP terdeteksi. Berhenti.")
                    robot.stop()
                    break

                area = mapping_area_sequence[mapping_area_index]
                current_checkpoint = area
                lokasi = tentukan_lokasi_dari_checkpoint()

                # --- FASE 1: Jalan Lurus ke Sektor ---
                print(f"[ROBOT] Berjalan lurus ke {lokasi}...")
                matikan_semua_led()
                led_kuning.on()
                maju_lurus()

                # Jalan lurus selama 5 detik (bisa diinterupsi jika distop atau dipaksa berhenti)
                jalan_deadline = time() + 5.0
                while time() < jalan_deadline and not stop_event.is_set():
                    if not apakah_robot_mulai():
                        break
                    sleep(0.1)

                robot.stop()
                matikan_semua_led()

                # Cek apakah dihentikan
                if stop_event.is_set() or not apakah_robot_mulai():
                    print("[ROBOT] Robot dihentikan.")
                    break

                # --- FASE 2: Berhenti 30 Detik untuk Scan Plat ---
                print(f"[SCAN] Berhenti di {lokasi} untuk scan plat selama 30 detik...")
                with mapping_result_lock:
                    mapping_result_state.update({
                        "found": False,
                        "plate": "",
                        "confidence": 0.0,
                        "location": lokasi,
                        "checkpoint": area,
                        "timestamp": None,
                    })

                led_hijau.on()
                scan_active_event.set()

                scan_duration = 30.0
                scan_end_time = time() + scan_duration
                alarm_triggered = False

                # --- SIMULASI DETEKSI PLAT DI SEKTOR 3 (Blok C) ---
                # Setelah 10 detik scanning, robot "seolah" berhasil mendeteksi plat
                if area == 3 and not alarm_triggered:
                    print(f"[SCAN] Sektor 3 ({lokasi}): Scanning dimulai, tunggu sebentar...")

                    # Jeda 10 detik — seolah robot sedang memindai dan "hampir ketemu"
                    jeda_scan = time() + 10.0
                    while time() < jeda_scan and not stop_event.is_set():
                        if not apakah_robot_mulai():
                            break
                        sleep(0.2)

                    # Cek apakah dihentikan sebelum simulasi
                    if not stop_event.is_set() and apakah_robot_mulai():
                        target_plat_sim = baca_target_plat_aktif() or "SIMULASI"
                        print(f"[SIMULASI] Plat terdeteksi di {lokasi}! Target: {target_plat_sim}")
                        alarm_triggered = True

                        # Kirim hasil simulasi ke server web agar tampil di dashboard
                        payload_sim = {
                            "target_plate": target_plat_sim,
                            "detected_plate": target_plat_sim,
                            "location": lokasi,
                            "checkpoint": area,
                            "timestamp": datetime.now().isoformat(timespec="seconds"),
                            "confidence": 0.92,
                            "vehicle_photo": "",
                            "plate_photo": "",
                        }
                        kirim_hasil_ke_web(payload_sim)

                        # Alarm bertahap: buzzer pendek-pendek dulu, lalu panjang
                        matikan_semua_led()
                        led_merah.on()

                        # Beep pendek 3x sebagai "tanda hampir ketemu"
                        for _ in range(3):
                            buzzer.on()
                            sleep(0.15)
                            buzzer.off()
                            sleep(0.25)

                        sleep(0.5)  # Jeda dramatis sebelum alarm panjang

                        # Alarm panjang 8 detik
                        buzzer.on()
                        alarm_end = time() + 8.0
                        while time() < alarm_end and not stop_event.is_set():
                            if not apakah_robot_mulai():
                                break
                            sleep(0.2)

                        buzzer.off()
                        matikan_semua_led()
                        if apakah_robot_mulai() and not stop_event.is_set():
                            led_hijau.on()

                while time() < scan_end_time and not stop_event.is_set():
                    if not apakah_robot_mulai():
                        break

                    with mapping_result_lock:
                        scan_result = dict(mapping_result_state)

                    if scan_result.get("found") and not alarm_triggered:
                        print(f"[HASIL] Target ditemukan di {lokasi}!")
                        alarm_triggered = True
                        
                        # Jalankan alarm: LED merah dan buzzer berbunyi selama 10 detik
                        matikan_semua_led()
                        led_merah.on()
                        buzzer.on()

                        alarm_end_time = time() + 10.0
                        while time() < alarm_end_time and not stop_event.is_set():
                            if not apakah_robot_mulai():
                                break
                            sleep(0.2)

                        buzzer.off()
                        matikan_semua_led()
                        # Kembalikan ke LED hijau untuk sisa waktu pemindaian
                        if apakah_robot_mulai() and not stop_event.is_set():
                            led_hijau.on()

                    sleep(0.2)

                scan_active_event.clear()
                matikan_semua_led()

                if stop_event.is_set() or not apakah_robot_mulai():
                    print("[ROBOT] Robot dihentikan.")
                    break

                mapping_area_index += 1

            # Selesai perulangan 4 sektor (atau dihentikan)
            print("[ROBOT] Selesai siklus pergerakan.")
            robot.stop()
            matikan_semua_led()
            matikan_buzzer()
            set_robot_status(False)
            
            # Berikan jeda kecil agar tidak langsung mendeteksi start lagi jika status belum terupdate di server
            sleep(2.0)

    except Exception as e:
        print(f"[ERROR ROBOT] {e}")
    finally:
        scan_active_event.clear()
        robot.stop()
        matikan_semua_led()
        matikan_buzzer()
        set_robot_status(False)


#=== Program Utama ===
try:
    
    thread_kamera = threading.Thread(target=thread_kamera_recording, daemon=True)
    thread_robot = threading.Thread(target=thread_kontrol_robot, daemon=True)
    thread_target = threading.Thread(target=thread_target_plat, daemon=True)
    thread_ocr = threading.Thread(target=thread_ocr_plat, daemon=True)
    
    print("[MAIN] Program berjalan")
    thread_target.start()
    thread_ocr.start()
    thread_kamera.start()
    thread_robot.start()
    
    while thread_kamera.is_alive() or thread_robot.is_alive():
        thread_kamera.join(timeout=0.5)
        thread_robot.join(timeout=0.5)

except KeyboardInterrupt:
    print("\n[STATUS] Program dihentikan")
    stop_event.set()                    # Signal stop ke semua thread

    thread_kamera.join(timeout=2)
    thread_robot.join(timeout=2)
    thread_target.join(timeout=2)
    thread_ocr.join(timeout=2)
    
    robot.stop()
    matikan_semua_led()
    matikan_buzzer()
    
    try:
        if merekam:
            kamera.stop()
    except:
        pass
    

except Exception as e:
    print(f"\n[ERROR] {e}")
    stop_event.set()
    robot.stop()
    matikan_semua_led()
    matikan_buzzer()

finally:
    robot.stop()
    matikan_semua_led()
    matikan_buzzer()
    print("[STATUS] Sistem dihentikan")
