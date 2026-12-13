import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any

import requests
from fastmcp import Client
from flask import Flask, jsonify, render_template, request


app = Flask(__name__)

OLLAMA_URL = os.environ.get(
    "OLLAMA_URL",
    "http://127.0.0.1:11434/api/chat",
)
MODEL_NAME = os.environ.get("MODEL_NAME", "qwen2.5:3b")
GIGAAM_WS_URL = os.environ.get(
    "GIGAAM_WS_URL",
    "ws://127.0.0.1:8013/ws/asr/ctc",
)
MCP_SERVER_PATH = Path(
    os.environ.get(
        "MCP_SERVER_PATH",
        str(Path(__file__).parent / "mcp_server" / "server.py"),
    )
).expanduser().resolve()

OLLAMA_TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "600"))
MAX_TOOL_ROUNDS = max(1, int(os.environ.get("MAX_TOOL_ROUNDS", "5")))
HISTORY_FILE = Path(__file__).with_name("history.json")
history_lock = threading.Lock()

SYSTEM_PROMPT = """
Ты полезный русскоязычный AI-ассистент, работающий с файлами пользователя.

Тебе доступны MCP-инструменты для файловой рабочей папки.
Когда пользователь просит найти, перечислить, прочитать, создать,
переместить или переименовать файл, используй соответствующий инструмент.
Не утверждай, что действие выполнено, пока не получил результат инструмента.
Не выдумывай имена файлов и результаты поиска.
Если инструмент вернул ошибку, объясни её пользователю.
Работай только внутри разрешённой рабочей папки MCP.
Перед перемещением или переименованием уточняй неоднозначные пути и имена.
Отвечай на русском языке, кратко и понятно.
"""


def load_history() -> list[dict[str, str]]:
    """Read plain user/assistant messages from the local history file."""
    if not HISTORY_FILE.exists():
        return []

    try:
        with HISTORY_FILE.open("r", encoding="utf-8") as file:
            history = json.load(file)

        if isinstance(history, list):
            return [
                {"role": message["role"], "content": message["content"]}
                for message in history
                if isinstance(message, dict)
                and message.get("role") in ("user", "assistant")
                and isinstance(message.get("content"), str)
            ]
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        app.logger.exception("Не удалось прочитать history.json")

    return []


def save_history(history: list[dict[str, str]]) -> None:
    """Atomically replace history.json."""
    temp_file = HISTORY_FILE.with_suffix(".json.tmp")
    with temp_file.open("w", encoding="utf-8") as file:
        json.dump(history, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(temp_file, HISTORY_FILE)


def convert_mcp_tools(mcp_tools: list[Any]) -> tuple[list[dict], set[str]]:
    """Convert FastMCP tool descriptions to Ollama's function-tool format."""
    ollama_tools = []
    allowed_names = set()

    for tool in mcp_tools:
        name = tool.name
        schema = getattr(tool, "inputSchema", None)

        if schema is None:
            schema = getattr(tool, "input_schema", None)

        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}

        ollama_tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": tool.description or "",
                    "parameters": schema,
                },
            }
        )
        allowed_names.add(name)

    return ollama_tools, allowed_names


def format_mcp_result(result: Any) -> str:
    """Convert an MCP CallToolResult into text that can be sent to Ollama."""
    structured = getattr(result, "structuredContent", None)

    if structured is not None:
        return json.dumps(structured, ensure_ascii=False, default=str)

    text_parts = []
    for item in getattr(result, "content", []) or []:
        item_text = getattr(item, "text", None)
        if item_text is not None:
            text_parts.append(item_text)

    if text_parts:
        return "\n".join(text_parts)

    return str(result)


def ask_ollama(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """Send one non-streaming chat request to the local Ollama API."""
    payload = {
        "model": MODEL_NAME,
        "messages": messages,
        "stream": False,
        "keep_alive": "10m",
        "options": {
            "temperature": 0.2,
            "num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "8192")),
            "num_thread": int(os.environ.get("OLLAMA_NUM_THREAD", "4")),
        },
    }

    if tools:
        payload["tools"] = tools

    response = requests.post(
        OLLAMA_URL,
        json=payload,
        timeout=OLLAMA_TIMEOUT,
    )
    response.raise_for_status()

    result = response.json()
    message = result.get("message")

    if not isinstance(message, dict):
        raise ValueError("Ollama вернула ответ без поля message")

    return message


async def run_agent(user_text: str, history: list[dict[str, str]]) -> str:
    """Run the Ollama <-> MCP tool-calling loop for one user message."""
    if not MCP_SERVER_PATH.is_file():
        raise FileNotFoundError(
            f"MCP Server не найден: {MCP_SERVER_PATH}"
        )

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        *history,
        {"role": "user", "content": user_text},
    ]

    # Client starts server.py as a child process and communicates over stdio.
    async with Client(str(MCP_SERVER_PATH)) as mcp:
        mcp_tools = await mcp.list_tools()
        ollama_tools, allowed_tool_names = convert_mcp_tools(mcp_tools)

        app.logger.info(
            "MCP подключён. Доступные инструменты: %s",
            ", ".join(sorted(allowed_tool_names)),
        )

        for _ in range(MAX_TOOL_ROUNDS):
            assistant_message = await asyncio.to_thread(
                ask_ollama,
                messages,
                ollama_tools,
            )
            messages.append(assistant_message)

            tool_calls = assistant_message.get("tool_calls") or []
            if not tool_calls:
                return assistant_message.get("content", "").strip()

            for tool_call in tool_calls:
                function = tool_call.get("function") or {}
                tool_name = function.get("name")
                arguments = function.get("arguments") or {}

                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        arguments = {}

                if not isinstance(arguments, dict):
                    arguments = {}

                app.logger.info(
                    "Вызов MCP-инструмента %s с аргументами %s",
                    tool_name,
                    arguments,
                )

                if tool_name not in allowed_tool_names:
                    tool_output = f"Ошибка: инструмент {tool_name!r} не разрешён."
                else:
                    try:
                        result = await mcp.call_tool(tool_name, arguments)
                        tool_output = format_mcp_result(result)

                        if getattr(result, "isError", False):
                            tool_output = "Ошибка MCP: " + tool_output
                    except Exception as error:
                        app.logger.exception(
                            "Ошибка вызова MCP-инструмента %s",
                            tool_name,
                        )
                        tool_output = f"Ошибка выполнения инструмента: {error}"

                messages.append(
                    {
                        "role": "tool",
                        "tool_name": tool_name or "unknown",
                        "content": tool_output,
                    }
                )

        # If the model reached the tool-call limit, ask it to summarize
        # the results without allowing another tool call.
        messages.append(
            {
                "role": "system",
                "content": (
                    "Достигнут лимит вызовов инструментов. "
                    "Сформулируй ответ только на основе уже полученных результатов. "
                    "Не запрашивай новые инструменты."
                ),
            }
        )
        final_message = await asyncio.to_thread(ask_ollama, messages)
        return final_message.get("content", "").strip()


@app.route("/")
@app.route("/index")
def main():
    return render_template("main.html", gigaam_ws_url=GIGAAM_WS_URL)


@app.route("/health", methods=["GET"])
def health():
    return jsonify(
        {
            "status": "ok",
            "model": MODEL_NAME,
            "mcp_server_exists": MCP_SERVER_PATH.is_file(),
        }
    )


@app.route("/history", methods=["GET"])
def get_history():
    with history_lock:
        return jsonify({"messages": load_history()})


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)

    if (
        not isinstance(data, dict)
        or not isinstance(data.get("text"), str)
        or not data["text"].strip()
    ):
        return jsonify({"error": "Поле text обязательно"}), 400

    user_text = data["text"].strip()

    # A single JSON history file is shared by this simple local app.
    # Serialize requests so two messages cannot overwrite each other's history.
    with history_lock:
        history = load_history()

        try:
            assistant_text = asyncio.run(run_agent(user_text, history))
        except requests.RequestException as error:
            app.logger.exception("Ошибка запроса к Ollama")
            return jsonify(
                {"error": f"Не удалось обратиться к Ollama: {error}"}
            ), 502
        except Exception as error:
            app.logger.exception("Ошибка AI Agent / MCP")
            return jsonify(
                {"error": f"Ошибка AI Agent или MCP Server: {error}"}
            ), 502

        if not assistant_text:
            assistant_text = "Не удалось получить текстовый ответ от модели."

        history.extend(
            [
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": assistant_text},
            ]
        )

        try:
            save_history(history)
        except OSError:
            app.logger.exception("Не удалось сохранить history.json")
            return jsonify(
                {"error": "Ответ получен, но не удалось сохранить историю"}
            ), 500

    app.logger.info("AI: %s", assistant_text)
    return jsonify({"response": assistant_text})


if __name__ == "__main__":
    # debug=False avoids starting a second MCP subprocess in Flask's reloader.
    app.run(host="127.0.0.1", port=8000, debug=False, threaded=True)
