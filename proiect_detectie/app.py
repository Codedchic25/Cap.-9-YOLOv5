import os
import sqlite3
import threading
import time
from datetime import datetime

import cv2
import torch
from flask import Flask, Response, jsonify, render_template, request

app = Flask(__name__)

# Configurări directoare de bază
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
VIDEO_PATH = os.path.join(PROJECT_ROOT, "assets", "snapshots", "input_video.mp4")
SNAPSHOT_DIR = os.path.join(PROJECT_ROOT, "assets", "snapshots", "snapshots")
os.makedirs(SNAPSHOT_DIR, exist_ok=True)

DB_PATH = os.path.join(PROJECT_ROOT, "securitate.db")


def initializare_baza_date():
    conn = sqlite3.connect(DB_PATH)
    conn.cursor().execute(
        "CREATE TABLE IF NOT EXISTS alerte (id INTEGER PRIMARY KEY AUTOINCREMENT, obiect TEXT, timp TEXT)"
    )
    conn.commit()
    conn.close()


initializare_baza_date()

DICȚIONAR_CLASE = {
    "person": "Persoana",
    "backpack": "Rucsac_Suspect",
    "handbag": "Geanta_Abandonata",
    "suitcase": "Troller_Bagaj",
    "bicycle": "Bicicleta",
    "motorcycle": "Motocicleta",
    "car": "Vehicul_Usor",
    "truck": "Vehicul_Greu",
    "bus": "Autobuz",
    "dog": "Animal_Caine",
    "cat": "Animal_Pisica",
    "vase": "Vaza",
    "potted plant": "Planta_ghiveci",
    "umbrella": "Umbrela",
    "spoon": "Lingura",
}

TRIPWIRE_PROCENT = 0.65
ALARMA_MUTED = False
last_saved_time = 0

print("[INFO] Se încarcă YOLOv5...")
model = torch.hub.load("ultralytics/yolov5", "yolov5s", pretrained=True)


def curatare_automata_capturi():
    while True:
        try:
            acum = time.time()
            if os.path.exists(SNAPSHOT_DIR):
                for f in os.listdir(SNAPSHOT_DIR):
                    cale = os.path.join(SNAPSHOT_DIR, f)
                    if os.path.isfile(cale) and (acum - os.path.getmtime(cale)) > 86400:
                        os.remove(cale)
        except Exception as e:
            print(f"Eroare stocare: {e}")
        time.sleep(600)


def generate_frames():
    global last_saved_time, TRIPWIRE_PROCENT, ALARMA_MUTED
    cap = cv2.VideoCapture(VIDEO_PATH, cv2.CAP_FFMPEG)

    while True:
        start_fps = time.time()
        success, frame = cap.read()
        if not success:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            continue

        h, w = frame.shape[:2]
        linie_y = int(h * TRIPWIRE_PROCENT)

        start_ai = time.time()
        results = model(frame)
        inference_ms = int((time.time() - start_ai) * 1000)

        # REPARARE CRITICĂ: Preluăm lista de DataFrames din obiectul YOLOv5
        df_list = results.pandas().xyxy
        intrus_acum = False
        nume_intrus = ""
        annotated_frame = frame.copy()

        # Validăm corect existența listei și a DataFrame-ului din interiorul ei
        if df_list and len(df_list) > 0:
            df = df_list[0]
            if not df.empty:
                for _, row in df.iterrows():
                    if row["confidence"] > 0.25:
                        clasa_ro = DICȚIONAR_CLASE.get(
                            str(row["name"]), str(row["name"])
                        )
                        x1, y1, x2, y2 = (
                            int(row["xmin"]),
                            int(row["ymin"]),
                            int(row["xmax"]),
                            int(row["ymax"]),
                        )

                        cy = int((y1 + y2) / 2)
                        cv2.circle(
                            annotated_frame,
                            (int((x1 + x2) / 2), cy),
                            4,
                            (255, 0, 0),
                            -1,
                        )
                        cv2.rectangle(
                            annotated_frame, (x1, y1), (x2, y2), (0, 255, 0), 2
                        )
                        cv2.putText(
                            annotated_frame,
                            clasa_ro,
                            (x1, y1 - 5),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.5,
                            (0, 255, 255),
                            1,
                        )

                        if cy > linie_y:
                            intrus_acum = True
                            nume_intrus = clasa_ro
                            if (time.time() - last_saved_time) > 1.0:
                                timp_f = datetime.now().strftime("%H:%M:%S")
                                cv2.imwrite(
                                    os.path.join(
                                        SNAPSHOT_DIR,
                                        f"ALERT_{nume_intrus}_{datetime.now().strftime('%H%M%S')}.jpg",
                                    ),
                                    frame,
                                )
                                try:
                                    conn = sqlite3.connect(DB_PATH)
                                    conn.cursor().execute(
                                        "INSERT INTO alerte (obiect, timp) VALUES (?, ?)",
                                        (nume_intrus, timp_f),
                                    )
                                    conn.commit()
                                    conn.close()
                                except Exception:
                                    pass
                                last_saved_time = time.time()

        col_linie = (
            (0, 165, 255)
            if ALARMA_MUTED
            else ((0, 0, 255) if intrus_acum else (0, 255, 0))
        )
        cv2.line(annotated_frame, (0, linie_y), (w, linie_y), col_linie, 2)

        fps = (
            int(1 / (time.time() - start_fps)) if (time.time() - start_fps) > 0 else 30
        )
        stare = "MUTED" if ALARMA_MUTED else ("ALERTA" if intrus_acum else "SECURIZAT")
        cv2.putText(
            annotated_frame,
            f"Sistem: {stare} | FPS: {fps} | AI: {inference_ms}ms",
            (15, 25),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (0, 255, 255),
            2,
        )

        ret, buffer = cv2.imencode(".jpg", annotated_frame)
        if ret:
            yield (
                b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                + buffer.tobytes()
                + b"\r\n"
            )
        time.sleep(0.01)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/video_feed")
def video_feed():
    return Response(
        generate_frames(), mimetype="multipart/x-mixed-replace; boundary=frame"
    )

@app.route("/get_alerts")
def get_alerts():
    try:
        conn = sqlite3.connect(DB_PATH)
        randuri = (
            conn.cursor()
            .execute("SELECT obiect, timp FROM alerte ORDER BY id DESC LIMIT 5")
            .fetchall()
        )
        conn.close()
        # CORECTAT: Extragem corect elementele din tuplu (r[0] este obiectul, r[1] este timpul)
        return jsonify([{"obiect": str(r[0]), "timp": str(r[1])} for r in randuri])
    except Exception:
        return jsonify([])


@app.route("/update_settings", methods=["POST"])
def update_settings():
    global TRIPWIRE_PROCENT, ALARMA_MUTED
    try:
        data = request.get_json()
        if "procent" in data:
            TRIPWIRE_PROCENT = float(data["procent"])
        if "muted" in data:
            ALARMA_MUTED = bool(data["muted"])
        return jsonify({"status": "succes"})
    except Exception:
        return jsonify({"status": "eroare"}), 400

if __name__ == "__main__":
    threading.Thread(target=curatare_automata_capturi, daemon=True).start()
    app.run(host="0.0.0.0", port=5000, debug=False)
