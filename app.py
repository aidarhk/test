# http://127.0.0.1:11434/v1/chat/completions
# pip install flask requests

from flask import request, Flask, jsonify, render_template
import requests

app = Flask(__name__)

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL_NAME = "qwen2.5:3b"

@app.route("/")
@app.route("/index")
def main():
    return render_template('main.html')


@app.route("/chat", methods=["POST"])
def chat():
	data = request.get_json()

	if not data or "text" not in data:
		return jsonify({
				"error": "Поле text обязательно"
			}), 400

	user_text = data["text"]

	payload = {
		"model": MODEL_NAME,
		"messages": [
			{
				"role": "system",
				"content": "Веди себя как полный дурак"
			},
			{
				"role": "user",
				"content": user_text
			}
		],
		"stream": False,
		"keep_alive": "10m",
		"options": {
			"temperature": 0.7,
			"num_ctx": 16384,
			"num_thread": 4
		}
	}

	print("Модель думает..", flush=True)
	response = requests.post(OLLAMA_URL, json=payload, timeout=600)
	
	result = response.json()

	print(result["message"]["content"], flush=True)
	return jsonify({
			"response": result["message"]["content"]
		})

if __name__ == "__main__":
	app.run(
		host="0.0.0.0",
		port=8000,
		debug=True
	)