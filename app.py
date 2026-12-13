# http://127.0.0.1:11434/api/chat
# pip install flask requests

import json
import os
import threading
from pathlib import Path

import requests
from flask import request, Flask, jsonify, render_template

app = Flask(__name__)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
MODEL_NAME = os.environ.get("MODEL_NAME", "qwen2.5:3b")
GIGAAM_WS_URL = os.environ.get("GIGAAM_WS_URL", "ws://127.0.0.1:8013/ws/asr/ctc")
HISTORY_FILE = Path(__file__).with_name("history.json")
history_lock = threading.Lock()


def load_history():
    """Read the conversation from disk; tolerate a missing or invalid file."""
    if not HISTORY_FILE.exists():
        return []

    try:
        with HISTORY_FILE.open("r", encoding="utf-8") as file:
            history = json.load(file)
        if isinstance(history, list):
            return [
                message for message in history
                if isinstance(message, dict)
                and message.get("role") in ("user", "assistant")
                and isinstance(message.get("content"), str)
            ]
    except (OSError, json.JSONDecodeError):
        app.logger.exception("Не удалось прочитать history.json")

    return []


def save_history(history):
    """Atomically replace history.json to avoid a partially written file."""
    temp_file = HISTORY_FILE.with_suffix(".json.tmp")
    with temp_file.open("w", encoding="utf-8") as file:
        json.dump(history, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(temp_file, HISTORY_FILE)


@app.route("/")
@app.route("/index")
def main():
    return render_template("main.html", gigaam_ws_url=GIGAAM_WS_URL)


@app.route("/history", methods=["GET"])
def get_history():
    with history_lock:
        return jsonify({"messages": load_history()})


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)

    if not data or not isinstance(data.get("text"), str) or not data["text"].strip():
        return jsonify({"error": "Поле text обязательно"}), 400

    user_text = data["text"].strip()

    with history_lock:
        history = load_history()
        messages = [
            {"role": "system", "content": "Веди себя как полный дурак"},
            *history,
            {"role": "user", "content": user_text},
        ]

        payload = {
            "model": MODEL_NAME,
            "messages": messages,
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": 0.7,
                "num_ctx": 16384,
                "num_thread": 4,
            },
        }

        try:
            print("Модель думает..", flush=True)
            response = requests.post(OLLAMA_URL, json=payload, timeout=600)
            response.raise_for_status()
            result = response.json()
            assistant_text = result["message"]["content"]
        except requests.RequestException as error:
            app.logger.exception("Ошибка запроса к Ollama")
            return jsonify({"error": f"Не удалось обратиться к Ollama: {error}"}), 502
        except (ValueError, KeyError, TypeError):
            app.logger.exception("Некорректный ответ Ollama")
            return jsonify({"error": "Модель вернула некорректный ответ"}), 502

        history.extend([
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": assistant_text},
        ])

        try:
            save_history(history)
        except OSError:
            app.logger.exception("Не удалось сохранить history.json")
            return jsonify({"error": "Ответ получен, но не удалось сохранить историю"}), 500

    print(assistant_text, flush=True)
    return jsonify({"response": assistant_text})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
