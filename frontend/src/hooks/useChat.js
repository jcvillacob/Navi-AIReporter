import { useCallback, useEffect, useMemo, useState } from "react";
import axios from "axios";
import useOfflineSync from "./useOfflineSync.js";

const MIN_LOADING_MS = 1200;

const formatTimestamp = () =>
  new Date().toLocaleTimeString("es-CO", {
    hour: "2-digit",
    minute: "2-digit"
  });

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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

function useChat({ apiUrl }) {
  const [messages, setMessages] = useState(() => [
    systemMessage("Describe el problema del vehiculo para iniciar el reporte.")
  ]);
  const [status, setStatus] = useState("idle");

  const api = useMemo(() => axios.create({ baseURL: apiUrl }), [apiUrl]);
  const { enqueue, flush } = useOfflineSync(api, (item) => {
    setMessages((prev) => [
      ...prev,
      assistantMessage(`Reporte offline enviado: ${item.raw_text.slice(0, 80)}...`)
    ]);
  });

  const handleReportResponse = (response, loadingStartedAt) =>
    ensureMinimumLoadingTime(loadingStartedAt).then(() => {
      const report = response.data.report;
      setStatus(response.data.recovery_used ? "recovered" : "success");
      setMessages((prev) => [
        ...prev,
        assistantMessage(
          `Placa: ${report.plate}\nSistema: ${report.system_category}\nSeveridad: ${report.severity_level}\nDetalle: ${report.issue_description}`
        )
      ]);
    });

  const handleReportError = (error, loadingStartedAt) =>
    ensureMinimumLoadingTime(loadingStartedAt).then(() => {
      setStatus("failed");
      const detail = error?.response?.data?.detail?.error || error.message;
      setMessages((prev) => [
        ...prev,
        assistantMessage(`Error al registrar el reporte: ${detail}`)
      ]);
    });

  const startLoading = () => {
    const loadingStartedAt = Date.now();
    setStatus("thinking");
    setMessages((prev) => [...prev, systemMessage("Procesando el reporte con IA...")]);
    setStatus("validating");
    setMessages((prev) => [...prev, systemMessage("Validando con Cloudfleet...")]);
    return loadingStartedAt;
  };

  const sendMessage = useCallback(
    async (rawText, online) => {
      setMessages((prev) => [...prev, userMessage(rawText)]);

      if (!online) {
        enqueue(rawText);
        setMessages((prev) => [
          ...prev,
          systemMessage("Sin conexion. Reporte guardado y se enviara automaticamente.")
        ]);
        return;
      }

      const loadingStartedAt = startLoading();
      try {
        const response = await api.post("/reports", { raw_text: rawText });
        await handleReportResponse(response, loadingStartedAt);
      } catch (error) {
        await handleReportError(error, loadingStartedAt);
      } finally {
        setTimeout(() => setStatus("idle"), 2500);
      }
    },
    [api]
  );

  const sendAudio = useCallback(
    async (audioBlob, online) => {
      const audioUrl = URL.createObjectURL(audioBlob);
      setMessages((prev) => [...prev, { ...userMessage("Mensaje de voz"), audioUrl }]);

      if (!online) {
        setMessages((prev) => [
          ...prev,
          systemMessage("Sin conexion. Los reportes de audio no se pueden guardar offline.")
        ]);
        return;
      }

      const loadingStartedAt = startLoading();
      try {
        const formData = new FormData();
        formData.append("audio", audioBlob, "recording.webm");
        const response = await api.post("/reports/audio", formData);
        await handleReportResponse(response, loadingStartedAt);
      } catch (error) {
        await handleReportError(error, loadingStartedAt);
      } finally {
        setTimeout(() => setStatus("idle"), 2500);
      }
    },
    [api]
  );

  useEffect(() => {
    flush();
  }, [flush]);

  return { messages, status, sendMessage, sendAudio, flushOffline: flush };
}

export default useChat;
