const form = document.getElementById("chat-form");
const input = document.getElementById("text");
const messages = document.getElementById("messages");
const sendButton = form.querySelector(".send-button");
const recordButton = document.getElementById("record-button");
const voiceStatus = document.getElementById("voice-status");
const GIGAAM_WS_URL = window.GIGAAM_WS_URL || "ws://127.0.0.1:8013/ws/asr/ctc";

let audioContext = null;
let mediaStream = null;
let audioSource = null;
let audioProcessor = null;
let asrSocket = null;
let isRecording = false;
let isFinishingRecording = false;
let finalTranscriptResolver = null;

function addMessage(text, type) {
    messages.querySelector(".welcome")?.remove();
    const p = document.createElement("p");
    p.className = type;
    p.textContent = text;
    messages.appendChild(p);
    messages.scrollTop = messages.scrollHeight;
    return p;
}

function setChatLoading(isLoading) {
    input.disabled = isLoading;
    sendButton.disabled = isLoading;
    recordButton.disabled = isLoading;
    if (!isLoading) input.focus();
}

async function sendMessage(rawText) {
    const text = rawText.trim();
    if (!text) return;

    addMessage(text, "user");
    input.value = "";
    setChatLoading(true);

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
        setChatLoading(false);
        messages.scrollTop = messages.scrollHeight;
    }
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

function setVoiceStatus(text, recording = false) {
    voiceStatus.textContent = text;
    recordButton.classList.toggle("is-recording", recording);
    recordButton.setAttribute(
        "aria-label",
        recording ? "Остановить запись" : "Записать голосовое сообщение"
    );
    recordButton.title = recording ? "Остановить запись" : "Записать голосовое сообщение";
}

function downsampleToPcm16(inputSamples, inputRate, outputRate = 16000) {
    if (inputRate === outputRate) {
        const pcm = new Int16Array(inputSamples.length);
        for (let i = 0; i < inputSamples.length; i++) {
            const sample = Math.max(-1, Math.min(1, inputSamples[i]));
            pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
        }
        return pcm;
    }

    const ratio = inputRate / outputRate;
    const outputLength = Math.floor(inputSamples.length / ratio);
    const pcm = new Int16Array(outputLength);

    for (let i = 0; i < outputLength; i++) {
        const start = Math.floor(i * ratio);
        const end = Math.min(Math.floor((i + 1) * ratio), inputSamples.length);
        let sum = 0;
        for (let j = start; j < end; j++) sum += inputSamples[j];
        const average = end > start ? sum / (end - start) : 0;
        const sample = Math.max(-1, Math.min(1, average));
        pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    }

    return pcm;
}

function connectToGigaAM() {
    return new Promise((resolve, reject) => {
        const socket = new WebSocket(GIGAAM_WS_URL);
        asrSocket = socket;
        socket.binaryType = "arraybuffer";

        const timeout = setTimeout(() => {
            reject(new Error("GigaAM не ответил. Проверь, запущен ли ASR-сервер."));
            socket.close();
        }, 20000);

        socket.onmessage = (event) => {
            if (typeof event.data !== "string") return;

            let message;
            try {
                message = JSON.parse(event.data);
            } catch {
                return;
            }

            if (message.type === "ready") {
                clearTimeout(timeout);
                resolve(socket);
                return;
            }

            if (message.type === "partial" && message.text) {
                setVoiceStatus("Распознано: " + message.text, true);
            }

            if (message.type === "final") {
                const transcript = (message.text || message.e2e || message.raw || "").trim();
                if (finalTranscriptResolver) {
                    const resolver = finalTranscriptResolver;
                    finalTranscriptResolver = null;
                    resolver(transcript);
                }
            }

            if (message.type === "error") {
                const error = new Error(message.message || "Ошибка распознавания GigaAM");
                if (finalTranscriptResolver) {
                    const resolver = finalTranscriptResolver;
                    finalTranscriptResolver = null;
                    resolver(Promise.reject(error));
                }
            }
        };

        socket.onerror = () => {
            clearTimeout(timeout);
            reject(new Error("Не удалось подключиться к GigaAM. Проверь адрес и порт 8013."));
        };

        socket.onclose = () => {
            clearTimeout(timeout);
            if (finalTranscriptResolver) {
                const resolver = finalTranscriptResolver;
                finalTranscriptResolver = null;
                resolver("");
            }
        };
    });
}

async function startRecording() {
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) {
        throw new Error("Браузер не поддерживает запись аудио. Открой сайт через localhost или HTTPS.");
    }

    setVoiceStatus("Подключаюсь к распознаванию...");
    recordButton.disabled = true;

    try {
        mediaStream = await navigator.mediaDevices.getUserMedia({
            audio: {
                channelCount: 1,
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true
            }
        });

        await connectToGigaAM();

        audioContext = new AudioContext();
        await audioContext.resume();
        audioSource = audioContext.createMediaStreamSource(mediaStream);
        audioProcessor = audioContext.createScriptProcessor(4096, 1, 1);

        audioProcessor.onaudioprocess = (event) => {
            if (!isRecording || !asrSocket || asrSocket.readyState !== WebSocket.OPEN) return;
            const samples = event.inputBuffer.getChannelData(0);
            const pcm = downsampleToPcm16(samples, audioContext.sampleRate);
            if (pcm.length) asrSocket.send(pcm.buffer);
        };

        audioSource.connect(audioProcessor);
        audioProcessor.connect(audioContext.destination);

        isRecording = true;
        recordButton.disabled = false;
        setVoiceStatus("Идёт запись… Нажми на микрофон, когда закончишь.", true);
    } catch (error) {
        await cleanupAudio();
        if (asrSocket) asrSocket.close();
        asrSocket = null;
        recordButton.disabled = false;
        setVoiceStatus("Не удалось начать запись");
        throw error;
    }
}

async function cleanupAudio() {
    isRecording = false;

    if (audioProcessor) {
        audioProcessor.onaudioprocess = null;
        audioProcessor.disconnect();
        audioProcessor = null;
    }
    if (audioSource) {
        audioSource.disconnect();
        audioSource = null;
    }
    if (mediaStream) {
        mediaStream.getTracks().forEach((track) => track.stop());
        mediaStream = null;
    }
    if (audioContext) {
        await audioContext.close().catch(() => {});
        audioContext = null;
    }
}

async function stopRecording() {
    if (!isRecording || isFinishingRecording) return;
    isFinishingRecording = true;
    recordButton.disabled = true;
    setVoiceStatus("Обрабатываю запись…");

    await cleanupAudio();

    try {
        if (!asrSocket || asrSocket.readyState !== WebSocket.OPEN) {
            throw new Error("Соединение с GigaAM было потеряно.");
        }

        const transcriptPromise = new Promise((resolve) => {
            finalTranscriptResolver = resolve;
            setTimeout(() => {
                if (finalTranscriptResolver === resolve) {
                    finalTranscriptResolver = null;
                    resolve("");
                }
            }, 30000);
        });

        asrSocket.send("flush");
        const transcript = await transcriptPromise;

        if (!transcript) {
            throw new Error("Не удалось распознать речь. Попробуй сказать ещё раз.");
        }

        setVoiceStatus("Голос распознан. Отправляю сообщение…");
        await sendMessage(transcript);
        setVoiceStatus("Готово. Можешь записать следующее сообщение.");
    } catch (error) {
        setVoiceStatus(error.message || "Ошибка распознавания");
    } finally {
        if (asrSocket) asrSocket.close();
        asrSocket = null;
        finalTranscriptResolver = null;
        isFinishingRecording = false;
        recordButton.disabled = false;
        recordButton.classList.remove("is-recording");
    }
}

form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isRecording) await stopRecording();
    if (!isFinishingRecording) await sendMessage(input.value);
});

recordButton.addEventListener("click", async () => {
    if (isRecording) {
        await stopRecording();
        return;
    }

    if (isFinishingRecording || recordButton.disabled) return;

    try {
        await startRecording();
    } catch (error) {
        setVoiceStatus(error.message || "Не удалось включить микрофон");
        recordButton.disabled = false;
    }
});

restoreHistory();


// Декоративные элементы нового интерфейса: эти разделы пока демонстрационные.
let toastTimer;
function showToast(message) {
    const toast = document.getElementById("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
}

document.querySelectorAll("[data-placeholder]").forEach((button) => {
    button.addEventListener("click", () => {
        showToast("«" + button.dataset.placeholder + "» — скоро появится. Пока это демонстрационный раздел.");
    });
});

document.querySelectorAll("[data-prompt]").forEach((button) => {
    button.addEventListener("click", () => {
        input.value = button.dataset.prompt;
        input.focus();
    });
});

document.getElementById("new-chat")?.addEventListener("click", () => {
    showToast("Создание отдельных диалогов появится в следующем обновлении.");
    input.focus();
});
