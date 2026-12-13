const form = document.getElementById("chat-form");
const input = document.getElementById("text");
const messages = document.getElementById("messages");
const button = form.querySelector("button");

function addMessage(text, type) {
    const p = document.createElement("p");
    p.className = type;
    p.textContent = text;
    messages.appendChild(p);
    messages.scrollTop = messages.scrollHeight;
    return p;
}

function setLoading(isLoading) {
    input.disabled = isLoading;
    button.disabled = isLoading;
    if (!isLoading) input.focus();
}

async function restoreHistory() {
    try {
        const res = await fetch("/history");
        if (!res.ok) throw new Error("Не удалось загрузить историю");

        const data = await res.json();
        if (Array.isArray(data.messages) && data.messages.length > 0) {
            messages.replaceChildren();
            data.messages.forEach((message) => {
                const type = message.role === "user" ? "user" : "chat";
                addMessage(message.content, type);
            });
        }
    } catch (err) {
        console.error("Ошибка загрузки истории:", err);
    }
}

form.addEventListener("submit", async (e) => {
    e.preventDefault();

    const text = input.value.trim();
    if (!text) return;

    addMessage(text, "user");
    input.value = "";
    setLoading(true);

    const pending = addMessage("Печатает...", "chat");

    try {
        const res = await fetch("/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text })
        });

        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Ошибка сервера");

        pending.textContent = data.response;
    } catch (err) {
        pending.textContent = "Ошибка: " + err.message;
    } finally {
        setLoading(false);
        messages.scrollTop = messages.scrollHeight;
    }
});

restoreHistory();
