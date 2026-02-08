import { useCallback, useEffect, useMemo, useState } from "react";
import axios from "axios";
import useOfflineSync from "./useOfflineSync.js";

const MIN_LOADING_MS = 1200;
const APPROVAL_CONFIRMATIONS = new Set([
  "aprobar",
  "aprobado",
  "si",
  "s",
  "yes",
  "ok",
  "confirmar",
  "confirmo"
]);

const formatTimestamp = () =>
  new Date().toLocaleTimeString("es-CO", {
    hour: "2-digit",
    minute: "2-digit"
  });

const getInitialSystemMessage = () => {
  const today = new Intl.DateTimeFormat("es-CO", {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "America/Bogota"
  }).format(new Date());
  return `Fecha: ${today}`;
};

const getInitialGreeting = () => {
  const hour = Number(
    new Intl.DateTimeFormat("es-CO", {
      hour: "2-digit",
      hour12: false,
      timeZone: "America/Bogota"
    }).format(new Date())
  );
  if (hour >= 5 && hour < 12) return "Buenos dias. Indicame tu problema y te ayudo a registrarlo.";
  if (hour >= 12 && hour < 19) return "Buenas tardes. Indicame tu problema y te ayudo a registrarlo.";
  return "Buenas noches. Indicame tu problema y te ayudo a registrarlo.";
};

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const isApprovalConfirmation = (text) =>
  APPROVAL_CONFIRMATIONS.has(text.trim().toLowerCase());

const ensureMinimumLoadingTime = async (startedAt) => {
  const elapsed = Date.now() - startedAt;
  if (elapsed < MIN_LOADING_MS) {
    await wait(MIN_LOADING_MS - elapsed);
  }
};

const systemMessage = (text) => ({
  id: crypto.randomUUID(),
  role: "system",
  text,
  timestamp: formatTimestamp()
});

const assistantMessage = (text) => ({
  id: crypto.randomUUID(),
  role: "assistant",
  text,
  timestamp: formatTimestamp()
});

const userMessage = (text) => ({
  id: crypto.randomUUID(),
  role: "user",
  text,
  timestamp: formatTimestamp()
});

function useChat({ apiUrl, audioEnabled = true }) {
  const [sessionId] = useState(() => crypto.randomUUID());
  const [messages, setMessages] = useState(() => [
    systemMessage(getInitialSystemMessage())
  ]);
  const [status, setStatus] = useState("idle");

  const api = useMemo(() => axios.create({ baseURL: apiUrl }), [apiUrl]);
  const { enqueue, flush } = useOfflineSync(api, (item) => {
    setMessages((prev) => [
      ...prev,
      assistantMessage(`Mensaje offline sincronizado: ${item.message.slice(0, 80)}...`)
    ]);
  });

  const handleIssueResponse = (response, loadingStartedAt) =>
    ensureMinimumLoadingTime(loadingStartedAt).then(() => {
      const data = response.data;
      let nextStatus = "idle";
      if (data.stage === "awaiting_approval") {
        nextStatus = "approval";
      } else if (data.stage === "approved") {
        nextStatus = "success";
      } else if (data.stage === "error") {
        nextStatus = "failed";
      }
      setStatus(nextStatus);
      setMessages((prev) => [
        ...prev,
        assistantMessage(data.assistant_message)
      ]);
      return nextStatus;
    });

  const handleIssueError = (error, loadingStartedAt) =>
    ensureMinimumLoadingTime(loadingStartedAt).then(() => {
      setStatus("failed");
      const detail =
        error?.response?.data?.detail?.error ||
        error?.response?.data?.detail?.message ||
        (error?.response
          ? `Error HTTP ${error.response.status}`
          : "No hubo respuesta del backend. Revisa backend y CORS.");
      setMessages((prev) => [
        ...prev,
        assistantMessage(`Error al registrar el reporte: ${detail}`)
      ]);
      return "failed";
    });

  const startLoading = ({ showSystemMessages = false } = {}) => {
    const loadingStartedAt = Date.now();
    setStatus("thinking");
    if (showSystemMessages) {
      setMessages((prev) => [...prev, systemMessage("Analizando mensaje con IA...")]);
    }
    setStatus("validating");
    if (showSystemMessages) {
      setMessages((prev) => [...prev, systemMessage("Validando datos de la novedad...")]);
    }
    return loadingStartedAt;
  };

  const sendMessage = useCallback(
    async (rawText, online) => {
      setMessages((prev) => [...prev, userMessage(rawText)]);

      if (!online) {
        enqueue({ session_id: sessionId, message: rawText });
        setMessages((prev) => [
          ...prev,
          systemMessage("Sin conexion. Mensaje guardado y se enviara automaticamente.")
        ]);
        return;
      }

      const shouldShowSystemMessages =
        status === "approval" && isApprovalConfirmation(rawText);
      const loadingStartedAt = startLoading({ showSystemMessages: shouldShowSystemMessages });
      try {
        const response = await api.post("/issues/chat", { session_id: sessionId, message: rawText });
        await handleIssueResponse(response, loadingStartedAt);
      } catch (error) {
        await handleIssueError(error, loadingStartedAt);
      }
    },
    [api, sessionId, status]
  );

  const sendAudio = useCallback(
    async (audioBlob, online) => {
      if (!audioEnabled) {
        setMessages((prev) => [
          ...prev,
          assistantMessage("El modo audio esta desactivado por configuracion.")
        ]);
        return;
      }

      const audioUrl = URL.createObjectURL(audioBlob);
      setMessages((prev) => [...prev, { ...userMessage("Mensaje de voz"), audioUrl }]);

      if (!online) {
        setMessages((prev) => [
          ...prev,
          systemMessage("Sin conexion. Los mensajes de audio no se pueden guardar offline.")
        ]);
        return;
      }

      const loadingStartedAt = startLoading();
      try {
        const formData = new FormData();
        formData.append("audio", audioBlob, `reporte-voz-${Date.now()}.webm`);
        formData.append("session_id", sessionId);

        const response = await api.post("/issues/chat/audio", formData, {
          headers: { "Content-Type": "multipart/form-data" }
        });
        await handleIssueResponse(response, loadingStartedAt);
      } catch (error) {
        await handleIssueError(error, loadingStartedAt);
      }
    },
    [api, audioEnabled, sessionId]
  );

  useEffect(() => {
    flush();
  }, [flush]);

  useEffect(() => {
    let cancelled = false;
    const showInitialGreeting = async () => {
      setStatus("thinking");
      await wait(450);
      if (cancelled) return;
      setStatus("validating");
      await wait(450);
      if (cancelled) return;
      setMessages((prev) => {
        const alreadyHasGreeting = prev.some(
          (msg) => msg.role === "assistant" && msg.text === getInitialGreeting()
        );
        if (alreadyHasGreeting) return prev;
        return [...prev, assistantMessage(getInitialGreeting())];
      });
      setStatus("idle");
    };
    showInitialGreeting();
    return () => {
      cancelled = true;
    };
  }, []);

  return { messages, status, sendMessage, sendAudio, flushOffline: flush };
}

export default useChat;
