from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import sqlite3
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

TARGET_PLATE_FILE = os.path.join(BASE_DIR, "target_plate.json")
DB_FILE = os.path.join(BASE_DIR, "search_results.db")
HTML_FILE = os.path.join(BASE_DIR, "website_plat.html")
ROBOT_STATUS_FILE = os.path.join(BASE_DIR, "robot_status.json")


def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS search_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_plate TEXT NOT NULL,
            detected_plate TEXT NOT NULL,
            location TEXT NOT NULL,
            checkpoint INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            confidence REAL NOT NULL,
            vehicle_photo TEXT NOT NULL,
            plate_photo TEXT NOT NULL
        )
    ''')
    conn.commit()
    conn.close()


init_db()


class PlatHandler(BaseHTTPRequestHandler):

    def _set_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, code, data):
        body = json.dumps(data).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            pass

    def _send_html(self, content):
        body = content.encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            pass

    def do_OPTIONS(self):
        try:
            self.send_response(204)
            self._set_cors_headers()
            self.end_headers()
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            try:
                with open(HTML_FILE, "r", encoding="utf-8") as f:
                    content = f.read()
                self._send_html(content)
            except FileNotFoundError:
                self._send_json(404, {"error": "website_plat.html tidak ditemukan"})

        elif self.path == "/get-target":
            if os.path.exists(TARGET_PLATE_FILE):
                with open(TARGET_PLATE_FILE, "r", encoding="utf-8") as f:
                    try:
                        data = json.load(f)
                    except json.JSONDecodeError:
                        data = {"plate": ""}
            else:
                data = {"plate": ""}
            self._send_json(200, data)

        elif self.path == "/robot-status":
            if os.path.exists(ROBOT_STATUS_FILE):
                with open(ROBOT_STATUS_FILE, "r", encoding="utf-8") as f:
                    try:
                        data = json.load(f)
                    except json.JSONDecodeError:
                        data = {"started": False}
            else:
                data = {"started": False}
            self._send_json(200, data)

        elif self.path == "/results":
            try:
                conn = sqlite3.connect(DB_FILE)
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, target_plate, detected_plate, location, checkpoint, "
                    "timestamp, confidence, vehicle_photo, plate_photo "
                    "FROM search_results ORDER BY id DESC"
                )
                rows = cursor.fetchall()
                conn.close()
                payload = [
                    {
                        "id": r[0], "target_plate": r[1], "detected_plate": r[2],
                        "location": r[3], "checkpoint": r[4], "timestamp": r[5],
                        "confidence": r[6], "vehicle_photo": r[7], "plate_photo": r[8],
                    }
                    for r in rows
                ]
                self._send_json(200, payload)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        else:
            self._send_json(404, {"error": "endpoint tidak ditemukan"})

    def do_POST(self):
        # /clear-results tidak butuh body, tangani duluan
        if self.path == "/clear-results":
            try:
                conn = sqlite3.connect(DB_FILE)
                cursor = conn.cursor()
                cursor.execute("DELETE FROM search_results")
                conn.commit()
                conn.close()
                self._send_json(200, {"status": "ok"})
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": str(exc)})
            return

        elif self.path == "/start-robot":
            try:
                with open(ROBOT_STATUS_FILE, "w", encoding="utf-8") as f:
                    json.dump({"started": True}, f, indent=2)
                self._send_json(200, {"status": "ok", "started": True})
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": str(exc)})
            return

        elif self.path == "/stop-robot":
            try:
                with open(ROBOT_STATUS_FILE, "w", encoding="utf-8") as f:
                    json.dump({"started": False}, f, indent=2)
                self._send_json(200, {"status": "ok", "started": False})
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": str(exc)})
            return

        # Endpoint lain butuh parse body JSON
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = self.rfile.read(length).decode("utf-8")
            payload = json.loads(body) if body.strip() else {}
        except Exception as exc:
            self._send_json(400, {"status": "error", "message": f"Body tidak valid: {exc}"})
            return

        if self.path == "/save-plate":
            try:
                plate = str(payload.get("plate", "")).strip().upper()
                with open(TARGET_PLATE_FILE, "w", encoding="utf-8") as f:
                    json.dump({"plate": plate}, f, indent=2)
                self._send_json(200, {"status": "ok", "plate": plate})
            except Exception as exc:
                self._send_json(400, {"status": "error", "message": str(exc)})

        elif self.path == "/report-result":
            try:
                conn = sqlite3.connect(DB_FILE)
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO search_results "
                    "(target_plate, detected_plate, location, checkpoint, timestamp, confidence, vehicle_photo, plate_photo) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        payload.get("target_plate", ""),
                        payload.get("detected_plate", ""),
                        payload.get("location", ""),
                        payload.get("checkpoint", 0),
                        payload.get("timestamp", datetime.now().isoformat(timespec="seconds")),
                        payload.get("confidence", 0.0),
                        payload.get("vehicle_photo", ""),
                        payload.get("plate_photo", ""),
                    ),
                )
                conn.commit()
                conn.close()
                self._send_json(200, {"status": "ok"})
            except Exception as exc:
                self._send_json(400, {"status": "error", "message": str(exc)})

        else:
            self._send_json(404, {"error": "endpoint tidak ditemukan"})

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", 8000), PlatHandler)
    print("Server berjalan di http://127.0.0.1:8000")
    print("Dapat diakses dari Raspi di http://10.192.71.181:8000")
    server.serve_forever()
