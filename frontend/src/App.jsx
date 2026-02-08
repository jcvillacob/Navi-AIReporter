import { useEffect, useMemo, useRef, useState } from "react";
import gsap from "gsap";
import { Bot, Mic, Send, Signal, Truck, WifiOff } from "lucide-react";

import ChatBubble from "./components/ChatBubble.jsx";
import StatusPill from "./components/StatusPill.jsx";
import useChat from "./hooks/useChat.js";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";
const AUDIO_MODE_ENABLED = (() => {
  const value = String(import.meta.env.VITE_AUDIO_MODE_ENABLED ?? "true").trim().toLowerCase();
  return ["1", "true", "yes", "on"].includes(value);
})();

const statusMap = {
  idle: "Listo para recibir reportes",
  thinking: "AI interpretando el mensaje...",
  validating: "Revisando campos requeridos...",
  approval: "Esperando aprobacion para simular el envio",
  success: "Novedad simulada como aprobada",
  recovered: "Reporte corregido y registrado",
  failed: "No se pudo registrar el reporte"
};

function App() {
  const [input, setInput] = useState("");
  const [online, setOnline] = useState(navigator.onLine);
  const [recording, setRecording] = useState(false);
  const { messages, status, sendMessage, sendAudio, flushOffline } = useChat({
    apiUrl: API_URL,
    audioEnabled: AUDIO_MODE_ENABLED
  });
  const typingRef = useRef(null);
  const textAreaRef = useRef(null);
  const barsRef = useRef(null);
  const recorderRef = useRef(null);
  const chunksRef = useRef([]);
  const audioContextRef = useRef(null);
  const analyserRef = useRef(null);
  const animFrameRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const isLoading = status === "thinking" || status === "validating";
  const hasInput = input.trim().length > 0;

  useEffect(() => {
    const handleOnline = () => {
      setOnline(true);
      flushOffline();
    };
    const handleOffline = () => setOnline(false);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, [flushOffline]);

  useEffect(() => {
    if (!isLoading) return;
    const ctx = gsap.context(() => {
      gsap.set(".typing-dot", { opacity: 0.3 });
      const tl = gsap.timeline({ repeat: -1 });
      tl.to(".typing-dot", {
        opacity: 1,
        stagger: 0.2,
        duration: 0.4,
        ease: "power1.inOut"
      }).to(".typing-dot", {
        opacity: 0.3,
        stagger: 0.2,
        duration: 0.4,
        ease: "power1.inOut"
      });
    }, typingRef);
    return () => ctx.revert();
  }, [isLoading]);

  useEffect(() => {
    return () => {
      recorderRef.current?.stop();
      stopVisualization();
    };
  }, []);

  useEffect(() => {
    const textarea = textAreaRef.current;
    if (!textarea) return;

    textarea.style.height = "0px";
    const lineHeight = Number.parseFloat(window.getComputedStyle(textarea).lineHeight) || 20;
    const maxHeight = lineHeight * 3;
    const nextHeight = Math.min(textarea.scrollHeight, maxHeight);
    textarea.style.height = `${nextHeight}px`;
    textarea.style.overflowY = textarea.scrollHeight > maxHeight ? "auto" : "hidden";
  }, [input, recording]);

  const statusLabel = useMemo(() => statusMap[status] || statusMap.idle, [status]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!hasInput) return;
    await sendMessage(input.trim(), online);
    setInput("");
  };

  const stopVisualization = () => {
    if (animFrameRef.current) {
      cancelAnimationFrame(animFrameRef.current);
      animFrameRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    analyserRef.current = null;
    const bars = barsRef.current?.children;
    if (bars) {
      for (const bar of bars) {
        bar.style.height = "4px";
        bar.style.opacity = "0.4";
      }
    }
  };

  const stopStream = () => {
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
  };

  const startRecording = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
      });
      mediaStreamRef.current = stream;

      // Visualization (AnalyserNode)
      const audioContext = new (window.AudioContext || window.webkitAudioContext)();
      audioContextRef.current = audioContext;
      const source = audioContext.createMediaStreamSource(stream);
      const analyser = audioContext.createAnalyser();
      analyser.fftSize = 128;
      source.connect(analyser);
      analyserRef.current = analyser;

      const dataArray = new Uint8Array(analyser.frequencyBinCount);
      const updateBars = () => {
        analyser.getByteFrequencyData(dataArray);
        const bars = barsRef.current?.children;
        if (bars) {
          const step = Math.max(1, Math.floor(dataArray.length / 16));
          for (let i = 0; i < Math.min(16, bars.length); i++) {
            const value = dataArray[i * step] / 255;
            bars[i].style.height = `${Math.max(4, value * 22)}px`;
            bars[i].style.opacity = `${0.4 + value * 0.6}`;
          }
        }
        animFrameRef.current = requestAnimationFrame(updateBars);
      };
      updateBars();

      // MediaRecorder
      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorderRef.current = recorder;
      recorder.start();
      setRecording(true);
    } catch {
      // Mic permission denied or not available
    }
  };

  const stopRecording = () =>
    new Promise((resolve) => {
      const recorder = recorderRef.current;
      if (!recorder || recorder.state === "inactive") {
        resolve(null);
        return;
      }
      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType });
        chunksRef.current = [];
        recorderRef.current = null;
        resolve(blob);
      };
      recorder.stop();
    });

  const handleActionClick = async () => {
    if (hasInput) {
      await sendMessage(input.trim(), online);
      setInput("");
      return;
    }

    if (recording) {
      const blob = await stopRecording();
      stopVisualization();
      stopStream();
      setRecording(false);
      if (blob && blob.size > 0) {
        await sendAudio(blob, online);
      }
      return;
    }

    startRecording();
  };

  return (
    <div className="app-root">
      <div className="app-shell">
        <header className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div className="flex items-center gap-3">
            <div className="brand-badge">
              <Truck size={18} />
            </div>
            <div>
              <p className="text-xs uppercase tracking-[0.3em] brand-meta">Navitrans</p>
              <h1 className="text-2xl md:text-3xl font-semibold">AI-Agentic Reporter</h1>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <StatusPill status={status} label={statusLabel} />
            <div
              className={`flex items-center gap-2 text-xs ${
                online ? "text-[color:var(--success-text)]" : "text-[color:var(--error-text)]"
              }`}
            >
              {online ? <Signal size={16} /> : <WifiOff size={16} />}
              <span>{online ? "Conectado" : "Sin señal"}</span>
            </div>
          </div>
        </header>

        <section className="chat-panel">
          <div className="chat-scroll scrollbar-thin">
            {messages.map((message) => (
              <ChatBubble key={message.id} message={message} />
            ))}
            {isLoading && (
              <div className="mb-4 max-w-[60%] mr-auto">
                <div className="chat-bubble chat-bubble--assistant">
                  <div ref={typingRef} className="typing-indicator">
                    <span className="typing-dot" />
                    <span className="typing-dot" />
                    <span className="typing-dot" />
                  </div>
                </div>
              </div>
            )}
          </div>
        </section>

        <footer>
          <form onSubmit={handleSubmit} className="flex flex-col gap-3">
            <div className="composer-row">
              <div className="message-input">
                {recording && !hasInput ? (
                  <div className="voice-wave-shell" aria-live="polite">
                    <span className="voice-wave-label">Grabando...</span>
                    <div className="voice-wave" aria-hidden="true" ref={barsRef}>
                      {Array.from({ length: 16 }).map((_, index) => (
                        <span key={index} className="voice-wave__bar" />
                      ))}
                    </div>
                  </div>
                ) : (
                  <textarea
                    ref={textAreaRef}
                    value={input}
                    onChange={(event) => setInput(event.target.value)}
                    placeholder="Describe la novedad..."
                    rows={1}
                  />
                )}
              </div>
              <button
                type="button"
                onClick={handleActionClick}
                disabled={!hasInput && !recording && !AUDIO_MODE_ENABLED}
                className={`action-button action-button--icon ${
                  recording && !hasInput ? "action-button--recording" : ""
                }`}
                aria-label={
                  hasInput || recording
                    ? "Enviar reporte"
                    : AUDIO_MODE_ENABLED
                      ? "Grabar audio"
                      : "Modo audio desactivado"
                }
                title={
                  hasInput || recording
                    ? "Enviar reporte"
                    : AUDIO_MODE_ENABLED
                      ? "Grabar audio"
                      : "Modo audio desactivado"
                }
              >
                {hasInput || recording || !AUDIO_MODE_ENABLED ? <Send size={18} /> : <Mic size={18} />}
              </button>
            </div>
            <div className="flex items-center gap-1.5 text-[11px] helper-text">
              <Bot size={12} />
              <span>La IA solicita datos faltantes, muestra resumen y pide aprobacion antes del envio simulado.</span>
            </div>
          </form>
        </footer>
      </div>
    </div>
  );
}

export default App;
